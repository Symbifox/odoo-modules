"""Les textos que le rejeu de VOIP.ms a fait passer pour des MMS.

VOIP.ms rejoue en lot les rappels qu'il tient pour échoués, avec « media={MEDIA} »
non remplacé. Le webhook en faisait une pièce texte et marquait le message MMS :
il s'affichait « Média ». Le contrôleur écarte maintenant ce jeton ; on répare
ici ce qui est déjà entré. Motif exact et sans effet au second passage : voir
``sms.archive.message._repair_unfilled_media_token``.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    repares = env["sms.archive.message"]._repair_unfilled_media_token()
    # Un compte, jamais un corps ni un numéro : renseignements personnels (Loi 25).
    _logger.info(
        "bf_sms_archive 18.0.5.30.0 : %s message(s) rendu(s) SMS"
        " ({MEDIA} non remplacé)", repares)
