from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import MetronomeCase


@tagged("post_install", "-at_install")
class TestPomodoro(MetronomeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Pomodoro = cls.env["bf.metronome.pomodoro"]

    def as_alice(self):
        return self.Pomodoro.with_user(self.alice)

    def past(self, user, phase, minutes_ago, minutes=25, state="done"):
        start = fields.Datetime.now() - timedelta(minutes=minutes_ago)
        return self.Pomodoro.sudo().create({
            "user_id": user.id, "phase": phase, "date_start": start,
            "date_planned_stop": start + timedelta(minutes=minutes), "state": state,
            "date_stop": start + timedelta(minutes=minutes) if state != "running" else False,
        })

    def test_start_focus_with_intention(self):
        state = self.as_alice().bf_pomodoro_start("focus", "  Write the README  ")
        running = state["running"]
        self.assertEqual(running["phase"], "focus")
        self.assertEqual(running["intention"], "Write the README")
        session = self.Pomodoro.sudo().browse(running["id"])
        self.assertAlmostEqual(session.minutes, 25, delta=0.1)

    def test_break_keeps_no_intention(self):
        state = self.as_alice().bf_pomodoro_start("short_break", "Ignored")
        self.assertFalse(state["running"]["intention"])

    def test_durations_follow_the_person(self):
        self.alice.with_user(self.alice).write({"bf_pomodoro_focus_minutes": 50})
        state = self.as_alice().bf_pomodoro_start("focus")
        self.assertAlmostEqual(self.Pomodoro.sudo().browse(state["running"]["id"]).minutes, 50, delta=0.1)

    def test_start_interrupts_the_running_one(self):
        first = self.as_alice().bf_pomodoro_start("focus")["running"]["id"]
        self.as_alice().bf_pomodoro_start("short_break")
        self.assertEqual(self.Pomodoro.sudo().browse(first).state, "interrupted")

    def test_stop(self):
        first = self.as_alice().bf_pomodoro_start("focus")["running"]["id"]
        state = self.as_alice().bf_pomodoro_stop()
        self.assertFalse(state["running"])
        self.assertEqual(self.Pomodoro.sudo().browse(first).state, "interrupted")

    def test_overdue_is_done_at_its_planned_end(self):
        session = self.past(self.alice, "focus", 30, state="running")
        state = self.as_alice().bf_pomodoro_state()
        self.assertEqual(session.state, "done")
        self.assertEqual(session.date_stop, session.date_planned_stop)
        self.assertEqual(state["just_done"][0]["id"], session.id)
        self.assertFalse(self.as_alice().bf_pomodoro_state()["just_done"], "said once")

    def test_next_phase(self):
        self.assertEqual(self.as_alice().bf_pomodoro_state()["next_phase"], "focus")
        self.past(self.alice, "focus", 90)
        self.assertEqual(self.as_alice().bf_pomodoro_state()["next_phase"], "short_break")
        for minutes_ago in (60, 45, 30):
            self.past(self.alice, "focus", minutes_ago)
        self.assertEqual(self.as_alice().bf_pomodoro_state()["next_phase"], "long_break")

    def test_a_new_day_starts_with_focus(self):
        """Yesterday's last focus does not make this morning a long break."""
        self.past(self.alice, "focus", 60 * 30)
        self.assertEqual(self.as_alice().bf_pomodoro_state()["next_phase"], "focus")

    def test_answer_only_ones_own(self):
        mine = self.as_alice().bf_pomodoro_start("focus", "Plan")["running"]["id"]
        self.Pomodoro.with_user(self.bob).bf_pomodoro_answer(mine, True)
        self.assertFalse(self.Pomodoro.sudo().browse(mine).intention_done)
        self.as_alice().bf_pomodoro_answer(mine, False)
        self.assertEqual(self.Pomodoro.sudo().browse(mine).intention_done, "no")

    def test_sessions_are_private(self):
        mine = self.as_alice().bf_pomodoro_start("focus", "Secret plan")["running"]["id"]
        self.assertFalse(self.Pomodoro.with_user(self.bob).search([("id", "=", mine)]))
        self.assertFalse(self.Pomodoro.with_user(self.admin).search([("id", "=", mine)]))
        with self.assertRaises(AccessError):
            self.Pomodoro.with_user(self.bob).browse(mine).read(["intention"])
        self.assertFalse(self.Pomodoro.with_user(self.bob).bf_pomodoro_state()["running"])
        with self.assertRaises(AccessError):
            self.Pomodoro.with_user(self.alice).create({
                "phase": "focus", "date_planned_stop": fields.Datetime.now()})

    def test_one_deletes_ones_own_sessions_only(self):
        mine = self.as_alice().bf_pomodoro_start("focus", "Plan")["running"]["id"]
        with self.assertRaises(AccessError):
            self.Pomodoro.with_user(self.bob).browse(mine).unlink()
        self.Pomodoro.with_user(self.alice).browse(mine).unlink()
        self.assertFalse(self.Pomodoro.sudo().browse(mine).exists())

    def test_week_figure_on_demand(self):
        self.assertNotIn("week", self.as_alice().bf_pomodoro_state())
        self.assertEqual(set(self.as_alice().bf_pomodoro_week()), {"protected", "kept"})
