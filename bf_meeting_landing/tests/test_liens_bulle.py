"""The meeting's pages on the popover and on the form."""

import datetime

import pytz

from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_acces import _Fixture


@tagged("post_install", "-at_install")
class TestPopoverLinks(_Fixture, TransactionCase):

    def setUp(self):
        super().setUp()
        self._base()
        self.event.bf_sensitive = False
        self.employee = new_test_user(self.env, login="employe-essai", groups="base.group_user")
        self.booker_staff = new_test_user(
            self.env, login="rdv-essai", groups="base.group_user,bf_booking.group_manager")
        # A user of the appointments reads only the appointments they take part in.
        self.booking_user = new_test_user(
            self.env, login="rdv-simple-essai", groups="base.group_user,bf_booking.group_user")
        att = [Command.create({"name": f"j{d}", "dayofweek": str(d), "hour_from": 0.0,
                               "hour_to": 24.0, "day_period": "morning"}) for d in range(7)]
        calendar = self.env["resource.calendar"].create(
            {"name": "24/7 essai", "attendance_ids": att, "tz": "UTC"})
        res = self.env["resource.resource"].create({
            "name": "salle essai", "calendar_id": calendar.id, "resource_type": "material", "tz": "UTC"})
        combo = self.env["resource.booking.combination"].create({"resource_ids": [Command.set([res.id])]})
        self.booking_type = self.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0, "modifications_deadline": 0.0,
            "combination_assignment": "sorted", "resource_calendar_id": calendar.id, "is_public": True,
            "combination_rel_ids": [Command.create({"sequence": 0, "combination_id": combo.id})]})

    def _booking(self):
        start = fields.Datetime.context_timestamp(
            self.booking_type, fields.Datetime.now()) + datetime.timedelta(hours=1)
        when = self.booking_type._bf_candidate_slots(start, start + datetime.timedelta(days=10), limit=1)[0]
        booking = self.booking_type.with_context(tracking_disable=True)._bf_create_booking(
            when.astimezone(pytz.utc).replace(tzinfo=None), partners=self.guest)
        self.assertTrue(booking.meeting_id)
        return booking

    def kinds(self, event, user):
        return [link["kind"] for link in event.with_user(user).bf_popover_links()]

    def test_meeting_page_first_for_a_reader(self):
        self._agenda()
        links = self.event.bf_popover_links()
        self.assertEqual([link["kind"] for link in links], ["landing"])
        self.assertTrue(links[0]["url"].endswith(self.event.sudo().bf_landing_token))

    def test_nothing_for_an_employee_who_cannot_read_it(self):
        self.assertEqual(self.kinds(self.event, self.employee), [])

    def test_appointment_page_for_a_user_of_the_appointments(self):
        booking = self._booking()
        event = booking.meeting_id
        self.assertEqual(self.kinds(event, self.booker_staff)[-1:], ["booking"])
        url = event.with_user(self.booker_staff).bf_popover_links()[-1]["url"]
        self.assertTrue(url.endswith(f"/appointment/b/{booking.id}/{booking.sudo().access_token}"))
        self.assertTrue(event.with_user(self.booker_staff).bf_booking_page_available)
        action = event.with_user(self.booker_staff).action_bf_open_booking_page()
        self.assertEqual((action["type"], action["url"]), ("ir.actions.act_url", url))

    def test_the_popover_never_writes_on_the_appointment(self):
        """Drawing a token is a write, and bf_booking's write rewrites the meeting."""
        booking = self._booking()
        event = booking.meeting_id
        self.env.flush_all()
        self.env.cr.execute("UPDATE resource_booking SET access_token = NULL WHERE id = %s", [booking.id])
        self.env.cr.execute("UPDATE calendar_event SET write_date = '2020-01-01 00:00:00' WHERE id = %s",
                            [event.id])
        self.env.invalidate_all()
        self.assertNotIn("booking", self.kinds(event, self.booker_staff), "no token, no link")
        self.env.flush_all()
        self.env.cr.execute("SELECT access_token FROM resource_booking WHERE id = %s", [booking.id])
        self.assertIsNone(self.env.cr.fetchone()[0])
        self.env.cr.execute("SELECT write_date FROM calendar_event WHERE id = %s", [event.id])
        self.assertEqual(str(self.env.cr.fetchone()[0]), "2020-01-01 00:00:00")

    def test_no_appointment_page_without_the_right(self):
        event = self._booking().meeting_id
        self.assertNotIn("booking", self.kinds(event, self.employee))
        self.assertNotIn("booking", self.kinds(event, self.booking_user),
                         "an appointment they cannot read: its token is not theirs to have")
        self.assertFalse(event.with_user(self.booking_user).bf_booking_page_available)
        self.assertFalse(event.with_user(self.employee).bf_booking_page_available)
        self.assertFalse(event.with_user(self.employee).action_bf_open_booking_page())

    def test_no_appointment_page_once_cancelled(self):
        booking = self._booking()
        event = booking.meeting_id
        booking.sudo().action_cancel()
        self.assertNotIn("booking", self.kinds(event, self.booker_staff))
        self.assertFalse(event.with_user(self.booker_staff).bf_booking_page_available)

    def test_meeting_page_action(self):
        self._agenda()
        action = self.event.action_bf_open_landing_page()
        self.assertEqual(action["url"], self.event.bf_landing_page_url)
        self.assertFalse(self.event.with_user(self.employee).action_bf_open_landing_page())
