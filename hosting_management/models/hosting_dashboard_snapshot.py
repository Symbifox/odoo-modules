# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Chiffres gardés du tableau de bord d'hébergement.

À l'ouverture, le tableau peut servir le dernier calcul de la même personne
plutôt que de tout recalculer : c'est le réglage « Garder les chiffres du tableau
de bord (minutes) ». Le calcul gardé porte son heure, que l'écran affiche, et le
bouton « Actualiser » recalcule.

Un calcul gardé appartient à UNE personne, dans UNE langue et pour UN jeu de
sociétés : les chiffres suivent ses droits (les `search_count` du tableau
passent par les règles d'accès) et les libellés sa langue. Le servir à quelqu'un
d'autre lui montrerait ce qu'il ne voit pas.
"""

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

PARAM_MINUTES = "hosting.dashboard_keep_minutes"
MINUTES_PAR_DEFAUT = 15
MINUTES_MAX = 525600  # un an

#: Forme de la charge gardée. 🔴 À monter dès qu'une montée change les clés que
#: `get_dashboard_data` rend : sinon le JS neuf recevrait, pendant N minutes, un
#: calcul de l'ancienne forme.
FORME_DE_LA_CHARGE = 1


class HostingDashboardSnapshot(models.Model):
    _name = "hosting.dashboard.snapshot"
    _description = "Kept hosting dashboard figures"
    _order = "computed_at desc"

    user_id = fields.Many2one(
        comodel_name="res.users",
        string="User",
        required=True,
        ondelete="cascade",
        index=True,
    )
    key = fields.Char(
        string="Key",
        required=True,
        help="Language and companies the figures were computed for.",
    )
    computed_at = fields.Datetime(string="Computed at", required=True)
    payload = fields.Json(string="Figures")

    _sql_constraints = [
        ("user_key_uniq", "unique(user_id, key)",
         "One kept computation per user, language and set of companies."),
    ]

    @api.model
    def _minutes_gardees(self):
        """Le réglage, borné : un nombre illisible ou négatif ne garde rien, et
        un nombre démesuré ne garde qu'un an (au-delà, le seuil sortait des dates
        possibles et le tableau ne s'ouvrait plus)."""
        brut = self.env["ir.config_parameter"].sudo().get_param(
            PARAM_MINUTES, str(MINUTES_PAR_DEFAUT))
        try:
            return min(max(int(brut), 0), MINUTES_MAX)
        except (TypeError, ValueError):
            return 0

    @api.model
    def _cle(self):
        # `env.companies`, et non le contexte brut : il refuse une société que la
        # personne n'a plus, au lieu de lui servir le calcul fait avec elle.
        societes = self.env.companies.ids
        return "v%s|%s|%s" % (
            FORME_DE_LA_CHARGE,
            self.env.lang or "en_US",
            ",".join(str(i) for i in sorted(societes)),
        )

    @api.model
    def _lire(self):
        """Le calcul gardé de cette personne s'il est assez frais, sinon None."""
        minutes = self._minutes_gardees()
        if not minutes:
            return None
        # Le calcul se lisait sous les droits de la personne : quelqu'un qui a
        # perdu l'accès à l'hébergement ne relit pas son dernier calcul.
        # Le recalcul, lui, lève l'erreur d'accès d'avant.
        if not self.env.user.has_group("hosting_management.group_hosting_user"):
            return None
        seuil = fields.Datetime.subtract(self.env.cr.now(), minutes=minutes)
        garde = self.sudo().search([
            ("user_id", "=", self.env.uid),
            ("key", "=", self._cle()),
            ("computed_at", ">=", seuil),
        ], limit=1)
        if not garde or not garde.payload:
            return None
        if self._etat_a_change(garde):
            return None
        return garde

    @api.model
    def _etat_a_change(self, garde):
        """🔴 On rouvre le tableau APRÈS une alerte : c'est le moment où un calcul
        gardé tout vert mentirait. Pas de gardé si l'état
        courant d'un seul service diffère de celui du calcul : une panne a
        commencé, une autre a fini, un service est apparu ou sorti.

        L'état courant se relit comme le tableau le calcule (dernier relevé non
        exclu, `unknown` sans relevé), en quelques millisecondes. ⚠️ Pas « un
        relevé non vert depuis le calcul » : un service en panne chronique en
        écrit un chaque minute, et le gardé ne servirait jamais.
        """
        garde_etats = {
            ligne.get("service_id"): ligne.get("current_status")
            for ligne in (garde.payload.get("uptime_by_service") or [])
        }
        self.env["hosting.health.check"].flush_model()
        self.env.cr.execute("""
            SELECT hs.id, COALESCE(lc.status, 'unknown')
            FROM hosting_service hs
            LEFT JOIN LATERAL (
                SELECT status FROM hosting_health_check hc
                WHERE hc.service_id = hs.id
                  AND NOT hc.excluded_from_stats
                ORDER BY hc.check_date DESC, hc.id DESC
                LIMIT 1
            ) lc ON true
            WHERE hs.state = 'active' AND hs.active
              AND NOT COALESCE(hs.health_exempt, false)
        """)
        return dict(self.env.cr.fetchall()) != garde_etats

    @api.model
    def _garder(self, payload, computed_at):
        """Range le calcul. Un échec ne coûte qu'un recalcul à la prochaine
        ouverture : il ne doit jamais faire échouer l'affichage."""
        if not self._minutes_gardees():
            return
        Garde = self.sudo()
        valeurs = {"payload": payload, "computed_at": computed_at}
        try:
            with self.env.cr.savepoint():
                existant = Garde.search([
                    ("user_id", "=", self.env.uid), ("key", "=", self._cle()),
                ], limit=1)
                if existant:
                    existant.write(valeurs)
                else:
                    Garde.create(dict(valeurs, user_id=self.env.uid, key=self._cle()))
                Garde.flush_model()
        except Exception:  # noqa: BLE001
            # Deux onglets de la même personne rangent en même temps (l'autre a
            # gagné, son calcul vaut le nôtre), ou une valeur que le champ Json
            # refuse : le savepoint a tout annulé, et
            # l'affichage ne doit pas tomber pour un cache.
            _logger.info("hosting dashboard: kept figures not stored", exc_info=True)
