"""The page without its token, requests to
the organizer, participants added by a guest, « Receive it again », the cycle
of the meeting."""

import datetime
import re
from unittest.mock import patch

import pytz

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from ..controllers.main import MeetingLanding
from ..models.landing_participants import ACCESS_ROUTE
from ..models.landing_request import ADDS_PER_GUEST_DAY, RESENDS_PER_DAY
from .test_acces import CODE, CSRF, RANDBELOW, _Fixture
from .test_landing import ROOM, _event

TOKEN_IN = re.compile(r"/rencontre/([A-Za-z0-9_\-]{20,})")


class _Base(_Fixture):

    def _setup(self):
        self._base()
        self.event.bf_sensitive = False
        # The test environment's user (OdooBot) is archived: a real organizer.
        self.organizer = new_test_user(self.env, login="organisation-essai",
                                       groups="base.group_user,bf_meeting.group_meeting_user",
                                       password="organisation-essai")
        self.event.user_id = self.organizer
        self.employee = new_test_user(self.env, login="employe-essai",
                                      groups="base.group_user", password="employe-essai")

    # -- helpers --------------------------------------------------------

    def _token(self, event=None):
        return (event or self.event).sudo().bf_landing_token

    def _gate(self, event_id=None, **params):
        eid = event_id if event_id is not None else self.event.id
        query = "?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else ""
        return self.url_open(f"{ACCESS_ROUTE}{eid}{query}", allow_redirects=False)

    def _gate_post(self, suffix, data, event_id=None):
        eid = event_id if event_id is not None else self.event.id
        page = self.url_open(f"{ACCESS_ROUTE}{eid}", allow_redirects=False)
        csrf = CSRF.search(page.text).group(1)
        return self.url_open(f"{ACCESS_ROUTE}{eid}{suffix}",
                             data={**data, "csrf_token": csrf}, allow_redirects=False)

    def _page_post(self, suffix, data, event=None):
        token = self._token(event)
        page = self.url_open(f"/rencontre/{token}")
        csrf = CSRF.search(page.text).group(1)
        return self.url_open(f"/rencontre/{token}{suffix}",
                             data={**data, "csrf_token": csrf}, allow_redirects=False)

    def _prove(self, email="invitee-essai@essai.test", event=None):
        with patch(RANDBELOW, return_value=CODE):
            self._page_post("/identifier", {"email": email}, event)
        res = self._page_post("/code", {"email": email, "code": str(CODE)}, event)
        self.assertEqual(res.status_code, 303, res.text[:300])
        return res

    def _kept_with_token(self, event=None):
        """Messages Odoo KEEPS on a record that carry the page's token."""
        token = self._token(event)
        return self.env["mail.message"].sudo().search([
            ("model", "!=", False), ("body", "ilike", token)])

    def _queued(self, email):
        return self.env["mail.mail"].sudo().search(
            [("email_to", "ilike", email)], order="id desc")


