"""The overview: the person's own figures, nothing else, and only in their session."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from ..models import engine
from .common import WorkHoursCase, acting_as

MTL = ZoneInfo("America/Montreal")


def local(day, h, m=0, tz=MTL):
    """Naive UTC for a wall-clock time of ``day`` in ``tz``."""
    return datetime.combine(day, time(h, m)).replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)


@tagged("post_install", "-at_install")
class TestHourMinutes(WorkHoursCase):
    """The hours of the day, by the wall clock."""

    def test_minutes_fall_in_their_local_hour(self):
        day = date(2026, 10, 7)
        minutes = engine.hour_minutes([(local(day, 9, 30), local(day, 11, 15))], MTL)
        self.assertEqual(len(minutes), 24)
        self.assertEqual(minutes[9], 30)
        self.assertEqual(minutes[10], 60)
        self.assertEqual(minutes[11], 15)
        self.assertEqual(sum(minutes), 105)

    def test_the_night_the_clocks_go_back(self):
        """1 h happens twice on 2026-11-01 in Montreal: both count in it."""
        day = date(2026, 11, 1)
        start = datetime(2026, 11, 1, 4, 30)   # 00:30 EDT
        stop = datetime(2026, 11, 1, 7, 30)    # 02:30 EST: three real hours
        minutes = engine.hour_minutes([(start, stop)], MTL)
        self.assertEqual(minutes[0], 30)
        self.assertEqual(minutes[1], 120)
        self.assertEqual(minutes[2], 30)
        self.assertEqual(sum(minutes), 180, "Every real minute is counted once.")
        self.assertTrue(day)

    def test_the_night_the_clocks_go_forward(self):
        start = datetime(2026, 3, 8, 6, 30)    # 01:30 EST
        stop = datetime(2026, 3, 8, 7, 30)     # 03:30 EDT: one real hour
        minutes = engine.hour_minutes([(start, stop)], MTL)
        self.assertEqual(minutes[1], 30)
        self.assertEqual(minutes[2], 0, "The skipped hour stays empty.")
        self.assertEqual(minutes[3], 30)

    def test_a_half_hour_zone(self):
        kolkata = ZoneInfo("Asia/Kolkata")     # UTC+5:30
        day = date(2026, 10, 7)
        minutes = engine.hour_minutes([(local(day, 9, 0, kolkata), local(day, 10, 45, kolkata))], kolkata)
        self.assertEqual(minutes[9], 60)
        self.assertEqual(minutes[10], 45)
        self.assertEqual(sum(minutes), 105)


@tagged("post_install", "-at_install")
class TestOverview(WorkHoursCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("bf_work_hours.gap_minutes", 15)
        cls.today = datetime.now(MTL).date()
        cls.long_ago = datetime.now() - timedelta(days=60)

    def data(self, user, **session):
        with acting_as(user.id, **session):
            return self.env["bf.work.dashboard"].with_user(user).bf_dashboard_data()

    def work(self, user, day, h, minutes):
        self.signal(user, local(day, h), minutes)
        return self.Day._bf_compute(user, [day])

    def test_off_until_the_person_turns_it_on(self):
        data = self.data(self.alice)
        self.assertFalse(data["hidden"])
        self.assertFalse(data["state"]["hours"])
        self.assertEqual(data["weeks"], [])
        self.assertIsNone(data["heat"])

    def test_never_to_someone_impersonating_or_an_api_key(self):
        self.activate(self.alice, granted_at=self.long_ago)
        self.work(self.alice, self.today, 9, 60)
        for session in ({"bf_impersonate": 99}, {"path": "/xmlrpc/2/object"}, {"path": "/json/2/bf.work.dashboard"}):
            data = self.data(self.alice, **session)
            self.assertEqual(data, {"hidden": True}, session)

    def test_not_for_portal_users(self):
        portal = new_test_user(self.env, "wh_portal_overview", groups="base.group_portal")
        with acting_as(portal.id):
            with self.assertRaises(AccessError):
                self.env["bf.work.dashboard"].with_user(portal).bf_dashboard_data()

    def test_the_figures_of_the_person(self):
        self.activate(self.alice, granted_at=self.long_ago)
        self.work(self.alice, self.today, 9, 60)
        data = self.data(self.alice)
        self.assertTrue(data["state"]["hours"])
        self.assertEqual(len(data["weeks"]), 8)
        self.assertTrue(data["weeks"][-1]["current"])
        self.assertAlmostEqual(data["weeks"][-1]["hours"], 1.0, places=2)
        self.assertLessEqual(data["weeks"][-1]["low"], data["weeks"][-1]["hours"])
        self.assertGreaterEqual(data["weeks"][-1]["high"], data["weeks"][-1]["hours"])
        self.assertAlmostEqual(data["week_now"]["hours"], 1.0, places=2)
        self.assertEqual(len(data["days"]), 14)
        self.assertEqual(data["days"][-1]["date"], self.today.isoformat())
        self.assertEqual(data["days"][-1]["sources"], {"presence": 1.0})
        self.assertIsNone(data["average"], "Today is not over: not a working day yet.")
        self.assertIsNone(data["heat"], "The hours of the day are an indicator.")
        self.assertIsNone(data["indicators"])

    def test_this_week_against_the_same_days_of_last_week(self):
        self.activate(self.alice, granted_at=self.long_ago)
        monday = self.today - timedelta(days=self.today.weekday())
        last_monday = monday - timedelta(weeks=1)
        self.work(self.alice, last_monday, 9, 120)                                 # last Monday
        self.work(self.alice, last_monday + timedelta(days=self.today.weekday()), 13, 60)  # today, last week
        self.work(self.alice, self.today, 9, 30)
        data = self.data(self.alice)
        now = data["week_now"]
        self.assertAlmostEqual(now["hours"], 0.5 if self.today.weekday() else 2.5, places=2,
                               msg="Today counts in the week.")
        self.assertEqual(now["days_done"], self.today.weekday())
        self.assertAlmostEqual(now["done"]["hours"], 0.0, places=2, msg="Today is not a complete day.")
        expected = 2.0 if self.today.weekday() else 0.0
        self.assertAlmostEqual(now["before"]["hours"], expected, places=2,
                               msg="Only the complete days, against the same days of last week: never a day "
                                   "under way against a whole one.")
        self.assertAlmostEqual(data["weeks"][-2]["hours"], 3.0, places=2)

    def test_the_average_leaves_today_out(self):
        self.activate(self.alice, granted_at=self.long_ago)
        self.work(self.alice, self.today, 9, 600)
        self.work(self.alice, self.today - timedelta(days=1), 9, 60)
        average = self.data(self.alice)["average"]
        self.assertEqual(average["days"], 1)
        self.assertAlmostEqual(average["hours"], 1.0, places=2)

    def test_only_the_readers_own_days_even_shared(self):
        self.activate(self.alice, granted_at=self.long_ago)
        self.activate(self.bob, granted_at=self.long_ago)
        self.work(self.alice, self.today, 9, 180)
        self.work(self.bob, self.today, 9, 30)
        # A day of Alice's that Bob has nothing on: it would show if her days were read.
        self.work(self.alice, self.today - timedelta(days=1), 9, 240)
        with acting_as(self.alice.id):
            self.Share.with_user(self.alice).create({"viewer_id": self.bob.id})
        self.assertTrue(self.Day.with_user(self.bob).search([("user_id", "=", self.alice.id)]),
                        "Bob reads Alice's days in Shared with me...")
        data = self.data(self.bob)
        self.assertAlmostEqual(data["week_now"]["hours"], 0.5, places=2, msg="...never on his overview.")
        self.assertAlmostEqual(data["days"][-1]["hours"], 0.5, places=2)
        self.assertEqual(data["days"][-2]["hours"], 0.0)
        self.assertIsNone(data["average"])
        self.assertAlmostEqual(sum(w["hours"] for w in data["weeks"]), 0.5, places=2)

    def test_the_hours_of_the_day_with_the_indicators_only(self):
        self.activate(self.alice, granted_at=self.long_ago)
        self.activate(self.alice, "insights", granted_at=self.long_ago)
        yesterday = self.today - timedelta(days=1)
        day = self.work(self.alice, yesterday, 9, 90)
        self.work(self.alice, self.today, 9, 30)
        self.assertEqual(day.hour_minutes[9], 60)
        self.assertEqual(day.hour_minutes[10], 30)
        data = self.data(self.alice)
        self.assertEqual(data["heat"]["days"], 1, "Complete days only: today is not over.")
        self.assertEqual(data["heat"]["grid"][yesterday.weekday()][9], 60)
        self.assertEqual(data["heat"]["max"], 60)
        self.assertEqual(len(data["heat"]["weekdays"]), 7)
        self.assertIsNotNone(data["indicators"])
        # Turning the indicators off forgets the hours of the day with them.
        self.withdraw(self.alice, "insights")
        self.assertFalse(day.hour_minutes)
        self.assertIsNone(self.data(self.alice)["heat"])

    def test_an_older_notice_does_not_cover_the_hours_of_the_day(self):
        """Agreed under notice 3, which does not name them: not computed, and offered."""
        self.activate(self.alice, granted_at=self.long_ago)
        old = self.activate(self.alice, "insights", granted_at=self.long_ago)
        old.sudo().write({"notice_version": "3"})
        day = self.work(self.alice, self.today - timedelta(days=1), 9, 90)
        self.assertTrue(day.insights_included, "The indicators of notice 3 stay.")
        self.assertTrue(day.longest_session_hours)
        self.assertFalse(day.hour_minutes, "Not the hours of the day.")
        data = self.data(self.alice)
        self.assertIsNone(data["heat"])
        self.assertTrue(data["heat_renew"])
        screen = self.wizard_screen(self.alice)
        self.assertTrue(screen["renewal"], "The consent screen offers the new notice.")
        # Renewed by the person, through the notice: nothing destroyed, the start kept.
        with acting_as(self.alice.id):
            wizard = self.env["bf.work.activate.wizard"].with_user(self.alice).create(
                {"scope": "insights", "understood": True})
            wizard.action_confirm()
        live = self.Consent.sudo().search([("user_id", "=", self.alice.id), ("scope", "=", "insights"),
                                           ("withdrawn_at", "=", False)])
        self.assertEqual(len(live), 1)
        self.assertEqual(live.renews_id, old)
        self.assertEqual(live.notice_version, "4")
        self.assertTrue(old.withdrawn_at, "The old activation is kept as evidence, closed.")
        self.assertTrue(day.longest_session_hours, "A renewal destroys nothing.")
        self.assertEqual(self.Consent._bf_since(self.alice, "insights"), old.granted_at,
                         "The indicators keep their start.")
        day = self.Day._bf_compute(self.alice, [day.date])
        self.assertEqual(day.hour_minutes[9], 60)
        self.assertTrue(self.data(self.alice)["heat"]["days"])
        self.assertFalse(self.wizard_screen(self.alice)["renewal"])

    def test_a_renewal_is_the_persons_own(self):
        self.activate(self.alice, granted_at=self.long_ago)
        old = self.activate(self.alice, "insights", granted_at=self.long_ago)
        old.sudo().write({"notice_version": "3"})
        day = self.work(self.alice, self.today - timedelta(days=1), 9, 90)
        for session in ({"bf_impersonate": 99}, {"path": "/xmlrpc/2/object"}):
            with acting_as(self.alice.id, **session):
                with self.assertRaises(AccessError):
                    self.Consent.with_user(self.alice)._bf_renew("insights")
        self.assertFalse(old.withdrawn_at)
        # The flag of a renewal does not spare a withdrawal made by a caller: only server code.
        with acting_as(self.alice.id):
            old.with_user(self.alice).with_context(bf_work_renewal=True).write(
                {"withdrawn_at": datetime.now()})
        self.assertFalse(day.longest_session_hours, "Withdrawn: the indicators are destroyed.")

    def test_a_renewal_link_is_the_servers_only(self):
        """renews_id moves the start back: never from a context default nor an ir.default."""
        self.activate(self.bob, granted_at=self.long_ago)
        bobs = self.Consent.sudo().search([("user_id", "=", self.bob.id), ("scope", "=", "hours")])
        with acting_as(self.alice.id):
            with self.assertRaises(AccessError):
                self.env["bf.work.activate.wizard"].with_user(self.alice).with_context(
                    default_renews_id=bobs.id).create({"scope": "hours", "understood": True}).action_confirm()
        self.env["ir.default"].sudo().set("bf.work.consent", "renews_id", bobs.id)
        with acting_as(self.alice.id):
            with self.assertRaises(AccessError):
                self.env["bf.work.activate.wizard"].with_user(self.alice).create(
                    {"scope": "hours", "understood": True}).action_confirm()
        self.env["ir.default"].sudo().discard_values("bf.work.consent", "renews_id", [bobs.id])
        # Written anyway (server code gone wrong): a link to someone else's activation, or to
        # a live one, or to a later one, never moves the start.
        mine = self.activate(self.alice)
        mine.sudo().write({"renews_id": bobs.id})
        self.assertEqual(self.Consent._bf_since(self.alice, "hours"), mine.granted_at)
        # Her own activation of another scope, live: not a renewal either.
        insights = self.activate(self.alice, "insights")
        insights.sudo().write({"renews_id": mine.id})
        mine.sudo().write({"granted_at": self.long_ago})
        self.assertEqual(self.Consent._bf_since(self.alice, "insights"), insights.granted_at)
        # Same person and scope, closed, but given AFTER the one it would renew.
        later = insights.sudo().copy({"withdrawn_at": datetime.now(), "renews_id": False})
        later.sudo().write({"granted_at": insights.granted_at + timedelta(days=1)})
        insights.sudo().write({"renews_id": later.id})
        self.assertEqual(self.Consent._bf_since(self.alice, "insights"), insights.granted_at)

    def wizard_screen(self, user):
        with acting_as(user.id):
            return self.env["bf.work.activate.wizard"].with_user(user).bf_screen_data("insights")

    def test_a_day_without_indicators_stays_out_of_the_hours_of_the_day(self):
        self.activate(self.alice, granted_at=self.long_ago)
        day = self.work(self.alice, self.today - timedelta(days=1), 9, 60)
        self.assertFalse(day.hour_minutes, "No indicators, no hours of the day.")
        self.activate(self.alice, "insights")
        data = self.data(self.alice)
        self.assertEqual(data["heat"]["days"], 0)


@tagged("post_install", "-at_install")
class TestMenusAndRecompute(WorkHoursCase):

    def menu_ids(self, user):
        menus = self.env["ir.ui.menu"].with_user(user).load_menus(False)
        return set(menus)

    def test_shared_with_me_only_when_someone_shares(self):
        shared = self.env.ref("bf_work_hours.menu_bf_work_shared")
        self.assertNotIn(shared.id, self.menu_ids(self.bob))
        # Someone impersonating Bob is not told whether anyone shares with him, even
        # right after Bob's own load filled the per-user cache; nor is the cache changed.
        with acting_as(self.bob.id, bf_impersonate=99):
            self.assertIn(shared.id, self.menu_ids(self.bob))
        self.assertNotIn(shared.id, self.menu_ids(self.bob))
        self.activate(self.alice)
        with acting_as(self.alice.id):
            share = self.Share.with_user(self.alice).create({"viewer_id": self.bob.id})
        self.assertIn(shared.id, self.menu_ids(self.bob))
        self.assertNotIn(shared.id, self.menu_ids(self.alice), "Alice shares, nobody shares with her.")
        with acting_as(self.alice.id):
            share.with_user(self.alice).action_revoke()
        self.assertNotIn(shared.id, self.menu_ids(self.bob))

    def test_the_overview_and_the_days_are_in_the_menu(self):
        ids = self.menu_ids(self.alice)
        self.assertIn(self.env.ref("bf_work_hours.menu_bf_work_mine").id, ids)
        self.assertIn(self.env.ref("bf_work_hours.menu_bf_work_days").id, ids)

    def test_recompute_from_my_choices(self):
        with acting_as(self.alice.id):
            with self.assertRaises(AccessError):
                self.env["bf.work.choices"].with_user(self.alice).create({}).action_recompute()
        self.activate(self.alice)
        with acting_as(self.alice.id):
            result = self.env["bf.work.choices"].with_user(self.alice).create({}).action_recompute()
        self.assertEqual(result["tag"], "display_notification")
