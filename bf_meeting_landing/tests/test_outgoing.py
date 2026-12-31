"""The page's address leaves in emails, and stays out of what Odoo keeps.

18.0.1.1.0, and the fix of a 1.0.0 leak: the invitation body put
the page into the chatter copy, which any internal user who reads the event
reads, while the page shows the agenda, the report and the booking actions.
"""

from unittest.mock import patch

from markupsafe import Markup

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.bf_appointment.tests.test_ics_reservation import _Montage

from ..models.calendar_event import PARAM_ENABLED, ROUTE
from ..models.mail_mail import swap_rooms
from .test_landing import ROOM, _event

SHORT = "https://s.example.com/rdv-abc"
LANDING = "https://odoo.example.com/rencontre/TOKEN"


class _Outbox:
    """What reaches the mail server, read at `build_email`."""

    def _spy(self):
        self.sent = []
        Server = type(self.env["ir.mail_server"])
        original = Server.build_email

        def build_email(server, *args, **kwargs):
            message = original(server, *args, **kwargs)
            to = kwargs.get("email_to") or []
            self.sent.append({
                "to": to if isinstance(to, str) else " ".join(to),
                "body": str(kwargs.get("body") or ""),
                "plain": str(kwargs.get("body_alternative") or ""),
                "ics": [
                    (raw.decode() if isinstance(raw, bytes) else raw)
                    .replace("\r\n ", "").replace("\n ", "")
                    for name, raw, _mime in kwargs.get("attachments") or []
                    if name.lower().endswith(".ics")
                ],
            })
            return message

        return patch.object(Server, "build_email", build_email)

    def _marks(self):
        # `or 0`: on a database with no queued email the mark would be False,
        # and `id > False` matches nothing.
        return (
            self.env["mail.message"].sudo().search([], order="id desc", limit=1).id or 0,
            self.env["mail.mail"].sudo().search([], order="id desc", limit=1).id or 0,
        )

    def _flush(self, marks):
        """Send what was queued since `marks` (deferred notifications included)."""
        msg_mark, mail_mark = marks
        if "mail.message.schedule" in self.env:
            # mail_post_defer would defer them again without this context.
            self.env["mail.message.schedule"].sudo().with_context(
                mail_defer_seconds=0).search(
                [("mail_message_id", ">", msg_mark)])._send_notifications()
        self.env["mail.mail"].sudo().search(
            [("id", ">", mail_mark), ("state", "=", "outgoing")]).send()

    def _kept(self, marks, model, res_id):
        """Bodies and .ics Odoo keeps for this record since `marks`."""
        messages = self.env["mail.message"].sudo().search([
            ("id", ">", marks[0]), ("model", "=", model), ("res_id", "=", res_id)])
        attachments = messages.attachment_ids.filtered(
            lambda a: (a.name or "").lower().endswith(".ics"))
        return (
            " ".join(str(m.body or "") for m in messages),
            " ".join((a.raw or b"").decode() for a in attachments),
            messages,
        )


@tagged("post_install", "-at_install")
class TestSwapRooms(TransactionCase):

    def test_markup_and_escaped_form(self):
        room = ROOM + "-x?a=1&b=2"
        body = Markup('<a href="%s">%s</a>') % (room, room)
        out = swap_rooms(body, {room}, LANDING)
        self.assertIsInstance(out, Markup)
        self.assertNotIn("abcd1234-x", out)
        self.assertEqual(out.count(LANDING), 2)

    def test_only_the_whole_address(self):
        cases = {
            f"{ROOM}5": f"{ROOM}5",
            f"{ROOM}/x": f"{ROOM}/x",
            f"{ROOM}?pwd=x": f"{ROOM}?pwd=x",
            f"{ROOM}#x": f"{ROOM}#x",
            f"https://proxy/?u={ROOM}": f"https://proxy/?u={ROOM}",
            f"x{ROOM}": f"x{ROOM}",
            f"Salle : {ROOM}.": f"Salle : {LANDING}.",
            f'"{ROOM}"': f'"{LANDING}"',
        }
        for given, expected in cases.items():
            self.assertEqual(swap_rooms(given, {ROOM}, LANDING), expected, given)

    def test_non_web_rooms_are_ignored(self):
        self.assertEqual(swap_rooms("Salle 204", {"Salle 204", False}, LANDING),
                         "Salle 204")