@tagged("post_install", "-at_install")
class TestGate(_Base, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup()

    def _norm(self, html, eid):
        html = CSRF.sub('name="csrf_token" value="X"', html)
        return html.replace(f"{ACCESS_ROUTE}{eid}", f"{ACCESS_ROUTE}N")

    def test_gate_shows_nothing_of_the_meeting(self):
        res = self._gate()
        self.assertEqual(res.status_code, 200)
        for secret in ("TITRE-SECRET-essai", ROOM, self._token(),
                       self.organizer.partner_id.name, "OBJECTIF-SENSIBLE-essai"):
            self.assertNotIn(secret, res.text)
        self.assertIn('name="email"', res.text)

    def test_gate_is_the_same_for_any_id(self):
        """Ids are guessed: a real meeting, an id that does not exist, a meeting
        without a page and a page switched off all answer the same."""
        real = self._norm(self._gate().text, self.event.id)
        missing_id = self.env["calendar.event"].sudo().search([], order="id desc", limit=1).id + 999
        missing = self._norm(self._gate(missing_id).text, missing_id)
        office = _event(self.env, videocall_location=False)
        no_room = self._norm(self._gate(office.id).text, office.id)
        self.assertEqual(real, missing)
        self.assertEqual(real, no_room)
        sent_real = self._gate_post("/identifier", {"email": "x-essai@essai.test"})
        sent_missing = self._gate_post("/identifier", {"email": "x-essai@essai.test"},
                                       missing_id)
        self.assertEqual(self._norm(sent_real.text, self.event.id),
                         self._norm(sent_missing.text, missing_id))

    def test_an_unknown_id_draws_no_request(self):
        missing_id = self.env["calendar.event"].sudo().search([], order="id desc", limit=1).id + 999
        before = self.env["bf.meeting.landing.request"].sudo().search_count([])
        self._gate_post("/identifier", {"email": "x-essai@essai.test"}, missing_id)
        self.assertEqual(self.env["bf.meeting.landing.request"].sudo().search_count([]), before)

    def test_code_on_the_gate_opens_the_page(self):
        with patch(RANDBELOW, return_value=CODE):
            self._gate_post("/identifier", {"email": "invitee-essai@essai.test"})
        res = self._gate_post("/code", {"email": "invitee-essai@essai.test",
                                        "code": str(CODE)})
        self.assertEqual(res.status_code, 303)
        self.assertTrue(res.headers["Location"].endswith(f"/rencontre/{self._token()}"))
        # Recognised now: the gate sends straight to the page.
        again = self._gate()
        self.assertEqual(again.status_code, 303)
        self.assertTrue(again.headers["Location"].endswith(f"/rencontre/{self._token()}"))

    def test_a_good_code_for_an_address_not_invited_here_is_wrong(self):
        other = _event(self.env, name="Autre essai", partner_ids=[(4, self.stranger.id)])
        with patch(RANDBELOW, return_value=CODE):
            self._gate_post("/identifier", {"email": "inconnu-essai@essai.test"}, other.id)
        res = self._gate_post("/code", {"email": "inconnu-essai@essai.test",
                                        "code": str(CODE)})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(self._token(), res.text + str(res.headers))

    def test_internal_guest_goes_straight_in_others_do_not(self):
        guest_user = new_test_user(self.env, login="interne-essai", groups="base.group_user",
                                   password="interne-essai")
        self.event.partner_ids = [(4, guest_user.partner_id.id)]
        self.authenticate("interne-essai", "interne-essai")
        res = self._gate()
        self.assertEqual(res.status_code, 303)
        self.authenticate("employe-essai", "employe-essai")
        res = self._gate()
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(self._token(), res.text)

    def test_switched_off_page_has_no_gate_way_in(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_meeting_landing.enabled", "False")
        with patch(RANDBELOW, return_value=CODE):
            self._gate_post("/identifier", {"email": "invitee-essai@essai.test"})
        res = self._gate_post("/code", {"email": "invitee-essai@essai.test",
                                        "code": str(CODE)})
        self.assertEqual(res.status_code, 200)


@tagged("post_install", "-at_install")
class TestRequests(_Base, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup()
        self.Request = self.env["bf.meeting.landing.request"].sudo()

    def test_unknown_address_asks_the_organizer_same_answer(self):
        invited = self._page_post("/identifier", {"email": "invitee-essai@essai.test"})
        unknown = self._page_post("/identifier", {"email": "nouvelle-essai@essai.test",
                                                  "name": "Nouvelle Personne"})
        def strip(text):
            text = CSRF.sub("", text).replace("invitee-essai@essai.test", "@")
            return text.replace("nouvelle-essai@essai.test", "@")

        self.assertEqual(strip(invited.text), strip(unknown.text))
        request = self.Request.search([("email", "=", "nouvelle-essai@essai.test")])
        self.assertEqual(len(request), 1)
        self.assertEqual((request.state, request.origin, request.name),
                         ("pending", "self", "Nouvelle Personne"))
        self.assertEqual(request.activity_ids.user_id, self.organizer)
        self.assertNotIn(self._token(), request.activity_ids.note or "")
        # A second knock: no second request, no second notice.
        self._page_post("/identifier", {"email": "nouvelle-essai@essai.test"})
        self.assertEqual(len(self.Request.search([("email", "=", "nouvelle-essai@essai.test")])), 1)
        self.assertEqual(len(request.activity_ids), 1)
        self.assertFalse(self._kept_with_token())

    def test_requests_per_event_are_bounded(self):
        for i in range(25):
            self.Request._bf_ask(self.event, f"flot-{i}-essai@essai.test")
        self.assertEqual(self.Request.search_count([("event_id", "=", self.event.id)]), 20)

    def test_give_access_lets_a_reader_in_without_inviting(self):
        request = self.Request._bf_ask(self.event, "lecteur-essai@essai.test", name="Lecteur")
        request.with_user(self.organizer).action_bf_give_access()
        self.assertEqual(request.state, "reader")
        self.assertNotIn(request.partner_id, self.event.partner_ids)
        self.assertIn(request.partner_id, self.event.sudo().bf_landing_reader_ids)
        self.assertFalse(request.activity_ids)
        mail = self._queued("lecteur-essai@essai.test")[:1]
        self.assertIn(f"{ACCESS_ROUTE}{self.event.id}", mail.body_html)
        self.assertNotIn(self._token(), mail.body_html)
        self.assertFalse(mail.model)
        self.assertTrue(mail.auto_delete)
        # The reader proves their address and reads the page.
        res = self._prove("lecteur-essai@essai.test")
        self.assertTrue(res.headers["Location"].endswith(self._token()))

    def test_invite_makes_a_participant(self):
        # Not sent yet: the newcomer joins its participants (a sent one keeps
        # what left: TestEdgeCases).
        agenda = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ non envoyé essai", "project_id": self.project.id,
            "date": self.event.start, "calendar_event_id": self.event.id})
        request = self.Request._bf_ask(self.event, "invitee2-essai@essai.test", name="Invitée Deux")
        request.with_user(self.organizer).action_bf_invite()
        self.assertEqual(request.state, "invited")
        self.assertIn(request.partner_id, self.event.partner_ids)
        self.assertIn(request.partner_id, agenda.participant_ids)
        self.assertEqual(request.partner_id.name, "Invitée Deux")

    def test_only_the_organizer_or_a_manager_decides(self):
        request = self.Request._bf_ask(self.event, "x2-essai@essai.test")
        # The check itself, not the record rule that hides the request: a
        # caller under sudo (a later route, a server action) meets it too.
        with self.assertRaises(AccessError):
            request.with_user(self.employee)._bf_check_decider()
        request.with_user(self.organizer)._bf_check_decider()
        with self.assertRaises(AccessError):
            request.with_user(self.employee).action_bf_refuse()
        self.assertFalse(request.with_user(self.employee).search([("id", "=", request.id)]),
                         "an employee does not even read the request")
        request.with_user(self.organizer).action_bf_refuse()
        self.assertEqual(request.state, "refused")
        # Refused: the same address does not knock again today.
        self.assertFalse(self.Request._bf_ask(self.event, "x2-essai@essai.test"))

    def test_guest_invites_directly_on_an_ordinary_meeting(self):
        self._prove()
        res = self._page_post("/participant", {"email": "ajout-essai@essai.test",
                                               "name": "Ajout Direct"})
        self.assertEqual(res.status_code, 303)
        self.assertIn("m=added", res.headers["Location"])
        partner = self.env["res.partner"].search([("email", "=", "ajout-essai@essai.test")])
        self.assertIn(partner, self.event.partner_ids)
        row = self.Request.search([("email", "=", "ajout-essai@essai.test")])
        self.assertEqual((row.state, row.origin, row.proposer_email),
                         ("invited", "guest", "invitee-essai@essai.test"))
        note = self.event.message_ids.filtered(lambda m: "ajout-essai@essai.test" in (m.body or ""))
        self.assertTrue(note)
        self.assertIn(self.organizer.partner_id, note.partner_ids)
        self.assertFalse(self._kept_with_token())

    def test_guest_proposes_on_a_sensitive_meeting(self):
        self.event.bf_sensitive = True
        self._prove()
        res = self._page_post("/participant", {"email": "propose-essai@essai.test",
                                               "name": "Proposée"})
        self.assertIn("m=proposed", res.headers["Location"])
        self.assertFalse(self.env["res.partner"].search(
            [("email", "=", "propose-essai@essai.test")]), "no contact before the decision")
        row = self.Request.search([("email", "=", "propose-essai@essai.test")])
        self.assertEqual((row.state, row.origin), ("pending", "guest"))

    def test_guest_adds_are_bounded(self):
        self._prove()
        for i in range(ADDS_PER_GUEST_DAY + 2):
            res = self._page_post("/participant", {"email": f"lot-{i}-essai@essai.test",
                                                   "name": f"Lot {i}"})
        self.assertIn("m=invite_rate", res.headers["Location"])
        self.assertEqual(self.Request.search_count([("origin", "=", "guest"),
                                                    ("event_id", "=", self.event.id)]),
                         ADDS_PER_GUEST_DAY)

    def test_adding_needs_a_proven_guest_and_an_upcoming_meeting(self):
        res = self._page_post("/participant", {"email": "a-essai@essai.test", "name": "A"})
        self.assertEqual(res.status_code, 404)
        self._prove()
        self.event.write({"start": fields.Datetime.now() - datetime.timedelta(hours=3),
                          "stop": fields.Datetime.now() - datetime.timedelta(hours=2)})
        res = self._page_post("/participant", {"email": "a-essai@essai.test", "name": "A"})
        self.assertIn("m=closed", res.headers["Location"])


@tagged("post_install", "-at_install")
class TestResend(_Base, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup()
        self.agenda = self._agenda()

    def test_resend_agenda_to_self_without_touching_the_agenda(self):
        self._prove()
        before = self.agenda.message_ids
        snapshot = self.agenda.sudo().sent_snapshot_date
        res = self._page_post("/recevoir", {"kind": "agenda"})
        self.assertIn("m=resent", res.headers["Location"])
        mail = self._queued("invitee-essai@essai.test").filtered(
            lambda m: "Ordre du jour" in (m.subject or "") or "Agenda" in (m.subject or ""))[:1]
        self.assertTrue(mail)
        self.assertEqual(mail.email_to, "invitee-essai@essai.test")
        self.assertFalse(mail.model)
        self.assertEqual(self.agenda.message_ids, before, "no message on the agenda")
        self.assertEqual(self.agenda.sudo().sent_snapshot_date, snapshot)
        self.assertFalse(self._kept_with_token())

    def test_resend_report_with_its_pdf(self):
        record = self.env["meeting.record"].create({
            "name": "CR essai", "room_name": "Essai", "date": self.event.start,
            "project_id": self.project.id, "calendar_event_id": self.event.id,
            "summary": "RESUME-essai"})
        record.write({"report_state": "sent", "report_sent_date": fields.Datetime.now(),
                      "report_recipient_ids": [(6, 0, self.guest.ids)]})
        self._prove()
        Report = type(self.env["ir.actions.report"])
        rendered = []

        def fake(report_self, report_ref, res_ids=None, data=None):
            rendered.append(report_ref)
            return b"%PDF-1.4 essai essai", "pdf"

        before = record.message_ids
        with patch.object(Report, "_render_qweb_pdf", fake):
            res = self._page_post("/recevoir", {"kind": "report"})
        self.assertIn("m=resent", res.headers["Location"])
        self.assertEqual(rendered, ["bf_meeting.action_report_meeting_record"])
        mail = self._queued("invitee-essai@essai.test").filtered(
            lambda m: (m.subject or "").startswith("Compte rendu"))[:1]
        self.assertTrue(mail)
        self.assertEqual(mail.attachment_ids.mapped("mimetype"), ["application/pdf"])
        self.assertIn(f"/rencontre/{self._token()}", mail.body_html)
        self.assertEqual(record.message_ids, before, "no message on the report")
        self.assertFalse(self._kept_with_token())

    def test_resend_invitation_leaves_with_the_page(self):
        """With deferred notifications (mail_post_defer, 30 s): the invitation waits
        in mail.message.schedule, then leaves through the queue, never in the
        request."""
        self._prove()
        mark = self.env["mail.message"].sudo().search([], order="id desc", limit=1).id
        self._page_post("/recevoir", {"kind": "invitation"})
        notices = self.env["mail.message"].sudo().search([
            ("id", ">", mark), ("model", "=", "calendar.event"),
            ("res_id", "=", self.event.id), ("message_type", "=", "user_notification")])
        self.assertEqual(notices.partner_ids, self.guest, "one invitation, to the guest only")
        self.assertTrue(notices.attachment_ids.filtered(
            lambda a: a.mimetype == "text/calendar"), "with its .ics")
        Schedule = self.env["mail.message.schedule"].sudo()
        waiting = Schedule.search([("mail_message_id", "in", notices.ids)])
        if waiting:
            waiting._send_notifications()
        mails = notices.mail_ids
        self.assertEqual(mails.recipient_ids, self.guest)
        self.assertEqual(set(mails.mapped("state")), {"outgoing"},
                         "queued, never sent in the request")

    def test_resend_is_bounded(self):
        self._prove()
        for _i in range(RESENDS_PER_DAY + 1):
            res = self._page_post("/recevoir", {"kind": "agenda"})
        self.assertIn("m=resend_rate", res.headers["Location"])

    def test_resend_invitation_only_to_a_participant(self):
        self._prove()
        res = self._page_post("/recevoir", {"kind": "invitation"})
        self.assertIn("m=resent", res.headers["Location"])
        # A reader is not a participant: no invitation to receive again.
        request = self.env["bf.meeting.landing.request"].sudo()._bf_ask(
            self.event, "lecteur2-essai@essai.test")
        request.with_user(self.organizer).action_bf_give_access()
        self.opener.cookies.clear()
        self._prove("lecteur2-essai@essai.test")
        res = self._page_post("/recevoir", {"kind": "invitation"})
        self.assertIn("m=closed", res.headers["Location"])

    def test_resend_needs_a_proven_guest(self):
        res = self._page_post("/recevoir", {"kind": "agenda"})
        self.assertEqual(res.status_code, 404)

    def test_resend_of_a_sensitive_meeting_says_nothing(self):
        self.event.bf_sensitive = True
        self._prove()
        self._page_post("/recevoir", {"kind": "agenda"})
        mail = self._queued("invitee-essai@essai.test").filtered(
            lambda m: (m.subject or "").startswith(("Ordre du jour", "Agenda")))[:1]
        self.assertTrue(mail)
        self.assertNotIn("TITRE-SECRET-essai", (mail.subject or "") + (mail.body_html or ""))
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", mail.body_html or "")
        self.assertFalse(mail.attachment_ids)


@tagged("post_install", "-at_install")
class TestCycleAndFolds(_Base, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup()

    def test_steps_before_the_meeting(self):
        self._agenda()
        text = self.url_open(f"/rencontre/{self._token()}").text
        self.assertIn('class="bf-steps"', text)
        self.assertRegex(text, r'<li class="st-done"[^>]*>\s*<a href="#ordre-du-jour"')
        self.assertRegex(text, r'class="st-current" aria-current="step"')
        self.assertRegex(text, r'<details class="bf-card bf-sec" id="ordre-du-jour" open')

    def test_no_steps_on_a_locked_page(self):
        self.event.bf_sensitive = True
        text = self.url_open(f"/rencontre/{self._token()}").text
        self.assertNotIn('class="bf-steps"', text)


@tagged("post_install", "-at_install")
class TestConfirmationPage(_Base, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup()
        att = [Command.create({"name": f"j{d}", "dayofweek": str(d), "hour_from": 0.0,
                               "hour_to": 24.0, "day_period": "morning"}) for d in range(7)]
        calendar = self.env["resource.calendar"].create(
            {"name": "24/7 essai", "attendance_ids": att, "tz": "UTC"})
        res = self.env["resource.resource"].create({
            "name": "salle essai", "calendar_id": calendar.id,
            "resource_type": "material", "tz": "UTC"})
        combo = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set([res.id])]})
        self.booking_type = self.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendar.id, "is_public": True,
            "combination_rel_ids": [Command.create({"sequence": 0,
                                                    "combination_id": combo.id})]})

    def _booking(self):
        start = fields.Datetime.context_timestamp(
            self.booking_type, fields.Datetime.now()) + datetime.timedelta(hours=26)
        when = self.booking_type._bf_candidate_slots(
            start, start + datetime.timedelta(days=10), limit=1)[0]
        booking = self.booking_type.with_context(tracking_disable=True)._bf_create_booking(
            when.astimezone(pytz.utc).replace(tzinfo=None), partners=self.guest)
        booking.sudo().videocall_location = ROOM
        self.assertEqual(booking.meeting_id.videocall_location, ROOM)
        return booking

    def _confirmation(self, booking):
        return self.url_open(f"/appointment/b/{booking.id}/{booking.sudo().access_token}")

    def test_confirmation_gives_the_gate_never_the_token(self):
        booking = self._booking()
        text = self._confirmation(booking).text
        event = booking.meeting_id
        self.assertIn(f"{ACCESS_ROUTE}{event.id}", text)
        self.assertNotIn(event.sudo().bf_landing_token, text)
        self.assertIn(ROOM, text, "Join stays a direct link to the room")

    def test_cancelled_appointment_offers_nothing_to_join(self):
        booking = self._booking()
        event_id = booking.meeting_id.id
        booking.sudo().action_cancel()
        text = self._confirmation(booking).text
        self.assertNotIn(ROOM, text)
        self.assertNotIn(f"{ACCESS_ROUTE}{event_id}", text)


