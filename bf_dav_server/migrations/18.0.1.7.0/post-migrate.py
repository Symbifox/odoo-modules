# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""18.0.1.7.0: the cards stored so far get the columns the screen lists and
searches (organization, numbers, emails). Read from each vCard, written in SQL:
the cards did not change, so neither their date nor their book's sync token moves.

Written not to raise: a card that cannot be read keeps empty columns, and a
failure here leaves the cards as they were. Nothing fills them later on its
own (this script runs once): the log then says how to, from an Odoo shell."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    try:
        with cr.savepoint():
            env = api.Environment(cr, SUPERUSER_ID, {})
            done = env["bf.dav.card"]._bf_dav_backfill_columns()
        _logger.info("bf_dav_server 18.0.1.7.0: %s card(s) given their search columns", done)
    except Exception as err:  # noqa: BLE001 - never a reason to refuse the upgrade
        # The type only: an error may quote what a card says.
        _logger.error(
            "bf_dav_server 18.0.1.7.0: search columns NOT filled (%s), cards left as they were. To fill them, "
            "from an Odoo shell: env['bf.dav.card']._bf_dav_backfill_columns(); env.cr.commit()", type(err).__name__)
