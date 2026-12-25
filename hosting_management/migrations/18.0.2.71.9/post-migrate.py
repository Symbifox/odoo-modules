"""18.0.2.71.9 : remplir le cumul horaire des relevés de santé dès la montée.

Sans ce geste, le cumul attendrait le premier passage du cron (dix minutes au plus),
et le tableau de bord lirait d'ici là tout en brut : juste, mais lent. Le cron fait
ensuite le même geste ; le rejouer ne change rien (il recalcule ses heures).
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["hosting.health.hourly"]._cron_cumuler()
    # Table neuve, sans statistiques jusqu'au passage de l'autovacuum : juste après le
    # remplissage, le premier appel du tableau serait bien plus lent que les suivants.
    # On ne laisse pas le planificateur deviner.
    cr.execute("ANALYZE hosting_health_hourly")
    cr.execute("SELECT COUNT(*), MIN(hour), MAX(hour) FROM hosting_health_hourly")
    lignes, premiere, derniere = cr.fetchone()
    _logger.info("hosting_management 18.0.2.71.9: hourly roll-up filled, %s rows (%s to %s)",
                 lignes, premiere, derniere)