@tagged("post_install", "-at_install")
class TestEdgeCases(_Base, HttpCase):
    """One test per edge case found before release."""

    def setUp(self):
        super().setUp()
        self._setup()
        self.Request = self.env["bf.meeting.landing.request"].sudo()

    def test_partner_is_found_by_exact_address_only(self):
        other = self.env["res.partner"].create(
            {"name": "John Smith", "email": "john.smith-essai@essai.test"})
        request = self.Request._bf_ask(self.event, "john_smith-essai@essai.test")
        self.assertNotEqual(request._bf_partner(), other)
        wild = self.Request._bf_ask(self.event, "%-essai@essai.test")
        self.assertNotEqual(wild._bf_partner(), other)

    def _reader(self):
        request = self.Request._bf_ask(self.event, "lecteur3-essai@essai.test")
        request.with_user(self.organizer).action_bf_give_access()
        self._prove("lecteur3-essai@essai.test")

    def test_a_reader_reads_but_neither_invites_nor_posts(self):
        self._agenda()
        self._reader()
        text = self.url_open(f"/rencontre/{self._token()}").text
        self.assertNotIn('id="inviter"', text)
        self.assertNotIn("/message\"", text.replace("'", '"'))
        res = self._page_post("/participant", {"email": "moi-essai@essai.test", "name": "M"})
        self.assertEqual(res.status_code, 404)
        self.assertNotIn("moi-essai@essai.test", self.event.partner_ids.mapped("email"))
        res = self._page_post("/message", {"text": "bonjour"})
        self.assertEqual(res.status_code, 404)
        res = self._page_post("/recevoir", {"kind": "agenda"})
        self.assertIn("m=resent", res.headers["Location"], "a reader may receive what it reads")

    def test_inviting_leaves_a_sent_agenda_unchanged(self):
        agenda = self._agenda()
        self.assertFalse(agenda.has_changes_since_sent)
        newcomer = self.env["res.partner"].create(
            {"name": "Nouveau", "email": "nouveau-essai@essai.test"})
        self.event._bf_landing_add_participant(newcomer)
        agenda.invalidate_recordset()
        self.assertIn(newcomer, self.event.partner_ids)
        self.assertNotIn(newcomer, agenda.participant_ids)
        self.assertFalse(agenda.has_changes_since_sent)

    def test_activity_note_escapes_what_the_visitor_typed(self):
        request = self.Request._bf_ask(self.event, "html-essai@essai.test",
                                       name='<a href="https://evil.example">Approuver</a>')
        note = str(request.activity_ids.note)
        self.assertNotIn("<a ", note, "text, never a link")
        self.assertIn("&lt;a href", note)

    def test_activity_in_the_organizers_language(self):
        self.organizer.lang = "fr_CA"
        request = self.Request.with_context(lang="en_US")._bf_ask(
            self.event, "langue-essai@essai.test")
        self.assertIn("Accès demandé", request.activity_ids.summary)

    def test_nothing_left_is_said_and_the_slot_comes_back(self):
        self._prove()
        self.env["ir.config_parameter"].sudo().set_param("calendar.block_mail", "1")
        res = self._page_post("/recevoir", {"kind": "invitation"})
        self.assertIn("m=resend_failed", res.headers["Location"])
        self.assertFalse(self.env["bf.meeting.landing.resend"].sudo().search(
            [("event_id", "=", self.event.id)]))

    def test_internal_guest_receives_their_own_invitation(self):
        guest_user = new_test_user(self.env, login="interne2-essai", groups="base.group_user",
                                   password="interne2-essai")
        self.event.partner_ids = [(4, guest_user.partner_id.id)]
        self.authenticate("interne2-essai", "interne2-essai")
        res = self._page_post("/recevoir", {"kind": "invitation"})
        self.assertIn("m=resent", res.headers["Location"])

    def test_no_request_for_a_meeting_over(self):
        self.event.write({"start": fields.Datetime.now() - datetime.timedelta(hours=3),
                          "stop": fields.Datetime.now() - datetime.timedelta(hours=2)})
        self._page_post("/identifier", {"email": "tard-essai@essai.test"})
        self.assertFalse(self.Request.search([("email", "=", "tard-essai@essai.test")]))

    def test_gate_code_needs_the_address_asked_from_this_browser(self):
        with patch(RANDBELOW, return_value=CODE):
            self._gate_post("/identifier", {"email": "invitee-essai@essai.test"})
        self.opener.cookies.clear()  # another browser: no record of the ask
        res = self._gate_post("/code", {"email": "invitee-essai@essai.test",
                                        "code": str(CODE)})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(self._token(), str(res.headers))

    def test_after_the_meeting_an_unsent_agenda_is_not_current(self):
        result = MeetingLanding._steps(False, False, None, {"x": 1}, "past", False)
        current = [st["key"] for st in result if st["state"] == "current"]
        self.assertNotEqual(current, ["agenda"])
        result = MeetingLanding._steps(False, False, None, None, "past", False)
        self.assertEqual([st["key"] for st in result if st["state"] == "current"], ["report"])
