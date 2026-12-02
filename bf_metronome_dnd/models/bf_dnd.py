# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A fourth way into "do not disturb": focus.

Computed like the three others, never written in the person's manual switch:
a running focus Pomodoro, or a Focus block of the person's (if they chose it).
It ranks after the manual switch, the meetings and the quiet hours, and the
"disturb me anyway" of the person still wins over it.

A Focus block silences until 15 minutes before its end: the reminder of the
meeting that often follows it comes through. A reminder set earlier than that
is held and named in the summary at the end, like any held reminder.
"""

from datetime import timedelta

from odoo import api, fields, models

BLOCK_MARGIN = timedelta(minutes=15)


class BfDnd(models.AbstractModel):
    _inherit = "bf.dnd"

    @api.model
    def _bf_metronome_focus_until(self, user, now):
        """End of the person's current focus, or False."""
        user = user.sudo()
        ends = []
        if user.bf_metronome_dnd_pomodoro:
            session = self.env["bf.metronome.pomodoro"].sudo().search([
                ("user_id", "=", user.id), ("state", "=", "running"), ("phase", "=", "focus"),
                ("date_start", "<=", now), ("date_planned_stop", ">", now)], limit=1)
            if session:
                ends.append(session.date_planned_stop)
        if user.bf_metronome_dnd_blocks:
            focus = self.env.ref("bf_calendar_block.block_focus", raise_if_not_found=False)
            if focus:
                blocks = self.env["calendar.event"].sudo().search([
                    ("user_id", "=", user.id), ("bf_block_type_id", "=", focus.id),
                    ("active", "=", True), ("allday", "=", False),
                    ("start", "<=", now), ("stop", ">", now + BLOCK_MARGIN)])
                ends += [block.stop - BLOCK_MARGIN for block in blocks]
        return max(ends) if ends else False

    @api.model
    def _state_for(self, user, now=None):
        state = super()._state_for(user, now=now)
        if state["active"] or not user or not self._instance_enabled():
            return state
        now = now or fields.Datetime.now()
        sudo_user = user.sudo()
        # "Disturb me anyway" wins over everything, focus included.
        if sudo_user.bf_dnd_manual_off_until and sudo_user.bf_dnd_manual_off_until > now:
            return state
        until = self._bf_metronome_focus_until(sudo_user, now)
        if until:
            return {"active": True, "reason": "focus", "until": until,
                    "event": self.env["calendar.event"].browse()}
        return state

    @api.model
    def _bf_metronome_sync(self, user, now=None):
        """Announce a change of state right away (a Pomodoro started or stopped)."""
        if not self._instance_enabled():
            return
        user = user.sudo()
        state = self._state_for(user, now=now)
        if bool(state["active"]) == bool(user.bf_dnd_last_state):
            return
        user.write({"bf_dnd_last_state": state["active"]})
        self._push_state(user, state)
        if not state["active"]:
            self._release(user)

    @api.model
    def _cron_bf_dnd_tick(self):
        """The base tick sees everyone whose last state is on: the ends of focus.
        The starts of focus (a block that begins) are seen here, for the people
        concerned only: a running focus Pomodoro or a Focus block under way."""
        super()._cron_bf_dnd_tick()
        if not self._instance_enabled():
            return
        now = fields.Datetime.now()
        candidates = set(self.env["bf.metronome.pomodoro"].sudo().search([
            ("state", "=", "running"), ("phase", "=", "focus"),
            ("date_planned_stop", ">", now)]).user_id.ids)
        focus = self.env.ref("bf_calendar_block.block_focus", raise_if_not_found=False)
        if focus:
            candidates |= set(self.env["calendar.event"].sudo().search([
                ("bf_block_type_id", "=", focus.id), ("active", "=", True), ("allday", "=", False),
                ("start", "<=", now), ("stop", ">", now + BLOCK_MARGIN)]).user_id.ids)
        users = self.env["res.users"].sudo().search([
            ("id", "in", list(candidates)), ("active", "=", True), ("bf_dnd_last_state", "=", False)])
        for user in users:
            self._bf_metronome_sync(user, now=now)
