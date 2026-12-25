# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Agenda and minutes, calendar by calendar.

A calendar for apps whose box « Agenda and minutes » is off exempts its
events from both (``bf_skip_agenda``) and keeps them off the meetings
dashboard (``bf_skip_dashboard``), the two boxes of bf_meeting. Same rule as
the tags of bf_meeting: the exemption is set, never taken back. An event
that leaves the calendar keeps it, and switching the box on again asks for
nothing on events already exempted: a box that unticks itself would bring
back on the dashboard meetings taken off it on purpose.
"""

import re
import unicodedata

from odoo import api, fields, models

SKIPS = ("bf_skip_agenda", "bf_skip_dashboard")
# What bf_meeting stores from them (``_compute_bf_doc_states``).
STATES = ("bf_agenda_state", "bf_minutes_state")

# Calendars that never hold meetings to prepare: a personal calendar, birthdays.
# Read in the name and the address, lowercased and without accents, as WHOLE
# words: a part of a word caught « Persona » or
# « personnalisé ». « personnel » stays ambiguous (« Réunions du personnel »),
# so a default calendar is never turned off by its name: it is where the
# meetings someone organizes in Odoo are born.
NO_FOLLOWUP_WORDS = re.compile(
    r"\b(perso|personnel|personal|birthdays?|namedays?|anniversaires?)\b")


def no_followup_by_name(*texts):
    """True when a calendar's name or address says it is personal or birthdays."""
    text = " ".join(t for t in texts if isinstance(t, str)).lower()
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return bool(NO_FOLLOWUP_WORDS.search(text))


class BfDavCalendar(models.Model):
    _inherit = "bf.dav.calendar"

    bf_meeting_followup = fields.Boolean(
        string="Agenda and minutes", default=True,
        help="Off: the events of this calendar ask for neither an agenda nor minutes, and stay "
             "off the meetings dashboard. Turning it off exempts the events already there; "
             "turning it on again takes no exemption back.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "bf_meeting_followup" not in vals and not vals.get("is_default") \
                    and no_followup_by_name(vals.get("name"), vals.get("slug")):
                vals["bf_meeting_followup"] = False
        calendars = super().create(vals_list)
        calendars.filtered(lambda c: not c.bf_meeting_followup)._bf_exempt_events()
        return calendars

    def write(self, vals):
        turned_off = self.filtered("bf_meeting_followup") if vals.get("bf_meeting_followup") is False \
            and "bf_meeting_followup" in vals else self.browse()
        result = super().write(vals)
        turned_off._bf_exempt_events()
        return result

    def _bf_exempt_events(self):
        """Exempt the events of these calendars, past and future, active ones.

        🔴 In SQL, not through the ORM: an ORM write
        moves ``write_date``, which is part of the CalDAV etag. Without a
        journal entry the apps are never told, and the next edit from a phone
        carries the old etag and gets 412: on the thousands of events of a
        personal and a birthday calendar. Journaling instead would make every app fetch
        them all again for a change that is not in the event (the two boxes
        never reach the iCalendar). So the two columns are set where they are
        false, ``write_date`` untouched, and what Odoo stores from them
        (bf_meeting's agenda and minutes states) is set with them.
        """
        if not self:
            return 0
        Event = self.env["calendar.event"].sudo()
        events = Event.search([
            ("bf_dav_calendar_id", "in", self.ids),
            "|", (SKIPS[0], "=", False), (SKIPS[1], "=", False),
        ])
        if not events:
            return 0
        Event.flush_model(list(SKIPS + STATES))
        # 🔴 The two states go in the same UPDATE, and NOTHING is handed back
        # to Odoo to recompute. Letting it recompute them stamps ``write_date``
        # (``_write_multi`` sets it « not for computed fields » too), and with
        # the cache invalidated it has no old value to compare: it rewrites
        # them all. Seen at an installation: ``modified`` then ``flush_all``
        # stamped every event of the two calendars, so every etag. bf_meeting's rule is explicit
        # (an exemption wins, both states are « skipped »), and they are the
        # only stored fields computed from the two boxes (measured: only
        # ``_compute_bf_doc_states`` depends on ``bf_skip_agenda``, nothing on
        # ``bf_skip_dashboard``).
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_skip_agenda = TRUE, bf_skip_dashboard = TRUE, "
            "bf_agenda_state = 'skipped', bf_minutes_state = 'skipped' "
            "WHERE id = ANY(%s)", [events.ids])
        events.invalidate_recordset(list(SKIPS + STATES))
        return len(events)


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        events._bf_followup_exempt()
        return events

    def write(self, vals):
        result = super().write(vals)
        if vals.get("bf_dav_calendar_id"):
            self._bf_followup_exempt()
        return result

    def _bf_followup_exempt(self):
        """Events that live in a calendar without agenda and minutes are exempted from both."""
        targets = self.sudo().filtered(
            lambda e: e.bf_dav_calendar_id and not e.bf_dav_calendar_id.bf_meeting_followup)
        if not targets:
            return
        quiet = targets.with_context(bf_dav_no_journal=True, mail_notrack=True, tracking_disable=True)
        for field in SKIPS:
            pending = quiet.filtered(lambda e, f=field: not e[f])
            if pending:
                pending.write({field: True})
