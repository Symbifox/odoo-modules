from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.bf_work_hours.tests.common import WorkHoursCase, acting_as

MTL = ZoneInfo("America/Montreal")


def local(day, h, m=0):
    return datetime.combine(day, time(h, m)).replace(tzinfo=MTL).astimezone(timezone.utc).replace(tzinfo=None)


@tagged("post_install", "-at_install")
class TestDigestChoice(WorkHoursCase):
    """Only the person turns it on, in their own session; never the template."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Digest = cls.env["bf.work.digest"]
        (cls.alice | cls.bob).write({"lang": "en_US"})

    def choices(self, user, **session):
        with acting_as(user.id, **session):
            return self.env["bf.work.choices"].with_user(user).create({})

    def turn_on(self, user, **session):
        with acting_as(user.id, **session):
            return self.env["bf.work.choices"].with_user(user).create({}).action_digest_on()

    def test_needs_the_hours(self):
        with self.assertRaises(UserError):
            self.turn_on(self.alice)
        self.assertFalse(self.Digest.sudo().search([("user_id", "=", self.alice.id)]))

    def test_turned_on_and_off_by_the_person(self):
        self.activate(self.alice)
        self.turn_on(self.alice)
        self.assertTrue(self.Digest._bf_on(self.alice))
        self.assertTrue(self.choices(self.alice).digest_enabled)
        with acting_as(self.alice.id):
            self.env["bf.work.choices"].with_user(self.alice).create({}).action_digest_off()
        self.assertFalse(self.Digest._bf_on(self.alice))

    def test_never_by_an_api_key_an_impersonation_or_someone_else(self):
        self.activate(self.alice)
        for session in ({"path": "/xmlrpc/2/object"}, {"path": "/json/2/bf.work.digest"}, {"bf_impersonate": 99}):
            with self.assertRaises(AccessError):
                self.turn_on(self.alice, **session)
        with acting_as(self.admin.id), self.assertRaises(AccessError):
            self.Digest.with_user(self.admin).create({"user_id": self.alice.id})
        with acting_as(self.admin.id), self.assertRaises(AccessError):
            self.Digest.with_user(self.admin).with_context(default_user_id=self.alice.id).create({})
        self.assertFalse(self.Digest._bf_on(self.alice))

    def test_no_oracle_on_whether_a_colleague_has_it_on(self):
        """Refused BEFORE the insert: the unique index would otherwise answer, by its own error."""
        self.activate(self.alice)
        self.turn_on(self.alice)
        with acting_as(self.admin.id), self.assertRaises(AccessError):
            self.Digest.with_user(self.admin).create({"user_id": self.alice.id})

    def test_nobody_else_turns_it_off_or_sees_it(self):
        self.activate(self.alice)
        self.turn_on(self.alice)
        self.assertFalse(self.Digest.with_user(self.admin).search([]), "Global rule: administrators included.")
        record = self.Digest.sudo().search([("user_id", "=", self.alice.id)])
        with acting_as(self.admin.id), self.assertRaises(AccessError):
            record.with_user(self.admin).unlink()
        with acting_as(self.alice.id, path="/xmlrpc/2/object"), self.assertRaises(AccessError):
            record.with_user(self.alice).unlink()
        self.assertTrue(self.Digest._bf_on(self.alice))

    def test_turning_the_hours_off_turns_it_off(self):
        self.activate(self.alice)
        self.turn_on(self.alice)
        self.withdraw(self.alice)
        self.assertFalse(self.Digest.sudo().search([("user_id", "=", self.alice.id)]))

    def test_not_without_an_address(self):
        self.activate(self.alice)
        self.alice.sudo().write({"email": False})
        with self.assertRaises(UserError):
            self.turn_on(self.alice)
        self.assertFalse(self.Digest.sudo().search([("user_id", "=", self.alice.id)]))

    def test_only_to_the_address_the_person_had(self):
        """An address changed by someone else (an administrator, in Settings) receives nothing."""
        self.activate(self.alice)
        with acting_as(self.alice.id):
            self.Digest.with_user(self.alice).create({"user_id": self.alice.id, "email": "elsewhere@example.org"})
        choice = self.Digest.sudo().search([("user_id", "=", self.alice.id)])
        self.assertEqual(choice.email, self.alice.email, "The address is the server's, never the client's.")
        self.assertTrue(self.Digest._bf_on(self.alice))
        self.alice.sudo().write({"email": "someone.else@example.org"})
        self.assertFalse(self.Digest._bf_on(self.alice))
        self.assertEqual(self.Digest._bf_render(self.alice), "")
        page = self.choices(self.alice)
        self.assertTrue(page.digest_enabled)
        self.assertTrue(page.digest_moved)
        # The person turns it on again, to the address they have now.
        self.turn_on(self.alice)
        self.assertTrue(self.Digest._bf_on(self.alice))
        self.assertFalse(self.choices(self.alice).digest_moved)

    def test_the_template_cannot_turn_it_on(self):
        """No switch of the template names this section: only the person's choice counts."""
        Config = self.env["daily.digest.config"]
        self.assertFalse([name for name in Config._fields if name.startswith("include_work")])
        config = Config.sudo().create({"name": "WH digest", "user_ids": [(6, 0, [self.alice.id, self.bob.id])]})
        config.write({name: False for name in Config._fields if name.startswith("include_")})
        self.activate(self.alice)
        self.activate(self.bob)
        self.turn_on(self.alice)
        self.assertTrue(config._any_section_on(self.alice), "Her only section is her working time: it still leaves.")
        self.assertFalse(config._any_section_on(self.bob))
        self.assertTrue(self.choices(self.alice).digest_covered)


