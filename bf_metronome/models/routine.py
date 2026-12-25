# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Routines: a rule per person that protects their calendar every night.

At the routine's posting time, the next day is blocked with a work block of
bf_calendar_block: until the first meeting of that day, the whole day, or a
fixed hour. The first meeting is read at posting time, not days ahead, which
is why the block is posted the night before rather than as a recurring event.

Design choices:
- the time zone is chosen per routine: the person's, the organization's, or a
  named one (a person who lives in one time zone and keeps the hours of another);
- the block is posted over whatever is already there: nothing is moved,
  declined or deleted, and the calendar shows the overlap.
"""

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.base.models.res_partner import _tz_get

_logger = logging.getLogger(__name__)

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_RUN_TIME = 23 + 55 / 60.0
# A change of these fields can make a day due at once: it is skipped when under way.
TIMING_FIELDS = ("run_time", "start_time", "end_mode", "end_time", "tz_mode", "tz_chosen",
                 "company_id", *WEEKDAYS)


def float_to_time(value):
    """23.9167 -> 23:55. Rounded to the minute; 24:00 and beyond is refused upstream."""
    minutes = int(round((value or 0.0) * 60))
    minutes = max(0, min(minutes, 24 * 60 - 1))
    return time(minutes // 60, minutes % 60)


def local_to_utc(day, value, tz):
    """Naive UTC datetime of ``day`` at the local time ``value`` (float hours) in ``tz``."""
    moment = datetime.combine(day, float_to_time(value)).replace(tzinfo=tz)
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


class MetronomeRoutine(models.Model):
    _name = "bf.metronome.routine"
    _description = "Metronome: calendar routine"
    _order = "user_id, sequence, id"

    name = fields.Char(required=True, translate=False)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    user_id = fields.Many2one(
        "res.users", string="Person", required=True, readonly=True, index=True,
        default=lambda self: self.env.user, ondelete="cascade")
    assigned_by_id = fields.Many2one(
        "res.users", string="Set up by", readonly=True, copy=False, ondelete="set null",
        help="The administrator who set this routine up for a team. It is still yours: "
             "change it or archive it as you like.")
    team_key = fields.Char(
        string="Team preset", readonly=True, copy=False, index="btree_not_null",
        help="The preset an administrator gave the team. It does not follow later changes "
             "of the routine: applying the preset again recognizes the routine by it.")
    company_id = fields.Many2one(
        "res.company", string="Organization", required=True,
        default=lambda self: self.env.company,
        help="Its time zone is used when the routine follows the organization's time.")
    preset = fields.Selection([
        ("custom", "Custom"),
        ("protected_morning", "Protected morning"),
        ("no_meeting_day", "No-meeting day"),
        ("daily_focus", "Daily focus"),
        ("weekly_review", "Weekly review"),
    ], default="custom", required=True,
        help="A starting point taken from a time management system. Choosing one "
             "fills the routine; everything can still be changed.")
    block_type_id = fields.Many2one(
        "calendar.event.type", string="Block type", required=True,
        domain=[("bf_is_block", "=", True)],
        default=lambda self: self.env.ref("bf_calendar_block.block_focus", raise_if_not_found=False),
        help="The work block posted in the calendar. Its availability decides whether "
             "online booking still offers that time.")
    mon = fields.Boolean("Monday", default=True)
    tue = fields.Boolean("Tuesday", default=True)
    wed = fields.Boolean("Wednesday", default=True)
    thu = fields.Boolean("Thursday", default=True)
    fri = fields.Boolean("Friday", default=True)
    sat = fields.Boolean("Saturday")
    sun = fields.Boolean("Sunday")
    tz_mode = fields.Selection([
        ("person", "My time zone"),
        ("organization", "The organization's time zone"),
        ("chosen", "A time zone I choose"),
    ], string="Time zone", default="person", required=True)
    tz_chosen = fields.Selection(
        _tz_get, string="Chosen time zone",
        help="The routine keeps the hours of this time zone, whatever yours is: posting "
             "time, start and end of the block, changes of hour included. A whole-day "
             "block is posted on the date, as any all-day event.")
    tz = fields.Char(string="Time zone used", compute="_compute_tz")
    run_time = fields.Float(
        string="Posted at", default=DEFAULT_RUN_TIME, required=True,
        help="When the routine reads the calendar and posts the block. A posting time "
             "later than the start of the block posts it for the next day.")
    start_time = fields.Float(string="Block starts at", default=8.0, required=True)
    end_mode = fields.Selection([
        ("first_meeting", "Until my first meeting"),
        ("whole_day", "The whole day"),
        ("fixed", "Until a fixed time"),
    ], string="Block until", default="first_meeting", required=True)
    end_time = fields.Float(
        string="Ends at", default=12.0,
        help="Until a fixed time: the end of the block. Until my first meeting: "
             "the latest end, used when the day has no meeting before it.")
    min_minutes = fields.Integer(
        string="Shortest block (minutes)", default=15,
        help="Until my first meeting: no block is posted when the meeting leaves less than this.")
    last_target_date = fields.Date(string="Last day handled", readonly=True, copy=False)
    last_result = fields.Char(string="Last result", readonly=True, copy=False)
    event_ids = fields.One2many("calendar.event", "bf_metronome_routine_id", string="Blocks posted")
    event_count = fields.Integer(compute="_compute_event_count")
    week_protected_hours = fields.Float(
        string="Protected this week", compute="_compute_week_hours", digits=(16, 2),
        help="Working hours covered by this routine's blocks this week.")
    week_kept_hours = fields.Float(
        string="Kept free of meetings", compute="_compute_week_hours", digits=(16, 2),
        help="The block is posted over what is already there: a meeting can still land in it.")

    _sql_constraints = [
        ("min_minutes_positive", "CHECK(min_minutes >= 0)", "The shortest block cannot be negative."),
    ]

    # ------------------------------------------------------------------ fields

    @api.depends("tz_mode", "tz_chosen", "company_id", "user_id")
    def _compute_tz(self):
        for routine in self:
            routine.tz = routine._bf_tz_name()

    def _compute_event_count(self):
        # Archived blocks included: they were posted (they are archived once over).
        data = self.env["calendar.event"].with_context(active_test=False)._read_group(
            [("bf_metronome_routine_id", "in", self.ids)], ["bf_metronome_routine_id"], ["__count"])
        counts = {routine.id: count for routine, count in data}
        for routine in self:
            routine.event_count = counts.get(routine.id, 0)

    def _compute_week_hours(self):
        Week = self.env["bf.metronome.week"]
        for routine in self:
            if not routine.id or not routine.user_id:
                routine.week_protected_hours = routine.week_kept_hours = 0.0
                continue
            figures = Week._bf_current_week_protected(routine.user_id, routines=routine)
            routine.week_protected_hours = figures["protected"]
            routine.week_kept_hours = figures["kept"]

    @api.constrains("run_time", "start_time", "end_time", "end_mode")
    def _check_times(self):
        for routine in self:
            for value in (routine.run_time, routine.start_time, routine.end_time):
                if value < 0 or value >= 24:
                    raise ValidationError(_("Times are between 00:00 and 23:59."))
            if routine.end_mode != "whole_day" and routine.end_time <= routine.start_time:
                raise ValidationError(_("The block must end after it starts."))

    @api.constrains("tz_mode", "tz_chosen")
    def _check_tz_chosen(self):
        for routine in self:
            if routine.tz_mode != "chosen":
                continue
            try:
                ZoneInfo(routine.tz_chosen or "")
            except (KeyError, ValueError):
                raise ValidationError(_("Choose the time zone of the routine.")) from None

    @api.constrains("block_type_id")
    def _check_block_type(self):
        for routine in self:
            if not routine.block_type_id.bf_is_block:
                raise ValidationError(_("A routine posts a work block: choose a work block type."))

    @api.constrains(*WEEKDAYS)
    def _check_days(self):
        for routine in self:
            if not any(routine[d] for d in WEEKDAYS):
                raise ValidationError(_("Choose at least one day."))

    # ------------------------------------------------------------------ presets

    def _bf_preset_values(self, preset):
        ref = self.env.ref
        week = dict.fromkeys(WEEKDAYS, False)
        workdays = dict(week, mon=True, tue=True, wed=True, thu=True, fri=True)
        focus = ref("bf_calendar_block.block_focus", raise_if_not_found=False)
        catch_up = ref("bf_calendar_block.block_catch_up", raise_if_not_found=False)
        presets = {
            # First hours protected until the first meeting (time blocking, "eat the frog").
            "protected_morning": dict(workdays, name=_("Protected morning"), block_type_id=focus,
                                      start_time=8.0, end_mode="first_meeting", end_time=12.0),
            # One day a week without meetings.
            "no_meeting_day": dict(week, wed=True, name=_("No-meeting day"), block_type_id=focus,
                                   start_time=8.0, end_mode="whole_day", end_time=17.0),
            # Two hours of deep work every working day.
            "daily_focus": dict(workdays, name=_("Daily focus"), block_type_id=focus,
                                start_time=9.0, end_mode="fixed", end_time=11.0),
            # The weekly review of Getting Things Done.
            "weekly_review": dict(week, fri=True, name=_("Weekly review"),
                                  block_type_id=catch_up or focus,
                                  start_time=15.0, end_mode="fixed", end_time=16.0),
        }
        vals = presets.get(preset)
        if not vals:
            return {}
        vals["run_time"] = DEFAULT_RUN_TIME
        if vals.get("block_type_id"):
            vals["block_type_id"] = vals["block_type_id"].id
        else:
            vals.pop("block_type_id")
        return vals

    @api.onchange("preset")
    def _onchange_preset(self):
        for routine in self:
            vals = routine._bf_preset_values(routine.preset)
            if vals:
                routine.update(vals)

    # ------------------------------------------------------------------ ownership

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # A routine writes in a calendar: only its owner sets it up.
            if not self.env.su:
                vals["user_id"] = self.env.uid
                vals.pop("assigned_by_id", None)
                vals.pop("team_key", None)
            if vals.get("preset") and vals["preset"] != "custom":
                vals.update({k: v for k, v in self._bf_preset_values(vals["preset"]).items()
                             if k not in vals})
        routines = super().create(vals_list)
        routines._bf_skip_current_posting()
        return routines

    def write(self, vals):
        if ("user_id" in vals or "assigned_by_id" in vals or "team_key" in vals) and not self.env.su:
            raise AccessError(_("A routine belongs to the person whose calendar it protects."))
        reactivated = self.filtered(lambda r: not r.active) if vals.get("active") else self.browse()
        # A changed rule applies from the next posting: a day already handled is not
        # handled again (its block may have been deleted on purpose). A new posting time,
        # time zone or day could otherwise make due at once a block that has begun; a
        # block not begun yet is still posted. (A time zone changed in the person's or the
        # organization's preferences is not seen here: the chosen mode is immune to it.)
        retimed = self if any(f in vals for f in TIMING_FIELDS) else self.browse()
        result = super().write(vals)
        reactivated._bf_skip_current_posting()
        (retimed - reactivated)._bf_skip_current_posting(started_only=True)
        return result

    def unlink(self):
        """A team routine is archived rather than deleted: applying the preset again
        must not bring back what the person put aside."""
        team = self.filtered("team_key") if not self.env.su else self.browse()
        if team:
            team.write({"active": False})
        return super(MetronomeRoutine, self - team).unlink()

    def _bf_skip_current_posting(self, now=None, started_only=False):
        """A new (or reactivated) routine starts with the NEXT posting. The posting
        already due may be for today, or yesterday: posting it now would close a day
        under way, over the person's meetings, a few minutes after the routine appeared.

        ``started_only``: a changed rule skips the day due only once it has begun (its
        block would start in the past); a day still ahead is posted as usual."""
        now = now or fields.Datetime.now()
        for routine in self.sudo():
            _run, day = routine._bf_due(now)
            if routine.last_target_date and routine.last_target_date >= day:
                continue
            if started_only and not routine._bf_day_started(day, now):
                continue
            routine.last_target_date = day
            if started_only:
                routine.with_context(lang=routine.user_id.lang or self.env.lang).last_result = _(
                    "%(day)s: the block had begun when the routine changed; "
                    "the routine starts again with the next posting.", day=day)

    def _bf_day_started(self, day, now):
        """Has the block of ``day`` (or, all day, the day itself) begun at ``now``?"""
        self.ensure_one()
        if self.end_mode == "whole_day":
            return day <= now.replace(tzinfo=timezone.utc).astimezone(self._bf_zone()).date()
        return local_to_utc(day, self.start_time, self._bf_zone()) <= now

    # ------------------------------------------------------------------ time

    def _bf_tz_name(self):
        self.ensure_one()
        if self.tz_mode == "chosen" and self.tz_chosen:
            try:
                ZoneInfo(self.tz_chosen)
                return self.tz_chosen
            except (KeyError, ValueError):
                pass  # an unknown name: the usual fallbacks below, never UTC
        organization = [self.company_id.sudo().partner_id.tz,
                        self.env["ir.config_parameter"].sudo().get_param("bf_timezone.default_tz")]
        person = [self.user_id.sudo().tz]
        # Never UTC while a zone is known: an empty organization time zone (the usual case)
        # falls back on the person's, and the other way round.
        candidates = organization + person if self.tz_mode == "organization" else person + organization
        for name in candidates:
            if not name:
                continue
            try:
                ZoneInfo(name)
                return name
            except (KeyError, ValueError):
                continue
        return "UTC"

    def _bf_zone(self):
        return ZoneInfo(self._bf_tz_name())

    def _bf_due(self, now):
        """(moment of the last posting due, day it blocks), for ``now`` in naive UTC."""
        self.ensure_one()
        tz = self._bf_zone()
        local_now = now.replace(tzinfo=timezone.utc).astimezone(tz)
        run = datetime.combine(local_now.date(), float_to_time(self.run_time)).replace(tzinfo=tz)
        if run > local_now:
            run -= timedelta(days=1)
        offset = 1 if self.run_time >= self.start_time else 0
        return run, run.date() + timedelta(days=offset)

    def _bf_day_selected(self, day):
        return bool(self[WEEKDAYS[day.weekday()]])

    # ------------------------------------------------------------------ posting

    def _bf_first_meeting_start(self, start, cap):
        """Start of the person's first meeting overlapping [start, cap), naive UTC, or None.

        A meeting: busy, not all day, not declined by the person, with at least one
        other attendee, and not a block of this module.
        """
        self.ensure_one()
        partner = self.user_id.partner_id
        attendees = self.env["calendar.attendee"].sudo().search([
            ("partner_id", "=", partner.id),
            ("state", "!=", "declined"),
            ("event_id.active", "=", True),
            ("event_id.allday", "=", False),
            ("event_id.show_as", "=", "busy"),
            ("event_id.start", "<", cap),
            ("event_id.stop", ">", start),
            ("event_id.bf_metronome_routine_id", "=", False),
        ])
        meetings = attendees.event_id.filtered(lambda e: len(e.partner_ids) >= 2)
        return min(meetings.mapped("start")) if meetings else None

    def _bf_window(self, day):
        """(vals of the block, None) or (None, reason it is not posted)."""
        self.ensure_one()
        tz = self._bf_zone()
        if self.end_mode == "whole_day":
            # All-day events are stored as naive dates (the calendar's convention).
            return {
                "allday": True,
                "start": datetime.combine(day, time(8, 0)),
                "stop": datetime.combine(day, time(18, 0)),
            }, None
        start = local_to_utc(day, self.start_time, tz)
        stop = local_to_utc(day, self.end_time, tz)
        if self.end_mode == "first_meeting":
            first = self._bf_first_meeting_start(start, stop)
            if first is not None:
                if first <= start:
                    return None, _("%(day)s: a meeting is already under way at the start of the block.",
                                   day=day)
                stop = first
            if stop - start < timedelta(minutes=self.min_minutes):
                return None, _("%(day)s: the first meeting leaves less than %(minutes)s minutes.",
                               day=day, minutes=self.min_minutes)
        return {"allday": False, "start": start, "stop": stop}, None

    def _bf_post(self, now=None):
        """Post the block due at ``now`` (naive UTC), once per routine and day."""
        self.ensure_one()
        # The results and the note of the block are read by the person: in their language.
        self = self.with_context(lang=self.user_id.lang or self.env.lang)  # noqa: PLW0642
        now = now or fields.Datetime.now()
        run, day = self._bf_due(now)
        if self.last_target_date and self.last_target_date >= day:
            return self.env["calendar.event"]
        if not self._bf_day_selected(day):
            return self.env["calendar.event"]
        user = self.user_id
        if not user.active or user.share:
            return self.env["calendar.event"]
        Event = self.env["calendar.event"].sudo().with_context(active_test=False)
        if Event.search_count([("bf_metronome_routine_id", "=", self.id), ("bf_metronome_date", "=", day)]):
            self.sudo().write({"last_target_date": day})
            return self.env["calendar.event"]
        window, reason = self._bf_window(day)
        today = now.replace(tzinfo=timezone.utc).astimezone(self._bf_zone()).date()
        if window and window["allday"] and day < today:
            window, reason = None, _("%(day)s: the block would already be over.", day=day)
        if window and not window["allday"] and window["stop"] <= now:
            window, reason = None, _("%(day)s: the block would already be over.", day=day)
        if not window:
            self.sudo().write({"last_target_date": day, "last_result": reason})
            return self.env["calendar.event"]
        company = self.company_id if self.company_id in user.company_ids else user.company_id
        vals = dict(
            window,
            name=self.name,
            user_id=user.id,
            partner_ids=[Command.set([user.partner_id.id])],
            bf_block_type_id=self.block_type_id.id,
            description=Markup("<p>%s</p>") % _(
                "Posted by your routine “%(name)s” (Metronome > My routines). "
                "Delete this block or change the routine as you like.", name=self.name),
        )
        # As the person, with their rights: the block is theirs, as if they had put it there.
        event = self.env["calendar.event"].with_user(user).with_company(company).with_context(
            tz=self._bf_tz_name(), no_mail_to_attendees=True, mail_create_nolog=True,
            mail_create_nosubscribe=True, mail_notrack=True,
        ).create(vals)
        # The link to the routine is written as superuser only (see calendar_event.py).
        event.sudo().with_context(mail_notrack=True).write(
            {"bf_metronome_routine_id": self.id, "bf_metronome_date": day})
        if window["allday"]:
            result = _("%(day)s: blocked all day.", day=day)
        else:
            tz = self._bf_zone()
            fmt = lambda m: m.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%H:%M")  # noqa: E731
            result = _("%(day)s: blocked from %(start)s to %(stop)s.",
                       day=day, start=fmt(window["start"]), stop=fmt(window["stop"]))
        self.sudo().write({"last_target_date": day, "last_result": result})
        return event.sudo()

    @api.model
    def _cron_bf_metronome_post(self):
        now = fields.Datetime.now()
        for routine in self.sudo().search([]):
            try:
                with self.env.cr.savepoint():
                    routine._bf_post(now)
            except Exception as error:  # one routine must not stop the others
                _logger.exception("Metronome: routine %s failed", routine.id)
                with self.env.cr.savepoint():
                    routine.write({"last_result": _("Not posted: %s", str(error)[:200])})
        try:
            with self.env.cr.savepoint():
                self._bf_archive_over(now)
        except Exception:  # the postings above are kept
            _logger.exception("Metronome: archiving the blocks that are over failed")

    @api.model
    def _bf_archive_over(self, now):
        """Archive the blocks that are over.

        A protected morning has nothing left to protect once the morning is
        over: it leaves the calendar, the phones and the booking pages. It is
        archived, not deleted, and marked ``bf_metronome_done``: the weekly
        reading still counts the hours it protected. Only blocks still active:
        a block the person archived was given up and stays as they left it.
        A whole-day block is over at the end of its last day, in the time zone
        of its routine.
        """
        Event = self.env["calendar.event"].sudo()
        base = [("bf_metronome_routine_id", "!=", False)]
        over = Event.search(base + [("allday", "=", False), ("stop", "<=", now)])
        whole_days = Event.search(base + [("allday", "=", True), ("stop_date", "<=", now.date())])
        utc_now = now.replace(tzinfo=timezone.utc)
        over |= whole_days.filtered(
            lambda e: (e.stop_date or e.start_date)
            < utc_now.astimezone(e.bf_metronome_routine_id._bf_zone()).date())
        if over:
            over.with_context(mail_notrack=True, tracking_disable=True, no_mail_to_attendees=True,
                              mail_create_nolog=True).write({"active": False, "bf_metronome_done": True})
        return over

    # ------------------------------------------------------------------ actions

    def action_view_events(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Blocks posted"),
            "res_model": "calendar.event",
            "view_mode": "list,form,calendar",
            "domain": [("bf_metronome_routine_id", "=", self.id)],
            "context": {"active_test": False},
        }
