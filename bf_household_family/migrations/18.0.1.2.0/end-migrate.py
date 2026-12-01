"""bf_household_family 18.0.1.2.0 : la carte d'urgence, l'assistant et le lien
de la gardienne déclarent eux-mêmes la portée santé du verrou de Gen. Si Gen porte déjà le verrou, les conversations déjà rattachées à l'un
d'eux deviennent privées, même sans le pont Healthy Fox (Gen ne calcule la
portée d'une conversation qu'à sa création).

`end-migrate` : Gen est chargé, quel que soit l'ordre des modules.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def rafraichir_les_conversations_de_gen(env):
    """Rend le nombre de conversations rendues privées, ou None sans Gen."""
    if "claude.chat.session" not in env:
        return None
    Session = env["claude.chat.session"]
    if not hasattr(Session, "_bf_gen_rafraichir_portees"):
        return None
    n = Session.sudo()._bf_gen_rafraichir_portees()
    _logger.info("bf_household_family : %s conversation(s) Gen sur une carte d'urgence "
                 "ou un lien rendue(s) privée(s)", n)
    return n


def migrate(cr, version):
    if not version:
        return
    rafraichir_les_conversations_de_gen(api.Environment(cr, SUPERUSER_ID, {}))