@tagged("post_install", "-at_install")
class TestDigestSection(WorkHoursCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("bf_work_hours.gap_minutes", 15)
        (cls.alice | cls.bob).write({"lang": "en_US"})
        cls.Digest = cls.env["bf.work.digest"]

    def on(self, user):
        self.activate(user, granted_at=datetime(2026, 9, 1))
        with acting_as(user.id):
            self.env["bf.work.choices"].with_user(user).create({}).action_digest_on()

    def work(self, user, day, h, minutes):
        self.signal(user, local(day, h), minutes)
        self.Day._bf_compute(user, [day])

    def test_a_wednesday(self):
        self.on(self.alice)
        wednesday = date(2026, 12, 16)
        self.work(self.alice, date(2026, 12, 14), 9, 120)   # Monday
        self.work(self.alice, date(2026, 12, 15), 9, 60)    # yesterday
        self.work(self.alice, date(2026, 12, 7), 9, 30)     # Monday of last week
        self.work(self.alice, date(2026, 12, 9), 9, 600)    # last Wednesday: not yet "same days"
        f = self.Digest._bf_figures(self.alice, wednesday)
        self.assertAlmostEqual(f["yesterday"]["hours"], 1.0, places=2)
        self.assertAlmostEqual(f["week"]["hours"], 3.0, places=2, msg="Monday and Tuesday; today is not over.")
        self.assertAlmostEqual(f["before"]["hours"], 0.5, places=2, msg="The same two days of last week only.")
        self.assertNotIn("last_week", f)

    def test_a_monday_tells_the_week_that_ended(self):
        self.on(self.alice)
        self.work(self.alice, date(2026, 12, 7), 9, 60)
        self.work(self.alice, date(2026, 12, 13), 9, 30)   # the Sunday
        f = self.Digest._bf_figures(self.alice, date(2026, 12, 14))
        self.assertAlmostEqual(f["last_week"]["hours"], 1.5, places=2)
        self.assertEqual(f["last_week"]["days"], 2)
        self.assertNotIn("week", f)

    def test_only_the_persons_own_days_and_only_when_on(self):
        self.activate(self.bob, granted_at=datetime(2026, 9, 1))
        self.assertEqual(self.Digest._bf_render(self.bob), "", "Not turned on: no section.")
        self.on(self.alice)
        yesterday = datetime.now(MTL).date() - timedelta(days=1)
        self.work(self.bob, yesterday, 9, 300)
        self.work(self.alice, yesterday, 9, 60)
        html = self.Digest._bf_render(self.alice)
        self.assertIn("My working time", html)
        self.assertIn("1 h 00", html)
        self.assertNotIn("5 h 00", html, "Never a colleague's hours.")

    def test_the_digest_carries_the_section(self):
        self.alice.email = "wh.alice@example.com"
        self.on(self.alice)
        yesterday = datetime.now(MTL).date() - timedelta(days=1)
        self.work(self.alice, yesterday, 9, 60)
        config = self.env["daily.digest.config"].sudo().create({"name": "WH digest", "user_ids": [(6, 0, [self.alice.id])]})
        config.write({name: False for name in config._fields if name.startswith("include_")})
        Mail = type(self.env["mail.mail"])
        with patch.object(Mail, "send", lambda self, *a, **k: True):
            config._send_digest_to(self.alice)
        mail = self.env["mail.mail"].sudo().search([("email_to", "=", "wh.alice@example.com")], order="id desc", limit=1)
        self.assertTrue(mail, "Her only section is her working time: the digest still leaves.")
        self.assertIn("My working time", mail.body_html)
        self.assertTrue(mail.auto_delete)

    def test_a_broken_section_never_takes_the_digest(self):
        self.on(self.alice)
        config = self.env["daily.digest.config"].sudo().create({"name": "WH digest", "user_ids": [(6, 0, [self.alice.id])]})

        def boom(*args, **kwargs):
            self.env.cr.execute("SELECT 1/0")

        with patch.object(type(self.Digest), "_bf_render", boom):
            html = config._splice_work_section("<table><!-- Divider --></table>", "")
            self.assertEqual(html, "<table><!-- Divider --></table>")
            data = config._gather_digest_data(self.alice, tz_name="America/Montreal")
            out = config._generate_html(data, self.alice)
        self.assertNotIn("My working time", out)
        self.env.cr.execute("SELECT 1")  # the transaction is still usable
