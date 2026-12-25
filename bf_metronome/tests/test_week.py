from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.addons.bf_work_hours.tests.common import WorkHoursCase
from odoo.tests import tagged
from odoo.tools import mute_logger

MONDAY = date(2026, 11, 30)
TUESDAY = date(2026, 12, 1)


def mtl(h, m=0):
    """Naive UTC for a Montreal time on Tuesday 2026-12-01 (UTC-5)."""
    return datetime(2026, 12, 1, h, m) + timedelta(hours=5)


@tagged("post_install", "-at_install")
class TestWeek(WorkHoursCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Week = cls.env["bf.metronome.week"]
        cls.routine = cls.env["bf.metronome.routine"].with_user(cls.alice).create(
            {"name": "MT week", "preset": "daily_focus"})

    def setUp(self):
        super().setUp()
        self.day = self.Day.sudo().create({
            "user_id": self.alice.id, "date": TUESDAY, "hours": 7.0, "meeting_hours": 0.5,
            "insights_included": True})
        self.env["calendar.event"].sudo().create({
            "name": "MT block", "start": mtl(9), "stop": mtl(11), "user_id": self.alice.id,
            "partner_ids": [(6, 0, [self.alice.partner_id.id])],
            "bf_block_type_id": self.env.ref("bf_calendar_block.block_focus").id,
            "bf_metronome_routine_id": self.routine.id, "bf_metronome_date": TUESDAY})
        self.env["calendar.event"].sudo().create({
            "name": "MT meeting", "start": mtl(10), "stop": mtl(10, 30), "user_id": self.bob.id,
            "partner_ids": [(6, 0, [self.alice.partner_id.id, self.bob.partner_id.id])]})
        Pomodoro = self.env["bf.metronome.pomodoro"].sudo()
        for state, intention, done in (("done", "A", "yes"), ("done", "B", "no"), ("interrupted", False, False)):
            Pomodoro.create({"user_id": self.alice.id, "phase": "focus", "date_start": mtl(13),
                             "date_planned_stop": mtl(13, 25), "state": state,
                             "intention": intention, "intention_done": done})

    def test_nothing_without_indicators(self):
        self.activate(self.alice, "hours")
        self.assertFalse(self.Week._bf_compute(self.alice, MONDAY))

    def test_figures(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        week = self.Week._bf_compute(self.alice, MONDAY)
        self.assertEqual(week.days_read, 1)
        self.assertAlmostEqual(week.hours, 7.0)
        self.assertAlmostEqual(week.protected_hours, 2.0)
        self.assertAlmostEqual(week.protected_kept_hours, 1.5)
        self.assertEqual((week.pomodoros_done, week.pomodoros_interrupted), (2, 1))
        self.assertEqual((week.intentions_set, week.intentions_done), (2, 1))

    def test_days_outside_the_consent_are_not_read(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        self.day.insights_included = False
        self.assertFalse(self.Week._bf_compute(self.alice, MONDAY))

    def test_withdrawal_destroys_the_weeks(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        week = self.Week._bf_compute(self.alice, MONDAY)
        self.withdraw(self.alice, "insights")
        self.assertFalse(week.exists())

    def test_weeks_are_private(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        week = self.Week._bf_compute(self.alice, MONDAY)
        for other in (self.bob, self.admin):
            self.assertFalse(self.Week.with_user(other).search([("id", "=", week.id)]))

    def test_history_withdrawal_destroys_the_weeks(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        self.Consent.sudo().create({"user_id": self.alice.id, "scope": "history"})
        week = self.Week._bf_compute(self.alice, MONDAY)
        self.withdraw(self.alice, "history")
        self.assertFalse(week.exists())

    def test_purge_removes_weeks_without_consent(self):
        week = self.Week.sudo().create({"user_id": self.bob.id, "week_start": MONDAY})
        self.Week._bf_purge()
        self.assertFalse(week.exists())

    @mute_logger("odoo.addons.bf_metronome.models.week")
    def test_cron_purges_first_and_isolates_a_failure(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        self.activate(self.bob, "hours")
        self.activate(self.bob, "insights")
        stale = self.Week.sudo().create({"user_id": self.admin.id, "week_start": MONDAY})
        original = type(self.Week)._bf_compute
        seen = []

        def compute(week_model, user, monday):
            seen.append(user)
            if user == self.alice:
                raise ValueError("boom")
            return original(week_model, user, monday)

        with patch.object(type(self.Week), "_bf_compute", compute):
            self.Week._cron_bf_metronome_weeks()
        self.assertFalse(stale.exists())
        self.assertIn(self.bob, seen, "Bob is computed although Alice failed")

    def test_a_block_archived_once_over_still_counts(self):
        """Archived by the routine, the block keeps its protected hours."""
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        self.env["bf.metronome.routine"]._bf_archive_over(mtl(12))
        block = self.env["calendar.event"].sudo().with_context(active_test=False).search(
            [("bf_metronome_routine_id", "=", self.routine.id)])
        self.assertFalse(block.active)
        week = self.Week._bf_compute(self.alice, MONDAY)
        self.assertAlmostEqual(week.protected_hours, 2.0)
        self.assertAlmostEqual(week.protected_kept_hours, 1.5)

    def test_a_block_archived_by_the_person_no_longer_counts(self):
        self.activate(self.alice, "hours")
        self.activate(self.alice, "insights")
        self.env["calendar.event"].sudo().search(
            [("bf_metronome_routine_id", "=", self.routine.id)]).write({"active": False})
        week = self.Week._bf_compute(self.alice, MONDAY)
        self.assertAlmostEqual(week.protected_hours, 0.0)