@tagged("post_install", "-at_install")
class TestOutgoingEmails(_Outbox, TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        self.guest = self.env["res.partner"].create(
            {"name": "Invité envoi", "email": "invite-envoi@essai.test"})

    def _to_guest(self):
        sent = [s for s in self.sent if "invite-envoi@essai.test" in s["to"]]
        self.assertTrue(sent, "nothing left for the guest")
        return sent

    def test_core_invitation(self):
        marks = self._marks()
        with self._spy():
            event = _event(self.env).with_context(no_mail_to_attendees=False)
            event.partner_ids = [Command.link(self.guest.id)]
            event.attendee_ids._send_invitation_emails()
            self._flush(marks)
        landing = event._bf_landing_url()
        for email in self._to_guest():
            self.assertIn(landing, email["body"])
            self.assertNotIn(ROOM, email["body"])
            self.assertNotIn(ROOM, email["plain"])
            self.assertTrue(email["ics"], "the invitation left without its .ics")
            for ics in email["ics"]:
                self.assertIn(landing, ics)
                self.assertNotIn(ROOM, ics)
        body, ics, _messages = self._kept(marks, "calendar.event", event.id)
        self.assertNotIn(ROUTE, body)
        self.assertNotIn(ROUTE, ics)

    def test_composer_post_keeps_the_room_in_the_chatter(self):
        """The leak: an email sent from the event's form stayed in its chatter."""
        event = _event(self.env)
        template = self.env.ref("calendar.calendar_template_meeting_update")
        marks = self._marks()
        with self._spy():
            composer = self.env["mail.compose.message"].with_context(
                default_model="calendar.event", default_res_ids=event.ids,
                default_template_id=template.id, default_composition_mode="comment",
            ).create({"partner_ids": [Command.set([self.guest.id])]})
            self.assertIn(ROOM, str(composer.body))
            self.assertNotIn(ROUTE, str(composer.body))
            composer._action_send_mail()
            self._flush(marks)
        body, _ics, messages = self._kept(marks, "calendar.event", event.id)
        self.assertTrue(messages)
        self.assertIn(ROOM, body)
        self.assertNotIn(ROUTE, body)
        for email in self._to_guest():
            self.assertIn(event._bf_landing_url(), email["body"])
            self.assertNotIn(ROOM, email["body"])

    def test_internal_user_without_meetings_sees_only_the_room(self):
        user = new_test_user(self.env, login="interne-essai", groups="base.group_user")
        event = _event(self.env)
        event.message_post(body=Markup("<p>%s</p>") % ROOM,
                           partner_ids=[self.guest.id], message_type="comment",
                           subtype_xmlid="mail.mt_comment")
        bodies = " ".join(str(m.body) for m in self.env["mail.message"].with_user(
            user).search([("model", "=", "calendar.event"), ("res_id", "=", event.id)]))
        self.assertIn(ROOM, bodies)
        self.assertNotIn(ROUTE, bodies)

    def test_switched_off_leaves_the_room(self):
        event = _event(self.env)
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        marks = self._marks()
        with self._spy():
            event.message_post(body=Markup("<p>%s</p>") % ROOM,
                               partner_ids=[self.guest.id], message_type="comment",
                               subtype_xmlid="mail.mt_comment")
            self._flush(marks)
        for email in self._to_guest():
            self.assertIn(ROOM, email["body"])

    def test_agenda_sent_directly(self):
        event = _event(self.env)
        project = self.env["project.project"].create({"name": "Projet envoi"})
        agenda = self.env["meeting.agenda"].with_context(
            skip_auto_refine=True).create({
                "name": "OdJ envoi", "project_id": project.id, "date": event.start,
                "calendar_event_id": event.id, "objectives": "OBJ"})
        # Its real body, without its PDF (no attachment storage in tests).
        template = self.env.ref("bf_meeting.meeting_agenda_mail_template")
        body = template._render_field("body_html", agenda.ids)[agenda.id]
        # Since 18.0.1.3.0 the agenda email itself carries the page:
        # whoever reads the agenda is deemed invited (decision of 2026-12-20).
        self.assertIn(event._bf_landing_url(), str(body))
        self.assertNotIn(ROOM, str(body))
        marks = self._marks()
        with self._spy():
            self.env["mail.mail"].sudo().create({
                "model": "meeting.agenda", "res_id": agenda.id,
                "body_html": body, "subject": "OdJ",
                "recipient_ids": [Command.set([self.guest.id])],
            }).send()
        for email in self._to_guest():
            self.assertIn(event._bf_landing_url(), email["body"])
            self.assertNotIn(ROOM, email["body"])
        # The kept copy is no longer checked for the room: the agenda carries the
        # page in Odoo too (test_page_dans_l_odj).
        self.assertTrue(marks)

    def test_failed_sql_does_not_poison_the_queue(self):
        event = _event(self.env)
        mail = self.env["mail.mail"].sudo().create({
            "model": "calendar.event", "res_id": event.id,
            "body_html": f"<p>{ROOM}</p>", "email_to": "x@essai.test"})
        Event = type(self.env["calendar.event"])

        def broken(record):
            record.env.cr.execute("SELECT * FROM table_qui_nexiste_pas")

        with patch.object(Event, "_bf_landing_url", broken), \
                self.assertLogs("odoo.addons.bf_meeting_landing", "ERROR"):
            emails = mail._prepare_outgoing_list()
        self.env.cr.execute("SELECT 1")  # raises InFailedSqlTransaction if poisoned
        self.assertIn(ROOM, emails[0]["body"])


@tagged("post_install", "-at_install")
class TestBookingEmails(_Montage, _Outbox, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_CA")
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls._monter("essai")

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        self.booking = self._reservation()
        if not self.booking.meeting_id:
            self.booking.action_confirm()
        self.assertTrue(self.booking.meeting_id, "no calendar event for the booking")
        # bf_appointment's Shlink fallback: a short link on the booking, which
        # bf_booking copies onto its event.
        self.booking.videocall_location = SHORT
        self.env.flush_all()
        self.booking.invalidate_recordset()
        self.assertEqual(self.booking.meeting_id.videocall_location, SHORT)

    def test_confirmation_email(self):
        template = self.env.ref("bf_appointment.mail_template_appointment_confirmation")
        marks = self._marks()
        with self._spy():
            self.booking._send_appointment_email(template, recipient="booker")
            self._flush(marks)
        landing = self.booking.meeting_id._bf_landing_url()
        sent = [s for s in self.sent if self.cliente.email in s["to"]]
        self.assertTrue(sent, "the confirmation did not leave")
        for email in sent:
            self.assertIn(landing, email["body"])
            self.assertNotIn(SHORT, email["body"])
            # Labelled as the page, never shown as an address.
            self.assertTrue(any(label in email["body"] for label in (
                "Page du rendez-vous", "Meeting page")), "label left as « video »")
            self.assertNotIn(f">{landing}<", email["body"])
            self.assertTrue(email["ics"], "the confirmation left without its .ics")
            for ics in email["ics"]:
                self.assertIn(landing, ics)
                self.assertNotIn(SHORT, ics)
        body, ics, _messages = self._kept(marks, "resource.booking", self.booking.id)
        self.assertNotIn(ROUTE, body)
        self.assertNotIn(ROUTE, ics)

    def test_confirmation_page_keeps_the_room(self):
        """A booking reader can open this page: never the page's token on it.
        The page without token (/rencontre/acces/<id>) is offered
        there, and proves nothing by itself."""
        response = self.url_open(
            f"/appointment/b/{self.booking.id}/{self.booking.access_token}")
        self.assertEqual(response.status_code, 200)
        token = self.booking.meeting_id.sudo().bf_landing_token
        self.assertTrue(token)
        self.assertNotIn(token, response.text)
        self.assertNotIn(ROUTE + token, response.text)
