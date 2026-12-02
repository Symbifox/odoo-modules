# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Pomodoro timer.

The sessions live on the server: the countdown survives a reload and is the
same in every tab and on every device. A session past its planned end is
closed as done at its planned end, whether a tab was open or not.
"""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PHASES = [
    ("focus", "Focus"),
    ("short_break", "Short break"),
    ("long_break", "Long break"),
]


class MetronomePomodoro(models.Model):
    _name = "bf.metronome.pomodoro"
    _description = "Metronome: Pomodoro session"
    _order = "date_start desc, id desc"
    _rec_name = "phase"

    user_id = fields.Many2one("res.users", string="Person", required=True, readonly=True, index=True,
                              default=lambda self: self.env.user, ondelete="cascade")
    phase = fields.Selection(PHASES, required=True, readonly=True)
    date_start = fields.Datetime(string="Started", required=True, readonly=True, default=fields.Datetime.now)
    date_planned_stop = fields.Datetime(string="Planned end", required=True, readonly=True)
    date_stop = fields.Datetime(string="Ended", readonly=True)
    state = fields.Selection([
        ("running", "Running"),
        ("done", "Completed"),
        ("interrupted", "Interrupted"),
    ], required=True, readonly=True, default="running", index=True)
    minutes = fields.Float(string="Minutes", compute="_compute_minutes")
    # An implementation intention (Gollwitzer): what, precisely, this session is for.
    # Seen by the person alone (global rule), purged with the sessions.
    intention = fields.Char(string="Intention", readonly=True)
    intention_done = fields.Selection([
        ("yes", "Done"),
        ("no", "Not yet"),
    ], string="Intention met", readonly=True)

    @api.depends("date_start", "date_stop", "date_planned_stop")
    def _compute_minutes(self):
        for session in self:
            stop = session.date_stop or session.date_planned_stop
            session.minutes = max(0.0, (stop - session.date_start).total_seconds() / 60.0) \
                if stop and session.date_start else 0.0

    # ------------------------------------------------------------------ helpers

    @api.model
    def _bf_settings(self, user=None):
        user = (user or self.env.user).sudo()
        return {
            "focus": max(1, user.bf_pomodoro_focus_minutes or 25),
            "short_break": max(1, user.bf_pomodoro_short_minutes or 5),
            "long_break": max(1, user.bf_pomodoro_long_minutes or 15),
            "long_every": max(1, user.bf_pomodoro_long_every or 4),
        }

    @api.model
    def _bf_mine(self):
        return self.sudo().search([("user_id", "=", self.env.uid)])

    @api.model
    def _bf_close_overdue(self, now=None):
        """Sessions past their planned end are done at their planned end."""
        now = now or fields.Datetime.now()
        overdue = self.sudo().search([
            ("user_id", "=", self.env.uid), ("state", "=", "running"), ("date_planned_stop", "<=", now)])
        for session in overdue:
            session.write({"state": "done", "date_stop": session.date_planned_stop})
        return overdue

    @api.model
    def _bf_local_midnight(self, now):
        try:
            tz = ZoneInfo(self.env.user.tz or "UTC")
        except (KeyError, ValueError):
            tz = ZoneInfo("UTC")
        local = now.replace(tzinfo=timezone.utc).astimezone(tz)
        midnight = datetime.combine(local.date(), time.min).replace(tzinfo=tz)
        return midnight.astimezone(timezone.utc).replace(tzinfo=None)

    @api.model
    def _bf_focus_in_cycle(self, now):
        """Focus sessions done today since the last long break."""
        since = self._bf_local_midnight(now)
        last_long = self.sudo().search([
            ("user_id", "=", self.env.uid), ("phase", "=", "long_break"),
            ("date_start", ">=", since)], limit=1)
        if last_long:
            since = last_long.date_start
        return self.sudo().search_count([
            ("user_id", "=", self.env.uid), ("phase", "=", "focus"), ("state", "=", "done"),
            ("date_start", ">=", since)])

    @api.model
    def _bf_next_phase(self, now):
        last = self.sudo().search([("user_id", "=", self.env.uid), ("state", "!=", "running")], limit=1)
        if not last or last.phase != "focus" or last.state != "done":
            return "focus"
        # A new day starts with focus: the cycle is counted from local midnight, so
        # yesterday's last focus would otherwise count as a full cycle (0 % 4) and
        # offer a long break first thing in the morning.
        if last.date_start < self._bf_local_midnight(now):
            return "focus"
        every = self._bf_settings()["long_every"]
        return "long_break" if self._bf_focus_in_cycle(now) % every == 0 else "short_break"

    # ------------------------------------------------------------------ API of the systray

    @api.model
    def bf_pomodoro_state(self):
        """What the systray shows: the running session, the next phase, today's count."""
        now = fields.Datetime.now()
        just_done = self._bf_close_overdue(now)
        running = self.sudo().search([("user_id", "=", self.env.uid), ("state", "=", "running")], limit=1)
        since = self._bf_local_midnight(now)
        settings = self._bf_settings()
        return {
            "server_now": fields.Datetime.to_string(now),
            "running": running and {
                "id": running.id,
                "phase": running.phase,
                "intention": running.intention or False,
                "date_start": fields.Datetime.to_string(running.date_start),
                "date_planned_stop": fields.Datetime.to_string(running.date_planned_stop),
            } or False,
            "just_done": [{"id": s.id, "phase": s.phase, "intention": s.intention or False}
                          for s in just_done],
            "next_phase": self._bf_next_phase(now),
            "focus_today": self.sudo().search_count([
                ("user_id", "=", self.env.uid), ("phase", "=", "focus"), ("state", "=", "done"),
                ("date_start", ">=", since)]),
            "focus_in_cycle": self._bf_focus_in_cycle(now),
            "settings": settings,
        }

    @api.model
    def bf_pomodoro_week(self):
        """This week's protected and kept hours: read when the menu opens, not at every poll."""
        return self.env["bf.metronome.week"]._bf_current_week_protected(self.env.user)

    @api.model
    def bf_pomodoro_start(self, phase=None, intention=None):
        now = fields.Datetime.now()
        self._bf_close_overdue(now)
        phase = phase or self._bf_next_phase(now)
        if phase not in dict(PHASES):
            raise UserError(_("Unknown Pomodoro phase."))
        self._bf_stop_running(now)
        minutes = self._bf_settings()[phase]
        self.sudo().create({
            "user_id": self.env.uid,
            "phase": phase,
            "date_start": now,
            "date_planned_stop": now + timedelta(minutes=minutes),
            "intention": (str(intention or "").strip()[:200] or False) if phase == "focus" else False,
        })
        return self.bf_pomodoro_state()

    @api.model
    def bf_pomodoro_stop(self):
        now = fields.Datetime.now()
        self._bf_close_overdue(now)
        self._bf_stop_running(now)
        return self.bf_pomodoro_state()

    @api.model
    def bf_pomodoro_answer(self, session_id, done):
        """"Done?" at the end of a focus session: only on one's own session."""
        session = self.sudo().search([("id", "=", int(session_id)), ("user_id", "=", self.env.uid)])
        if session and session.intention:
            session.write({"intention_done": "yes" if done else "no"})
        return True

    @api.model
    def _bf_stop_running(self, now):
        running = self.sudo().search([("user_id", "=", self.env.uid), ("state", "=", "running")])
        running.write({"state": "interrupted", "date_stop": now})
