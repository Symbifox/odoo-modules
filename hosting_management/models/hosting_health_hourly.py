# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Cumul horaire des relevés de santé, pour le tableau de bord.

🔴 Pourquoi ce cumul existe. Le tableau de bord calculait la disponibilité de
chaque service sur 24 h, 7 j et 30 j en relisant TOUS les relevés bruts des
trente derniers jours à chaque ouverture : des millions de lignes sur un grand
parc, et une longue attente. Ce cumul compte, par service et par heure, les
relevés qui entrent dans la disponibilité ; le tableau additionne les heures
complètes et ne relit en brut que les bords des fenêtres et l'heure en cours.

Le cumul ne doit JAMAIS changer un chiffre. Il compte exactement ce que la
requête d'origine comptait (ni `excluded_from_stats`, ni `unknown`), et il n'est
lu que pour les heures qu'il couvre sûrement :

- **Couverture** : les heures avant `_couvert_jusqu_a()`, soit la dernière heure
  cumulée plus une. Une heure sans aucun relevé n'a pas de ligne : la
  couverture peut donc être SOUS-estimée (on relit plus de brut, le chiffre
  reste juste), jamais sur-estimée.
- **Retardataires** : un relevé créé, modifié ou supprimé dans une heure déjà
  couverte fait recalculer son heure dans la même transaction (crochets de
  `hosting.health.check`). Le cron recalcule en plus les trois dernières heures
  à chaque passage : une transaction longue (« Tout rafraîchir » sonde un
  service après l'autre) peut valider ses relevés après le passage du cron.
- **Purge** : quand la purge efface des relevés bruts, les heures effacées
  quittent aussi le cumul, et l'heure entamée est recalculée.
"""

import logging
from datetime import timedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

#: Le cron recalcule toujours au moins ces heures-là, déjà couvertes : une
#: transaction ouverte avant son passage peut valider ses relevés après lui.
RELECTURE_HEURES = 3

#: Premier passage, cumul vide : de combien de jours remonter.
FENETRE_INITIALE_JOURS = 31

# 🔴 `ON CONFLICT … DO UPDATE` après le `DELETE` : un crochet et le cron qui
# recalculent la même heure en même temps ne lèvent pas `unique_violation`,
# qu'Odoo ne relance pas (l'usager verrait une erreur) ; en REPEATABLE READ, le
# conflit devient une erreur de sérialisation, qu'Odoo relance.

#: Ce que la requête d'origine comptait dans la disponibilité. ⚠️ Pas de signe
#: de pourcentage dans le SQL de ce fichier : psycopg2 le lirait comme un format.
FILTRE_COMPTE = "NOT hc.excluded_from_stats AND hc.status != 'unknown'"


def heure_de(moment):
    """L'heure entamée qui contient `moment` (datetime naïf UTC)."""
    return moment.replace(minute=0, second=0, microsecond=0)


def heure_suivante(moment):
    """La première heure pleine à partir de `moment` : lui-même s'il tombe pile."""
    debut = heure_de(moment)
    return debut if debut == moment else debut + timedelta(hours=1)


class HostingHealthHourly(models.Model):
    _name = "hosting.health.hourly"
    _description = "Hourly health check roll-up"
    _order = "hour desc, service_id"
    _log_access = False

    service_id = fields.Many2one(
        comodel_name="hosting.service",
        string="Service",
        required=True,
        ondelete="cascade",
        index=True,
    )
    hour = fields.Datetime(
        string="Hour",
        required=True,
        index=True,
        help="Start of the hour (UTC) these counts cover.",
    )
    check_count = fields.Integer(
        string="Counted checks",
        help="Checks of this hour that count toward uptime: neither excluded "
             "from statistics nor of unknown state.",
    )
    up_count = fields.Integer(string="Online checks")
    response_sum_ms = fields.Float(
        string="Total response time (ms)",
        help="Sum of the response times of the online checks that carry one.",
    )
    response_count = fields.Integer(
        string="Timed online checks",
        help="Online checks with a response time above zero.",
    )

    _sql_constraints = [
        ("service_hour_uniq", "unique(service_id, hour)",
         "One roll-up row per service and per hour."),
    ]

    # ------------------------------------------------------------------
    # Couverture
    # ------------------------------------------------------------------

    @api.model
    def _couvert_jusqu_a(self):
        """Fin (exclue) des heures que le cumul couvre, ou None s'il est vide."""
        self.env.cr.execute("SELECT MAX(hour) FROM hosting_health_hourly")
        derniere = self.env.cr.fetchone()[0]
        return derniere + timedelta(hours=1) if derniere else None

    # ------------------------------------------------------------------
    # Recalculs
    # ------------------------------------------------------------------

    @api.model
    def _recalculer_plage(self, debut, fin):
        """Recalcule depuis le brut toutes les heures de [debut, fin)."""
        if debut >= fin:
            return
        self.env["hosting.health.check"].flush_model()
        self.env.cr.execute(
            "DELETE FROM hosting_health_hourly WHERE hour >= %s AND hour < %s",
            (debut, fin),
        )
        self.env.cr.execute(
            """
            INSERT INTO hosting_health_hourly
                (service_id, hour, check_count, up_count,
                 response_sum_ms, response_count)
            SELECT hc.service_id,
                   date_trunc('hour', hc.check_date),
                   COUNT(*),
                   COUNT(*) FILTER (WHERE hc.status = 'up'),
                   COALESCE(SUM(hc.response_time_ms) FILTER (
                       WHERE hc.status = 'up' AND hc.response_time_ms > 0), 0),
                   COUNT(*) FILTER (
                       WHERE hc.status = 'up' AND hc.response_time_ms > 0)
            FROM hosting_health_check hc
            WHERE hc.check_date >= %s AND hc.check_date < %s
              AND """ + FILTRE_COMPTE + """
            GROUP BY hc.service_id, date_trunc('hour', hc.check_date)
            ON CONFLICT (service_id, hour) DO UPDATE SET
                check_count = EXCLUDED.check_count,
                up_count = EXCLUDED.up_count,
                response_sum_ms = EXCLUDED.response_sum_ms,
                response_count = EXCLUDED.response_count
            """,
            (debut, fin),
        )
        self.invalidate_model()

    @api.model
    def _recalculer_heures(self, paires):
        """Recalcule les seules heures (service, heure) données, si couvertes.

        Une heure au-delà de la couverture n'est pas touchée : le tableau la lit
        encore en brut, et lui créer une ligne étendrait la couverture par-dessus
        des heures jamais cumulées.
        """
        # La couverture s'arrête toujours avant l'heure entamée : un relevé de
        # l'heure en cours (celui de chaque sonde, une fois par seconde en
        # production) s'écarte ici sans même lire la couverture.
        entamee = heure_de(self.env.cr.now())
        paires = {(s, h) for s, h in paires if s and h and h < entamee}
        if not paires:
            return
        couvert = self._couvert_jusqu_a()
        if not couvert:
            return
        paires = {(s, h) for s, h in paires if h < couvert}
        if not paires:
            return
        self.env["hosting.health.check"].flush_model()
        for service_id, heure in sorted(paires):
            fin = heure + timedelta(hours=1)
            self.env.cr.execute(
                "DELETE FROM hosting_health_hourly WHERE service_id = %s AND hour = %s",
                (service_id, heure),
            )
            self.env.cr.execute(
                """
                INSERT INTO hosting_health_hourly
                    (service_id, hour, check_count, up_count,
                     response_sum_ms, response_count)
                SELECT hc.service_id, %s,
                       COUNT(*),
                       COUNT(*) FILTER (WHERE hc.status = 'up'),
                       COALESCE(SUM(hc.response_time_ms) FILTER (
                           WHERE hc.status = 'up' AND hc.response_time_ms > 0), 0),
                       COUNT(*) FILTER (
                           WHERE hc.status = 'up' AND hc.response_time_ms > 0)
                FROM hosting_health_check hc
                WHERE hc.service_id = %s
                  AND hc.check_date >= %s AND hc.check_date < %s
                  AND """ + FILTRE_COMPTE + """
                GROUP BY hc.service_id
                ON CONFLICT (service_id, hour) DO UPDATE SET
                    check_count = EXCLUDED.check_count,
                    up_count = EXCLUDED.up_count,
                    response_sum_ms = EXCLUDED.response_sum_ms,
                    response_count = EXCLUDED.response_count
                """,
                (heure, service_id, heure, fin),
            )
        self.invalidate_model()

    @api.model
    def _apres_purge(self, seuil):
        """La purge a effacé les relevés bruts avant `seuil` : le cumul suit."""
        self.env.cr.execute(
            "DELETE FROM hosting_health_hourly WHERE hour < %s", (heure_de(seuil),))
        couvert = self._couvert_jusqu_a()
        if couvert and heure_de(seuil) < couvert:
            self._recalculer_plage(heure_de(seuil), min(heure_suivante(seuil), couvert))
        self.invalidate_model()

    # ------------------------------------------------------------------
    # Cron
    # ------------------------------------------------------------------

    @api.model
    def _cron_cumuler(self):
        """Cumule les heures closes depuis le dernier passage.

        Premier passage (cumul vide) : les `FENETRE_INITIALE_JOURS` derniers jours.
        Ensuite : depuis la couverture, et jamais moins que les
        `RELECTURE_HEURES` dernières heures.
        """
        maintenant = self.env.cr.now()
        fin = heure_de(maintenant)
        couvert = self._couvert_jusqu_a()
        if couvert:
            debut = min(couvert, fin - timedelta(hours=RELECTURE_HEURES))
        else:
            # Trente et un jours : la plus longue fenêtre du tableau en lit
            # trente, et la purge garde les relevés bruts trente jours par défaut.
            debut = heure_de(maintenant - timedelta(days=FENETRE_INITIALE_JOURS))
        self._recalculer_plage(debut, fin)
        _logger.info("hosting_health_hourly: hours %s to %s rolled up", debut, fin)
