# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Personal and birthday calendars: no agenda, no minutes."""

import logging

from .models.dav_calendar import no_followup_by_name

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Turn the box off on the calendars whose name says personal or birthdays.

    Their events, past and future, are exempted with it. Every other calendar
    keeps « Agenda and minutes » on, as before.
    """
    calendars = env["bf.dav.calendar"].sudo().with_context(active_test=False).search([])
    # Never a default calendar: the meetings its owner organizes in Odoo are born there.
    off = calendars.filtered(lambda c: not c.is_default and no_followup_by_name(c.name, c.slug))
    off.write({"bf_meeting_followup": False})
    _logger.info("bf_dav_server_meeting: %d calendar(s), turned off: %s",
                 len(calendars), ", ".join(off.mapped("name")) or "none")
