"""The weekly reading on the overview of Working Time."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from odoo.addons.bf_work_hours.tests.common import WorkHoursCase, acting_as


@tagged("post_install", "-at_install")
class TestOverviewBlock(WorkHoursCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        (cls.alice | cls.bob).write({"lang": "en_US"})
        today = datetime.now(ZoneInfo("America/Montreal")).date()
        cls.monday = today - timedelta(days=today.weekday())
        cls.Week = cls.env["bf.metronome.week"].sudo()

    def data(self, user):
        with acting_as(user.id):
            # The labels are read in English: the tenant may default to another language.
            return self.env["bf.work.dashboard"].with_user(user).with_context(lang="en_US").bf_dashboard_data()

    def block(self, user):
        return [b for b in self.data(user)["blocks"] if b["key"] == "bf_metronome_week"]

    def week(self, user, start, **vals):
        return self.Week.create(dict({"user_id": user.id, "week_start": start, "days_read": 5, "hours": 30.0,
                                      "meeting_hours": 6.0, "meeting_share": 20.0, "focus_windows": 3,
                                      "hours_delta": 1.5, "focus_windows_delta": -1}, **vals))

    def test_only_with_my_indicators(self):
        self.activate(self.alice)
        self.week(self.alice, self.monday - timedelta(weeks=1))
        self.assertFalse(self.block(self.alice), "The reading is an indicator.")
        self.activate(self.alice, "insights")
        [block] = self.block(self.alice)
        labels = [line["label"] for line in block["lines"]]
        self.assertIn("Reconstructed hours", labels)
        self.assertEqual(block["lines"][0]["hours"], 30.0)
        self.assertEqual(block["lines"][0]["note"], "+1 h 30")
        self.assertEqual(block["lines"][2]["note"], "\N{MINUS SIGN}1")
        self.assertEqual(block["action"], "bf_metronome.action_bf_metronome_week")

    def test_the_last_complete_week_and_only_mine(self):
        self.activate(self.alice)
        self.activate(self.alice, "insights")
        self.week(self.alice, self.monday, hours=2.0)                        # the week under way: not yet
        self.week(self.alice, self.monday - timedelta(weeks=2), hours=11.0)
        self.week(self.bob, self.monday - timedelta(weeks=1), hours=44.0)    # someone else's
        [block] = self.block(self.alice)
        self.assertEqual(block["lines"][0]["hours"], 11.0)

    def test_nothing_read_yet(self):
        self.activate(self.alice)
        self.activate(self.alice, "insights")
        [block] = self.block(self.alice)
        self.assertEqual(block["lines"], [])
        self.assertTrue(block["note"])

    def test_the_menu_under_working_time(self):
        menu = self.env.ref("bf_metronome.menu_bf_work_metronome_weeks")
        self.assertEqual(menu.parent_id, self.env.ref("bf_work_hours.menu_bf_work_root"))
