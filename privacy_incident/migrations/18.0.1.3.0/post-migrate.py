"""18.0.1.3.0 : deux colonnes calculées et stockées dont la formule a changé.

Une colonne calculée et stockée ne se recalcule pas toute seule quand sa formule change : on
la rattrape ici.

1. `register_retention_until` : la conservation court de la FIN de la période de prise de
   connaissance. Avant, elle se calculait sur `awareness_date` seule. L'article 8 du Règlement
   sur les incidents de confidentialité compte cinq ans « après la date ou la période au cours
   de laquelle l'organisation a pris connaissance de l'incident ». Rattrapée en SQL : la valeur
   ne dépend que de deux colonnes de la même ligne. Le chiffre 5 est `REGISTER_RETENTION_YEARS`
   du modèle.

2. `register_gaps` et `register_complete` : le témoin « entrée complète » suit maintenant les
   règles de clôture (une mesure FAITE, un nombre de personnes plus grand que zéro, l'avis aux
   personnes selon l'article 6 du règlement, des textes qui ne sont pas que des espaces). Sans
   rattrapage, une entrée d'avant garderait « complète » à l'écran alors que la clôture la
   refuserait. Recalculé par l'ORM, avec la méthode du modèle : aucune formule recopiée ici.

Cette étape ne juge rien de l'état des données : elle ne touche ni l'état d'une entrée, ni
aucun champ saisi, n'écrit rien au fil et n'envoie rien. Elle ne lève jamais (un échec se lit
au journal, et le témoin se recalcule à la première écriture de l'entrée). Elle se rejoue sans
effet.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT count(*) FROM information_schema.columns
         WHERE table_name = 'privacy_incident'
           AND column_name IN ('awareness_date', 'awareness_date_end', 'register_retention_until')
    """)
    if cr.fetchone()[0] != 3:
        return
    cr.execute("""
        UPDATE privacy_incident
           SET register_retention_until =
               (GREATEST(awareness_date, awareness_date_end) + INTERVAL '5 years')::date
         WHERE awareness_date_end IS NOT NULL
           AND awareness_date IS NOT NULL
           AND register_retention_until IS DISTINCT FROM
               (GREATEST(awareness_date, awareness_date_end) + INTERVAL '5 years')::date
    """)
    _logger.info("%s entrée(s) du registre des incidents dont la conservation court "
                 "maintenant de la fin de la période de prise de connaissance", cr.rowcount)
    _recalculer_le_temoin(cr)


def _recalculer_le_temoin(cr):
    try:
        with cr.savepoint():
            env = api.Environment(cr, SUPERUSER_ID, {})
            Incident = env["privacy.incident"].with_context(active_test=False)
            entries = Incident.search([])
            if not entries:
                return
            before = {e.id: (e.register_gaps or "", e.register_complete) for e in entries}
            for name in ("register_gaps", "register_complete"):
                env.add_to_compute(Incident._fields[name], entries)
            entries.flush_recordset(["register_gaps", "register_complete"])
            changed = sum(1 for e in entries
                          if before[e.id] != (e.register_gaps or "", e.register_complete))
            _logger.info("témoin « entrée complète » recalculé sur %s entrée(s) du "
                         "registre des incidents, dont %s ont changé", len(entries), changed)
    except Exception:  # noqa: BLE001 - voir la docstring : cette étape ne lève jamais
        _logger.warning("témoin « entrée complète » non recalculé à la montée ; il se "
                        "recalcule à la première écriture de chaque entrée", exc_info=True)
