"""bf_claude_chat 18.0.1.46.0 : les conversations déjà rattachées à
une fiche sensible deviennent privées. Voir `_bf_gen_rafraichir_portees`.

`end-migrate` : tous les modules sont chargés, donc toutes les portées déclarées.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    n = env["claude.chat.session"]._bf_gen_rafraichir_portees()
    _logger.info("Gen 1.46.0 : %s conversation(s) rattachée(s) à une fiche sensible rendue(s) privée(s)", n)
