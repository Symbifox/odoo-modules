# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo import fields, models

POMODORO_FIELDS = [
    "bf_pomodoro_focus_minutes", "bf_pomodoro_short_minutes",
    "bf_pomodoro_long_minutes", "bf_pomodoro_long_every", "bf_metronome_short_meetings",
]


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_pomodoro_focus_minutes = fields.Integer(string="Focus (minutes)", default=25)
    bf_pomodoro_short_minutes = fields.Integer(string="Short break (minutes)", default=5)
    bf_pomodoro_long_minutes = fields.Integer(string="Long break (minutes)", default=15)
    bf_pomodoro_long_every = fields.Integer(string="Long break every", default=4,
                                            help="Number of focus sessions before a long break.")
    bf_metronome_short_meetings = fields.Boolean(
        string="Shorten my meetings",
        help="A meeting you create in the calendar with someone else ends a little early: "
             "25 minutes instead of 30, 40 instead of 45, 50 instead of 60, then 10 minutes "
             "less per half hour. It leaves a break before the next one. Only the meetings you "
             "create from now on, from the calendar's form; never your own work blocks, nor "
             "the events that come from a synchronization.")

    _sql_constraints = [
        ("bf_pomodoro_positive",
         "CHECK(COALESCE(bf_pomodoro_focus_minutes, 1) > 0 AND COALESCE(bf_pomodoro_short_minutes, 1) > 0 "
         "AND COALESCE(bf_pomodoro_long_minutes, 1) > 0 AND COALESCE(bf_pomodoro_long_every, 1) > 0)",
         "Pomodoro durations and the cycle must be at least 1."),
    ]

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + POMODORO_FIELDS

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + POMODORO_FIELDS

    def _bf_work_forget(self, scopes):
        """Withdrawing the hours, the indicators or the history destroys the weekly readings too:
        they are made of the same figures."""
        res = super()._bf_work_forget(scopes)
        # "history" too: the earlier days it brought in are deleted, and weeks made of them
        # must go with them (the cron rebuilds the recent ones from what is left).
        if {"hours", "insights", "history"} & set(scopes):
            self.env["bf.metronome.week"].sudo().search([("user_id", "=", self.id)]).unlink()
        return res
