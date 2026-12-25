# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Calendar side of the Metronome.

- the link between a block and the routine that posted it;
- the warning shown to whoever invites someone during a protected slot;
- shortened meetings, for the people who chose them.
"""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

# Set by web_save only: the web client's form (quick create included) saves through
# it, the synchronizations and imports call create directly. A meeting imported
# from Nextcloud or Google is never shortened.
FROM_FORM = "bf_metronome_from_form"
# Written by the routine only, as superuser. Any employee may write a colleague's
# non-private event: without this, tagging their meeting would hide it from their
# first-meeting detection, and tagging any event would stop their block from posting.
ROUTINE_FIELDS = ("bf_metronome_routine_id", "bf_metronome_date", "bf_metronome_done")


def shortened_minutes(minutes):
    """25 for 30, 40 for 45, 50 for 60, 80 for 90... None when left as is."""
    if minutes in (30, 45):
        return minutes - 5
    if minutes >= 60 and minutes % 30 == 0:
        return minutes - 10
    return None


def _command_partner_ids(commands):
    """Partner ids set or linked by ORM commands (the form sends Command.set or link)."""
    ids = set()
    for command in commands or []:
        if not isinstance(command, (list, tuple)) or not command:
            continue
        if command[0] == 6:
            ids |= set(command[2] or [])
        elif command[0] == 4:
            ids.add(command[1])
    return ids


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    bf_metronome_routine_id = fields.Many2one(
        "bf.metronome.routine", string="Posted by routine", readonly=True, copy=False,
        index="btree_not_null", ondelete="set null")
    # The day the routine handled, so that it posts once per day even if the
    # block is moved afterwards.
    bf_metronome_date = fields.Date(string="Routine day", readonly=True, copy=False)
    # A block archived by the routine once over, so that it leaves the calendar
    # and stays in the weekly reading. A block archived by the person is not "done": it
    # was given up, and protects nothing.
    bf_metronome_done = fields.Boolean(string="Over (archived by the routine)", readonly=True, copy=False)
    bf_metronome_protected_warning = fields.Char(
        string="Protected time", compute="_compute_bf_metronome_protected_warning",
        help="Invitees who protected this time with a work block. Nothing is blocked: "
             "the meeting can still be saved.")

    # ------------------------------------------------------------------ warning

    @api.depends("partner_ids", "start", "stop", "allday", "bf_block_type_id")
    @api.depends_context("uid")
    def _compute_bf_metronome_protected_warning(self):
        for event in self:
            event.bf_metronome_protected_warning = event._bf_metronome_protected_text()

    def _bf_metronome_protected_partners(self):
        """Invitees (other than the current user) with a busy work block over this event."""
        self.ensure_one()
        if self.bf_block_type_id or not self.start or not self.stop:
            return self.env["res.partner"]
        me = self.env.user.partner_id
        # _origin: in a form not saved yet, the invitees are new records whose ids
        # match nothing in a search.
        invitees = self.partner_ids._origin.filtered(lambda p: p != me)
        if not invitees:
            return self.env["res.partner"]
        if self.allday:
            start = datetime.combine(self.start_date or self.start.date(), time.min)
            stop = datetime.combine((self.stop_date or self.stop.date()) + timedelta(days=1), time.min)
        else:
            start, stop = self.start, self.stop
        own_id = self._origin.id
        Event = self.env["calendar.event"].sudo()
        # Only the fields compared are fetched: a superuser fetch of whole rows would put
        # the unmasked title of someone's private block in the shared cache.
        fetched = ["partner_ids", "attendee_ids", "allday", "start_date", "stop_date"]
        common = [
            ("bf_block_type_id", "!=", False),
            ("show_as", "=", "busy"),
            ("active", "=", True),
            ("partner_ids", "in", invitees.ids),
        ]
        if own_id:
            common.append(("id", "!=", own_id))
        timed = Event.search_fetch(
            common + [("allday", "=", False), ("start", "<", stop), ("stop", ">", start)], fetched)
        # All-day blocks are stored on naive dates: compared by day, in each invitee's time zone.
        days = Event.search_fetch(common + [
            ("allday", "=", True),
            ("start_date", "<=", stop.date()), ("stop_date", ">=", (start - timedelta(days=1)).date()),
        ], fetched)
        found = self.env["res.partner"]
        for partner in invitees:
            if timed.filtered(lambda e, p=partner: p in e.partner_ids and self._bf_attends(e, p)):
                found |= partner
                continue
            local_day = self._bf_local_day(partner)
            if local_day and days.filtered(
                    lambda e, p=partner, d=local_day: p in e.partner_ids and self._bf_attends(e, p)
                    and e.start_date <= d <= (e.stop_date or e.start_date)):
                found |= partner
        return found

    @api.model
    def _bf_attends(self, event, partner):
        attendee = event.attendee_ids.filtered(lambda a: a.partner_id == partner)
        return not attendee or any(a.state != "declined" for a in attendee)

    def _bf_local_day(self, partner):
        if self.allday:
            return self.start_date or (self.start and self.start.date())
        try:
            tz = ZoneInfo(partner.tz or self.env.user.tz or "UTC")
        except (KeyError, ValueError):
            tz = ZoneInfo("UTC")
        return self.start.replace(tzinfo=timezone.utc).astimezone(tz).date()

    def _bf_metronome_protected_text(self):
        partners = self._bf_metronome_protected_partners()
        if not partners:
            return False
        # Never the title of the block: it may be private.
        names = ", ".join(partners.mapped("name"))
        if len(partners) == 1:
            return _("%s has protected this time for focused work. The meeting can still be saved.", names)
        return _("%s have protected this time for focused work. The meeting can still be saved.", names)

    # ------------------------------------------------------------------ shortened meetings

    def web_save(self, vals, specification, next_id=None):
        if not self:
            self = self.with_context(**{FROM_FORM: True})
        return super(CalendarEvent, self).web_save(vals, specification, next_id=next_id)

    def write(self, vals):
        if not self.env.su and any(f in vals for f in ROUTINE_FIELDS):
            raise AccessError(_("Only a routine links a block to itself."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(f in vals for vals in vals_list for f in ROUTINE_FIELDS):
            raise AccessError(_("Only a routine links a block to itself."))
        if self.env.context.get(FROM_FORM) and not self.env.su \
                and self.env.user.sudo().bf_metronome_short_meetings:
            for vals in vals_list:
                self._bf_shorten(vals)
        return super().create(vals_list)

    @api.model
    def _bf_shorten(self, vals):
        """Shorten a meeting the person organizes with someone else, in place in ``vals``."""
        if vals.get("allday") or vals.get("bf_block_type_id") or vals.get("bf_metronome_routine_id") \
                or vals.get("recurrency"):
            return
        if vals.get("user_id", self.env.uid) != self.env.uid:
            return
        categ_ids = _command_partner_ids(vals.get("categ_ids"))
        if categ_ids and self.env["calendar.event.type"].browse(categ_ids).filtered("bf_is_block"):
            return
        others = _command_partner_ids(vals.get("partner_ids")) - {self.env.user.partner_id.id}
        if not others or not vals.get("start") or not vals.get("stop"):
            return
        start = fields.Datetime.to_datetime(vals["start"])
        stop = fields.Datetime.to_datetime(vals["stop"])
        minutes = int(round((stop - start).total_seconds() / 60))
        shorter = shortened_minutes(minutes)
        if not shorter:
            return
        vals["stop"] = start + timedelta(minutes=shorter)
        if "duration" in vals:
            vals["duration"] = shorter / 60.0
