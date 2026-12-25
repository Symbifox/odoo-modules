# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Align the index of every calendar on its hex, once."""

import logging

from odoo.addons.bf_color.models.color_utils import nearest_index

from .models.dav_calendar import hex_of

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Each calendar's index becomes the nearest palette entry of its hex.

    Writing ``odoo_color`` repaints the calendar's events (bf_dav_server): the
    events of a calendar green in apps stop showing blue. The hex is never
    changed here. A calendar without a readable hex is left as it is.
    """
    calendars = env["bf.dav.calendar"].sudo().with_context(active_test=False).search([])
    moved = 0
    for cal in calendars:
        own = hex_of(cal.color)
        if not own:
            continue
        index = nearest_index(own)
        if index and index != cal.odoo_color:
            # Written alone, the index would move the hex to the palette: both go together.
            cal.write({"color": cal.color, "odoo_color": index})
            moved += 1
    _logger.info("bf_dav_server_color: %d calendar(s), %d index aligned on the hex", len(calendars), moved)
