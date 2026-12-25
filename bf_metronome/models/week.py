# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Weekly reading: how the week really went, for the person alone.

Made of the days bf_work_hours reconstructed WITH their indicators, of the
person's own calendar and of their Pomodoro sessions. Computed only for people
who turned on "My indicators" in Working Time: the same consent, the same
notice. Withdrawing it destroys the weeks (res_users._bf_work_forget).

Only the days that carry indicators are read, calendar included: the reading
never reaches a day the consent does not cover.
"""

from datetime import datetime, time, timedelta, timezone

import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

FOCUS_WINDOW = timedelta(hours=2)
RECOMPUTED_WEEKS = 2


def _subtract(spans, holes):
    """Parts of (start, stop) ``spans`` not covered by ``holes``."""
    out = []
    for start, stop in spans:
        cursor = start
        for h_start, h_stop in sorted(holes):
            if h_stop <= cursor or h_start >= stop:
                continue
            if h_start > cursor:
                out.append((cursor, h_start))
            cursor = max(cursor, h_stop)
            if cursor >= stop:
                break
        if cursor < stop:
            out.append((cursor, stop))
    return out


def _merge(spans):
    out = []
    for start, stop in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], stop))
        else:
            out.append((start, stop))
    return out


def _hours(spans):
    return sum((b - a).total_seconds() for a, b in spans) / 3600.0


class MetronomeWeek(models.Model):
    _name = "bf.metronome.week"
    _description = "Metronome: weekly reading"
    _order = "week_start desc, user_id"
    _rec_name = "week_start"
    # Gen's lock: the same scope as the days these figures are made of.
    _gen_scope = "bf_work_hours"
    _gen_owner_field = "user_id"

    user_id = fields.Many2one("res.users", string="Person", required=True, readonly=True, index=True,
                              ondelete="cascade")
    week_start = fields.Date(string="Week of", required=True, readonly=True, index=True)
    days_read = fields.Integer(string="Days read", readonly=True)
    hours = fields.Float(string="Reconstructed hours", readonly=True, digits=(16, 2))
    meeting_hours = fields.Float(string="In meetings", readonly=True, digits=(16, 2))
    meeting_share = fields.Float(string="Share in meetings (%)", readonly=True, digits=(16, 0))
    outside_hours = fields.Float(string="Outside working hours", readonly=True, digits=(16, 2))
    back_to_back_meetings = fields.Integer(string="Meetings without a 10-minute break", readonly=True)
    longest_session_hours = fields.Float(string="Longest stretch", readonly=True, digits=(16, 2))
    schedule_known = fields.Boolean(readonly=True)
    focus_windows = fields.Integer(
        string="Windows of 2 hours or more", readonly=True,
        help="Stretches of the working schedule of 2 hours or more without any meeting.")
    focus_window_hours = fields.Float(string="Hours in those windows", readonly=True, digits=(16, 2))
    protected_hours = fields.Float(string="Hours protected by routines", readonly=True, digits=(16, 2))
    protected_kept_hours = fields.Float(
        string="Of which kept free of meetings", readonly=True, digits=(16, 2),
        help="A block is posted over what is already there: a meeting can still land in it.")
    emails_sent = fields.Integer(string="Emails sent", readonly=True)
    emails_sent_outside = fields.Integer(string="Of which outside working hours", readonly=True)
    pomodoros_done = fields.Integer(string="Pomodoros completed", readonly=True)
    pomodoros_interrupted = fields.Integer(string="Pomodoros interrupted", readonly=True)
    intentions_set = fields.Integer(string="Pomodoros with an intention", readonly=True)
    intentions_done = fields.Integer(string="Of which done", readonly=True)
    hours_delta = fields.Float(string="Hours vs. the week before", readonly=True, digits=(16, 2))
    meeting_hours_delta = fields.Float(string="Meetings vs. the week before", readonly=True, digits=(16, 2))
    focus_windows_delta = fields.Integer(string="Windows vs. the week before", readonly=True)

    _sql_constraints = [
        ("user_week_unique", "UNIQUE(user_id, week_start)", "One reading per person and week."),
    ]

    @api.depends("week_start")
    def _compute_display_name(self):
        for week in self:
            week.display_name = _("Week of %s", fields.Date.to_string(week.week_start)) \
                if week.week_start else ""

    # ------------------------------------------------------------------ computing

    @api.model
    def _bf_monday(self, day):
        return day - timedelta(days=day.weekday())

    @api.model
    def _bf_meetings(self, user, start, stop):
        """The person's meetings overlapping [start, stop), as naive UTC spans."""
        attendees = self.env["calendar.attendee"].sudo().search([
            ("partner_id", "=", user.partner_id.id),
            ("state", "!=", "declined"),
            ("event_id.active", "=", True),
            ("event_id.allday", "=", False),
            ("event_id.show_as", "=", "busy"),
            ("event_id.start", "<", stop),
            ("event_id.stop", ">", start),
            ("event_id.bf_metronome_routine_id", "=", False),
        ])
        events = attendees.event_id.filtered(lambda e: len(e.partner_ids) >= 2)
        return [(e.start, e.stop) for e in events]

    @api.model
    def _bf_day_bounds(self, dates, tz):
        """(local midnight, next local midnight) of each day, as naive UTC."""
        bounds = []
        for day in dates:
            a = datetime.combine(day, time.min).replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
            b = datetime.combine(day + timedelta(days=1), time.min).replace(
                tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
            bounds.append((a, b))
        return bounds

    @api.model
    def _bf_protected(self, user, bounds, dates, schedules, meetings, routines=None):
        """(hours protected by routine blocks, of which free of meetings) within ``bounds``.

        An all-day block protects the working schedule of its day, nothing outside it.
        """
        start, stop = bounds[0][0], bounds[-1][1]
        # A block the routine archived once over still protected its hours.
        domain = [("bf_metronome_routine_id.user_id", "=", user.id),
                  "|", ("active", "=", True), ("bf_metronome_done", "=", True),
                  ("start", "<", stop), ("stop", ">", start)]
        if routines is not None:
            domain.append(("bf_metronome_routine_id", "in", routines.ids))
        protected = []
        for block in self.env["calendar.event"].sudo().with_context(active_test=False).search(domain):
            if block.allday:
                day = block.start_date
                while day and day <= (block.stop_date or block.start_date):
                    if day in dates:
                        protected += schedules.get(day, [])
                    day += timedelta(days=1)
            else:
                protected += [(max(block.start, a), min(block.stop, b)) for a, b in bounds
                              if block.start < b and block.stop > a]
        protected = _merge(protected)
        return _hours(protected), _hours(_subtract(protected, meetings))

    @api.model
    def _bf_current_week_protected(self, user, routines=None):
        """This week's protected and kept hours, live. Only the person's own calendar
        is read (no reconstructed hours): no consent of Working Time is involved."""
        WorkDay = self.env["bf.work.day"].sudo()
        tz = WorkDay._bf_tz(user)
        today = datetime.now(timezone.utc).astimezone(tz).date()
        monday = self._bf_monday(today)
        dates = [monday + timedelta(days=i) for i in range(7)]
        bounds = self._bf_day_bounds(dates, tz)
        schedules = WorkDay._bf_schedules(user, dates, tz)
        meetings = self._bf_meetings(user, bounds[0][0], bounds[-1][1])
        protected, kept = self._bf_protected(user, bounds, dates, schedules, meetings, routines=routines)
        return {"protected": round(protected, 2), "kept": round(kept, 2)}

    def _bf_compute(self, user, monday):
        """(Re)compute one person's week. Nothing without "My indicators"."""
        Consent = self.env["bf.work.consent"].sudo()
        existing = self.sudo().search([("user_id", "=", user.id), ("week_start", "=", monday)])
        if user.id not in Consent._bf_active_user_ids("insights"):
            existing.unlink()
            return self.browse()
        WorkDay = self.env["bf.work.day"].sudo()
        days = WorkDay.search([
            ("user_id", "=", user.id), ("insights_included", "=", True),
            ("date", ">=", monday), ("date", "<=", monday + timedelta(days=6)),
        ])
        if not days:
            existing.unlink()
            return self.browse()
        tz = WorkDay._bf_tz(user)
        dates = sorted(days.mapped("date"))
        hours = sum(days.mapped("hours"))
        meeting_hours = sum(days.mapped("meeting_hours"))
        vals = {
            "days_read": len(days),
            "hours": hours,
            "meeting_hours": meeting_hours,
            "meeting_share": 100.0 * meeting_hours / hours if hours else 0.0,
            "outside_hours": sum(days.mapped("outside_hours")),
            "back_to_back_meetings": sum(days.mapped("back_to_back_meetings")),
            "longest_session_hours": max(days.mapped("longest_session_hours") or [0.0]),
        }
        # Calendar, Pomodoro and emails: only over the days read (the consent's days).
        bounds = self._bf_day_bounds(dates, tz)
        start, stop = bounds[0][0], bounds[-1][1]
        meetings = self._bf_meetings(user, start, stop)
        schedules = WorkDay._bf_schedules(user, dates, tz)
        schedule = [span for day in dates for span in schedules.get(day, [])]
        vals["schedule_known"] = bool(schedule)
        free = _subtract(_merge(schedule), meetings) if schedule else []
        windows = [(a, b) for a, b in free if b - a >= FOCUS_WINDOW]
        vals["focus_windows"] = len(windows)
        vals["focus_window_hours"] = _hours(windows)

        vals["protected_hours"], vals["protected_kept_hours"] = self._bf_protected(
            user, bounds, dates, schedules, meetings)

        def in_days(moment):
            return any(a <= moment < b for a, b in bounds)

        sessions = self.env["bf.metronome.pomodoro"].sudo().search([
            ("user_id", "=", user.id), ("phase", "=", "focus"),
            ("date_start", ">=", start), ("date_start", "<", stop)])
        sessions = sessions.filtered(lambda s: in_days(s.date_start))
        vals["pomodoros_done"] = len(sessions.filtered(lambda s: s.state == "done"))
        vals["pomodoros_interrupted"] = len(sessions.filtered(lambda s: s.state == "interrupted"))
        with_intention = sessions.filtered("intention")
        vals["intentions_set"] = len(with_intention)
        vals["intentions_done"] = len(with_intention.filtered(lambda s: s.intention_done == "yes"))

        items = self.env["bf.work.collector"].sudo()._bf_collect(user, start, stop)
        emails = [i.stop or i.start for i in items if i.source == "email" and in_days(i.stop or i.start)]
        vals["emails_sent"] = len(emails)
        vals["emails_sent_outside"] = len([m for m in emails if not any(a <= m < b for a, b in schedule)]) \
            if schedule else 0

        previous = self.sudo().search([("user_id", "=", user.id),
                                       ("week_start", "=", monday - timedelta(days=7))])
        vals["hours_delta"] = hours - previous.hours if previous else 0.0
        vals["meeting_hours_delta"] = meeting_hours - previous.meeting_hours if previous else 0.0
        vals["focus_windows_delta"] = vals["focus_windows"] - previous.focus_windows if previous else 0
        if existing:
            existing.write(vals)
            return existing
        return self.sudo().create(dict(vals, user_id=user.id, week_start=monday))

    @api.model
    def _cron_bf_metronome_weeks(self):
        """Daily: the purge first (retention holds even if a computation fails), then the
        last weeks of everyone who turned on the indicators, one person at a time."""
        self._bf_purge()
        Consent = self.env["bf.work.consent"].sudo()
        users = self.env["res.users"].sudo().browse(Consent._bf_active_user_ids("insights")).exists()
        today = fields.Date.context_today(self)
        for user in users:
            monday = self._bf_monday(today)
            mondays = [monday - timedelta(days=7 * i) for i in reversed(range(RECOMPUTED_WEEKS))]
            try:
                with self.env.cr.savepoint():
                    for week in mondays:
                        self._bf_compute(user, week)
            except Exception:  # one person must not stop the others
                _logger.exception("Metronome: weekly reading of user %s failed", user.id)

    @api.model
    def _bf_purge(self):
        days = int(self.env["ir.config_parameter"].sudo().get_param("bf_work_hours.day_retention_days", 400))
        limit = fields.Date.today() - timedelta(days=max(days, 1))
        self.sudo().search([("week_start", "<", limit)]).unlink()
        # Nobody keeps a reading without the consent it is made of: withdrawn, or an
        # account archived (bf_work_hours purges its days the same way).
        consenting = self.env["bf.work.consent"].sudo()._bf_active_user_ids("insights")
        self.sudo().search([("user_id", "not in", list(consenting))]).unlink()
        moment = fields.Datetime.now() - timedelta(days=max(days, 1))
        self.env["bf.metronome.pomodoro"].sudo().search([("date_start", "<", moment)]).unlink()

    @api.model
    def action_bf_refresh_mine(self):
        """Recompute the person's last weeks now (button of the list)."""
        today = fields.Date.context_today(self)
        monday = self._bf_monday(today)
        for i in reversed(range(RECOMPUTED_WEEKS)):
            self._bf_compute(self.env.user, monday - timedelta(days=7 * i))
        return {"type": "ir.actions.client", "tag": "reload"}
