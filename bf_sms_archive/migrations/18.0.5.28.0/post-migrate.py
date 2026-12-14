"""18.0.5.28.0 : nommer les fils depuis les carnets personnels (bf_dav_server).

Un fil sans fiche Odoo n'affichait que son numéro, même quand le propriétaire de
la ligne avait la personne dans un carnet personnel (un carnet Nextcloud versé
dans Odoo). On reprend les fils restés sans nom ni contact (« (Unknown) »,
le bouche-trou de l'export XML du téléphone, n'est pas un nom) : chacun est
nommé par les carnets de SON propriétaire (les siens, puis ceux qu'on lui
partage), seulement si le nom est unique. Un nom déjà connu ou une fiche
rattachée ne sont jamais touchés. Sans bf_dav_server, rien à faire.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    Thread = env["sms.archive.thread"]
    if not Thread._dav_books_available():
        return
    fils = Thread.search([
        ("partner_id", "=", False), ("phone_normalized", "!=", False),
    ]).filtered(lambda fil: not fil._has_real_name())
    nommes = fils._fill_name_from_dav_books()
    # Le pont optionnel des carnets (bf_sms_dav) fait suivre au nom d'un fil sa
    # carte, mais seulement si ce nom vient d'un carnet. Ceux nommés ici ne
    # portent pas sa marque (le pont n'est pas encore chargé) : leur liste
    # attend son installation, qui la relit et la retire. Un nom égal à la
    # carte ne suffit pas à les reconnaître : des noms venus de l'export du
    # téléphone peuvent être égaux à la carte.
    if nommes:
        ICP = env["ir.config_parameter"].sudo()
        cle = "bf_sms_dav.fils_a_suivre"
        deja = {int(i) for i in (ICP.get_param(cle) or "").split(",") if i.strip().isdigit()}
        nes = {fil.id for fil in fils if fil._has_real_name() and not fil.partner_id}
        ICP.set_param(cle, ",".join(str(i) for i in sorted(deja | nes)))
    # Un compte, jamais un nom ni un numéro : renseignements personnels (Loi 25).
    _logger.info(
        "bf_sms_archive 18.0.5.28.0 : %s fil(s) nommé(s) depuis les carnets"
        " sur %s sans nom", nommes, len(fils))
