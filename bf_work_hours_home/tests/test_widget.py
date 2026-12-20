from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from odoo.addons.bf_work_hours.tests.common import WorkHoursCase, acting_as

MTL = ZoneInfo("America/Montreal")
KEY = "widget_work_hours"


@tagged("post_install", "-at_install")
class TestHomeWidget(WorkHoursCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls.alice | cls.bob).write({"lang": "en_US"})
        cls.today = datetime.now(MTL).date()

    def widgets(self, user, **session):
        with acting_as(user.id, **session):
            return [w for w in self.env["bf.home"].with_user(user)._home_widgets({KEY}) if w["key"] == KEY]

    def test_offered_hidden_first(self):
        with acting_as(self.alice.id):
            cat = self.env["bf.home"].with_user(self.alice)._home_catalogue()
        [entry] = [c for c in cat if c["key"] == KEY]
        self.assertTrue(entry["hidden"])

    def test_nothing_while_the_hours_are_off(self):
        self.assertEqual(self.widgets(self.alice), [])

    def test_the_persons_own_week(self):
        self.activate(self.alice, granted_at=datetime.now() - timedelta(days=30))
        self.activate(self.bob, granted_at=datetime.now() - timedelta(days=30))
        start = datetime.combine(self.today, time(9)).replace(tzinfo=MTL).astimezone(timezone.utc).replace(tzinfo=None)
        self.signal(self.alice, start, 90)
        self.signal(self.bob, start, 300)
        self.Day._bf_compute(self.alice, [self.today])
        self.Day._bf_compute(self.bob, [self.today])
        [w] = self.widgets(self.alice)
        self.assertEqual(w["total"], "1:30")
        self.assertEqual(len(w["days"]), self.today.weekday() + 1)
        self.assertTrue(w["days"][-1]["today"])
        self.assertEqual(w["domain"], [("user_id", "=", self.alice.id)])

    def test_never_to_someone_impersonating_or_an_api_key(self):
        self.activate(self.alice)
        self.assertEqual(self.widgets(self.alice, bf_impersonate=99), [])
        self.assertEqual(self.widgets(self.alice, path="/xmlrpc/2/object"), [])

    def test_a_default_layout_never_shows_it(self):
        """Only the person puts their hours on their screen, never the administrator's default layout."""
        Home = self.env["bf.home"]
        with acting_as(self.admin.id):
            Home.with_user(self.admin).save_default_home_layout([{"key": KEY, "hidden": False}])

        def shown(user):
            with acting_as(user.id):
                blocks = Home.with_user(user).get_home_layout()["blocks"]
            return [b for b in blocks if b["key"] == KEY and not b["hidden"]]

        self.assertFalse(shown(self.alice), "The default layout does not show it.")
        # Nor a row an administrator writes in her name.
        self.env["bf.home.layout"].with_user(self.admin).create(
            {"user_id": self.alice.id, "blocks": [{"key": KEY, "hidden": False}]})
        self.assertFalse(shown(self.alice), "A layout she did not write does not show it.")
        with acting_as(self.alice.id):
            Home.with_user(self.alice).save_home_layout([{"key": KEY, "hidden": False}])
        self.assertTrue(shown(self.alice), "Her own layout does.")
