"""18.0.11.87.0 : les relances excluent nos propres adresses.

Le cron des relances tourne aux six heures et la montée ne le déclenche pas :
sans ce recalcul, la tuile « Relances » et le dossier garderaient leurs
lignes d'avant (près de trois fois trop, sur une boîte réelle) jusqu'au
prochain passage.

Range aussi les avis de réponse d'agenda déjà en boîte dont l'agenda porte la
réponse : la relève ne range que ceux qui arrivent.

⚠️ Un échec ici ne doit pas faire tomber la montée : le cron referait le même
calcul au passage suivant. D'où le `try` et un point de sauvegarde.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    try:
        with cr.savepoint():
            ranges = env["bf.email"]._bf_ranger_avis_de_reponse_en_place()
        _logger.info("bf_email 11.87.0 : %s avis de réponse d'agenda rangés", ranges)
    except Exception:
        _logger.exception(
            "bf_email 11.87.0 : avis de réponse d'agenda laissés en boîte")
    try:
        with cr.savepoint():
            restantes = env["bf.email"]._cron_flag_awaiting_reply()
    except Exception:
        _logger.exception(
            "bf_email 11.87.0 : recalcul des relances reporté au prochain cron")
        return
    _logger.info("bf_email 11.87.0 : %s relances à faire après recalcul", restantes)
