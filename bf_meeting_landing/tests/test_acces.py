"""Sensitive meetings, the access code, the recognised
guest, the documents, the topic and the messages."""

import re
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..controllers.main import COOKIE, MeetingLanding
from ..models.calendar_event import PARAM_ENABLED, ROUTE
from .test_landing import ROOM, _event
from .test_outgoing import _Outbox

CODE = 123456
RANDBELOW = "odoo.addons.bf_meeting_landing.models.landing_access.secrets.randbelow"
CSRF = re.compile(r'name="csrf_token" value="([^"]+)"')


class _Fixture:

    def _base(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        # A test copy may have the mail queue switched off: the page then
        # refuses to draw a code, rightly.
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        # French on purpose: the page speaks its organizer's language and an
        # email its recipient's, and a fresh database may know English only.
        self.env["res.lang"]._activate_lang("fr_CA")
        self.project = self.env["project.project"].create({"name": "Projet essai-3"})
        self.guest = self.env["res.partner"].create(
            {"name": "Invitée Sensible", "email": "invitee-essai@essai.test",
             "lang": "fr_CA"})
        self.stranger = self.env["res.partner"].create(
            {"name": "Inconnu", "email": "inconnu-essai@essai.test", "lang": "fr_CA"})
        self.event = _event(self.env, name="TITRE-SECRET-essai",
                            partner_ids=[(4, self.guest.id)], bf_sensitive=True)
        self.event.user_id.lang = "fr_CA"

    def _agenda(self, event=None, **vals):
        event = event or self.event
        agenda = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ essai-3",
            "project_id": self.project.id,
            "date": event.start,
            "calendar_event_id": event.id,
            "objectives": "OBJECTIF-SENSIBLE-essai",
            "recipient_ids": [(6, 0, [self.guest.id])],
            **vals,
        })
        agenda.action_mark_sent_manually()
        return agenda

    def _doc(self, record, name, data=b"contenu", **vals):
        return self.env["ir.attachment"].create({
            "name": name, "raw": data, "res_model": record._name,
            "res_id": record.id, "bf_meeting_document": True,
            "bf_visibility_window": "always", **vals})


@tagged("post_install", "-at_install")
class TestSensitivePage(_Fixture, HttpCase):

    def setUp(self):
        super().setUp()
        self._base()
        self.agenda = self._agenda()

    # -- helpers --------------------------------------------------------

    def _url(self, event=None, suffix=""):
        return ROUTE + (event or self.event).sudo().bf_landing_token + suffix

    def _page(self, event=None, **params):
        return self.url_open(self._url(event), params=params) if params \
            else self.url_open(self._url(event))

    def _post(self, suffix, data, event=None, allow_redirects=True):
        csrf = CSRF.search(self._page(event).text).group(1)
        return self.url_open(self._url(event, suffix), data={**data, "csrf_token": csrf},
                             allow_redirects=allow_redirects)

    def _prove(self, email="invitee-essai@essai.test", event=None):
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": email}, event)
        return self._post("/code", {"email": email, "code": str(CODE)}, event,
                          allow_redirects=False)

    # -- before the code -------------------------------------------------

    def test_locked_page_shows_date_and_organizer_only(self):
        text = self._page().text
        self.assertNotIn("TITRE-SECRET-essai", text)
        self.assertNotIn(ROOM, text)
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", text)
        self.assertIn("Rencontre protégée", text)
        self.assertIn(self.event.user_id.partner_id.name, text)
        self.assertIn('name="email"', text)

    def test_preview_company_then_user(self):
        self.event.user_id.company_id.bf_landing_sensitive_preview = "brand"
        text = self._page().text
        self.assertNotIn(self.event.user_id.partner_id.name, text)
        self.assertNotIn("TITRE-SECRET-essai", text)
        self.event.user_id.sudo().bf_landing_sensitive_preview = "title"
        text = self._page().text
        self.assertIn("TITRE-SECRET-essai", text)
        self.assertNotIn(ROOM, text)

    def test_pdfs_and_documents_are_404_before_the_code(self):
        doc = self._doc(self.agenda, "pre-lecture.pdf")
        # Proven sent: without the sensitive box, both would open.
        self.env["bf.meeting.landing.sent.document"].sudo()._record_from_body(
            self.agenda, f"<a href='/web/content/{doc.id}?access_token=t'>x</a>")
        # The agenda PDF's own rule (snapshot, recipients) is not what is
        # measured here: let it pass, so that only the code can refuse.
        allowed = patch.object(MeetingLanding, "_agenda_pdf_allowed", return_value=True)
        with allowed:
            self.assertEqual(
                self.url_open(self._url(suffix="/ordre-du-jour.pdf")).status_code, 404)
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{doc.id}")).status_code, 404)
        self.event.bf_sensitive = False
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{doc.id}")).status_code, 200)
        with allowed:
            self.assertEqual(
                self.url_open(self._url(suffix="/ordre-du-jour.pdf")).status_code, 200)

    def test_not_sensitive_page_is_open(self):
        self.event.bf_sensitive = False
        text = self._page().text
        self.assertIn("TITRE-SECRET-essai", text)
        self.assertIn(ROOM, text)
        self.assertIn("OBJECTIF-SENSIBLE-essai", text)

    # -- the code ---------------------------------------------------------

    def test_same_answer_invited_or_not_and_no_code_for_a_stranger(self):
        Otp = self.env["bf.meeting.landing.otp"].sudo()
        with patch(RANDBELOW, return_value=CODE):
            out = self._post("/identifier", {"email": "inconnu-essai@essai.test"})
        self.assertFalse(Otp.search([("email", "=", "inconnu-essai@essai.test")]))
        with patch(RANDBELOW, return_value=CODE):
            inside = self._post("/identifier", {"email": "Invitee-essai@essai.test"})
        otp = Otp.search([("email", "=", "invitee-essai@essai.test")])
        self.assertEqual(len(otp), 1)

        def notice(html):
            return re.sub(r'value="[^"]*"', "", html)
        self.assertEqual(notice(out.text), notice(inside.text))
        # The code left by the queue, attached to no record, deleted once sent.
        mail = otp.mail_id
        self.assertTrue(mail.auto_delete)
        self.assertFalse(mail.model)
        self.assertIn("123456", str(mail.body_html))
        self.assertNotEqual(otp.code_hash, "123456")

    def test_queue_off_is_said_to_everyone(self):
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = False
        out = self._post("/identifier", {"email": "inconnu-essai@essai.test"})
        self.assertIn("ne peuvent pas être envoyés", out.text)
        self.assertNotIn('name="code"', out.text)

    def test_a_reload_reuses_the_code_in_flight(self):
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": "invitee-essai@essai.test"})
            self._post("/identifier", {"email": "invitee-essai@essai.test"})
        self.assertEqual(self.env["bf.meeting.landing.otp"].sudo().search_count(
            [("email", "=", "invitee-essai@essai.test")]), 1)

    def test_wrong_code_then_right_code(self):
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": "invitee-essai@essai.test"})
        wrong = self._post("/code", {"email": "invitee-essai@essai.test", "code": "000000"})
        self.assertIn("pas valide", wrong.text)
        self.assertNotIn(COOKIE, wrong.headers.get("Set-Cookie", ""))
        right = self._post("/code", {"email": "invitee-essai@essai.test", "code": str(CODE)},
                           allow_redirects=False)
        self.assertEqual(right.status_code, 303)
        cookie = right.headers.get("Set-Cookie", "")
        self.assertIn(COOKIE, cookie)
        self.assertIn("Path=/rencontre/", cookie)
        self.assertIn("HttpOnly", cookie)
        text = self._page().text
        self.assertIn("TITRE-SECRET-essai", text)
        self.assertIn(ROOM, text)
        self.assertIn("OBJECTIF-SENSIBLE-essai", text)
        # The code served once.
        again = self._post("/code", {"email": "invitee-essai@essai.test", "code": str(CODE)},
                           allow_redirects=False)
        self.assertNotEqual(again.status_code, 303)

    def test_five_wrong_tries_kill_the_code(self):
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": "invitee-essai@essai.test"})
        for _i in range(5):
            self._post("/code", {"email": "invitee-essai@essai.test", "code": "000000"})
        right = self._post("/code", {"email": "invitee-essai@essai.test", "code": str(CODE)},
                           allow_redirects=False)
        self.assertNotEqual(right.status_code, 303)

    def test_a_code_for_one_address_does_not_open_for_another(self):
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": "invitee-essai@essai.test"})
        out = self._post("/code", {"email": "inconnu-essai@essai.test", "code": str(CODE)},
                         allow_redirects=False)
        self.assertNotEqual(out.status_code, 303)

    def test_a_code_drawn_elsewhere_is_not_taken_here(self):
        """The stranger's code, drawn on THEIR meeting, entered on this page:
        no cookie is set here for an address this meeting does not know."""
        theirs = _event(self.env, name="LEUR-RENCONTRE", partner_ids=[(4, self.stranger.id)],
                        bf_sensitive=True)
        with patch(RANDBELOW, return_value=CODE):
            self._post("/identifier", {"email": "inconnu-essai@essai.test"}, theirs)
        out = self._post("/code", {"email": "inconnu-essai@essai.test", "code": str(CODE)},
                         allow_redirects=False)
        self.assertNotEqual(out.status_code, 303)

    def test_the_guest_is_recognised_on_their_other_meetings_only(self):
        self.assertEqual(self._prove().status_code, 303)
        mine = _event(self.env, name="AUTRE-RENCONTRE-essai",
                      partner_ids=[(4, self.guest.id)], bf_sensitive=True)
        theirs = _event(self.env, name="PAS-LA-SIENNE-essai",
                        partner_ids=[(4, self.stranger.id)], bf_sensitive=True)
        self.assertIn("AUTRE-RENCONTRE-essai", self._page(mine).text)
        self.assertNotIn("PAS-LA-SIENNE-essai", self._page(theirs).text)

    def test_a_report_recipient_can_ask_for_a_code(self):
        record = self.env["meeting.record"].create({
            "name": "CR essai-3", "room_name": "Essai", "date": self.event.start,
            "project_id": self.project.id, "calendar_event_id": self.event.id,
            "summary": "RESUME-essai"})
        record.write({"report_state": "sent", "report_sent_date": fields.Datetime.now(),
                      "report_recipient_ids": [(6, 0, [self.guest.id, self.stranger.id])]})
        self.assertEqual(self._prove("inconnu-essai@essai.test").status_code, 303)

    def test_forget_this_browser(self):
        self._prove()
        self._post("/oublier", {})
        self.assertFalse(self.env["bf.meeting.landing.device"].sudo().search(
            [("email", "=", "invitee-essai@essai.test")]))
        self.assertNotIn("TITRE-SECRET-essai", self._page().text)

    def test_an_internal_attendee_logged_in_needs_no_code(self):
        user = new_test_user(self.env, login="interne-essai", groups="base.group_user",
                             email="interne-essai@essai.test")
        self.event.partner_ids = [(4, user.partner_id.id)]
        self.authenticate("interne-essai", "interne-essai")
        self.assertIn("TITRE-SECRET-essai", self._page().text)

    def test_an_internal_user_not_invited_still_needs_the_code(self):
        new_test_user(self.env, login="curieux-essai", groups="base.group_user")
        self.authenticate("curieux-essai", "curieux-essai")
        self.assertNotIn("TITRE-SECRET-essai", self._page().text)

    def test_posting_without_csrf_is_refused(self):
        out = self.url_open(self._url(suffix="/identifier"),
                            data={"email": "invitee-essai@essai.test"})
        self.assertEqual(out.status_code, 400)

    # -- documents (points 7 and 8) ----------------------------------------

    def test_documents_without_code_are_those_that_left_unchanged(self):
        self.event.bf_sensitive = False
        sent = self._doc(self.agenda, "parti.pdf", b"v1")
        later = self._doc(self.agenda, "ajoute-apres.pdf", b"x")
        self.env["bf.meeting.landing.sent.document"].sudo()._record_from_body(
            self.agenda, f"<a href='/web/content/{sent.id}?access_token=t'>x</a>")
        text = self._page().text
        self.assertIn("parti.pdf", text)
        self.assertNotIn("ajoute-apres.pdf", text)
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{sent.id}")).content, b"v1")
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{later.id}")).status_code,
                         404)
        sent.raw = b"v2 remplace"
        self.assertNotIn("parti.pdf", self._page().text)
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{sent.id}")).status_code, 404)
        # With the code: every document of the tab.
        self._prove()
        text = self._page().text
        self.assertIn("parti.pdf", text)
        self.assertIn("ajoute-apres.pdf", text)
        self.assertEqual(self.url_open(self._url(suffix=f"/document/{later.id}")).content, b"x")

    def test_an_unticked_document_never_shows(self):
        self._doc(self.agenda, "interne-seulement.pdf", bf_meeting_document=False)
        self._prove()
        self.assertNotIn("interne-seulement.pdf", self._page().text)

    # -- topic and messages (point 9) ----------------------------------------

    def test_topic_needs_the_proven_guest(self):
        self.agenda.write({"allow_contributions": True, "sent_date": fields.Datetime.now()})
        csrf = CSRF.search(self._page().text).group(1)
        out = self.url_open(self._url(suffix="/sujet"),
                            data={"name": "Sujet anonyme", "csrf_token": csrf})
        self.assertEqual(out.status_code, 404)
        self._prove()
        self._post("/sujet", {"name": "SUJET-INVITEE-essai", "description": "pour voir"})
        topic = self.agenda.topic_ids.filtered(lambda t: t.name == "SUJET-INVITEE-essai")
        self.assertEqual(topic.moderation_state, "pending")
        self.assertEqual(topic.contributor_name, "Invitée Sensible")
        self.assertEqual(topic.contributor_email, "invitee-essai@essai.test")

    def test_no_topic_form_when_contributions_are_closed(self):
        self.agenda.allow_contributions = False
        self._prove()
        self.assertNotIn('id="sujet"', self._page().text)

    def test_no_topic_form_once_a_confirmed_agenda_is_shown(self):
        """A confirmed agenda takes no more topics. An
        older sent draft still open does not bring the form back."""
        self.agenda.write({"allow_contributions": True, "sent_date": fields.Datetime.now()})
        self._prove()
        self.assertIn('id="sujet"', self._page().text)
        # Confirmed without being sent: the page shows it, while the proven
        # agenda (the one the code and the POST read) stays the older draft.
        newer = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ essai-3 bis", "project_id": self.project.id,
            "date": self.agenda.date + timedelta(minutes=5),
            "calendar_event_id": self.event.id, "objectives": "OBJECTIF-CONFIRME-ESSAI",
            "recipient_ids": [(6, 0, [self.guest.id])]})
        self.env.flush_all()
        self.env.cr.precommit.run()
        newer.write({"state": "confirmed"})
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertTrue(self.agenda.contributions_open)
        text = self._page().text
        self.assertIn("OBJECTIF-CONFIRME-ESSAI", text)
        self.assertNotIn('id="sujet"', text)
        out = self._post("/sujet", {"name": "SUJET-TARDIF"}, allow_redirects=False)
        self.assertIn("m=closed", out.headers.get("Location", ""))
        self.assertFalse(self.agenda.topic_ids.filtered(lambda t: t.name == "SUJET-TARDIF"))

    def test_no_topic_form_after_the_meeting(self):
        self.agenda.write({"allow_contributions": True, "sent_date": fields.Datetime.now()})
        self._prove()
        past = fields.Datetime.now() - timedelta(days=1)
        self.event.write({"start": past, "stop": past + timedelta(hours=1)})
        self.assertNotIn('id="sujet"', self._page().text)
        out = self._post("/sujet", {"name": "SUJET-APRES"}, allow_redirects=False)
        self.assertIn("m=closed", out.headers.get("Location", ""))

    def test_old_contribution_page_is_closed_when_sensitive(self):
        self.agenda.write({"allow_contributions": True, "sent_date": fields.Datetime.now()})
        self.agenda._ensure_access_token()
        url = f"/meeting/agenda/{self.agenda.access_token}"
        self.assertEqual(self.url_open(url).status_code, 404)
        self.event.bf_sensitive = False
        self.assertEqual(self.url_open(url).status_code, 200)

    def test_chat_hides_messages_addressed_to_some_and_replies(self):
        self.agenda.message_post(body="A-QUELQUES-UNS-essai", message_type="comment",
                                 subtype_xmlid="mail.mt_comment",
                                 partner_ids=[self.stranger.id])
        self.agenda.message_post(body="REPONSE-COURRIEL-essai", message_type="email",
                                 subtype_xmlid="mail.mt_comment")
        self.agenda.message_post(body="A-TOUS-essai", message_type="comment",
                                 subtype_xmlid="mail.mt_comment")
        self._prove()
        text = self._page().text
        self.assertIn("A-TOUS-essai", text)
        self.assertNotIn("A-QUELQUES-UNS-essai", text)
        self.assertNotIn("REPONSE-COURRIEL-essai", text)

    def test_a_guest_never_signs_as_the_employee_sharing_the_address(self):
        user = new_test_user(self.env, login="boite-partagee-essai",
                             groups="base.group_user", email="invitee-essai@essai.test")
        self.event.partner_ids = [(4, user.partner_id.id)]
        self._prove()
        self._post("/message", {"text": "SIGNE-essai"})
        msg = self.env["mail.message"].search([("body", "ilike", "SIGNE-essai")])
        self.assertEqual(msg.author_id, self.guest)

    def test_messages_public_only_and_signed(self):
        self.agenda.message_post(body="NOTE-INTERNE-essai", message_type="comment",
                                 subtype_xmlid="mail.mt_note")
        self.agenda.message_post(body="MESSAGE-PUBLIC-essai", message_type="comment",
                                 subtype_xmlid="mail.mt_comment")
        csrf = CSRF.search(self._page().text).group(1)
        self.assertEqual(self.url_open(self._url(suffix="/message"),
                                       data={"text": "x", "csrf_token": csrf}).status_code, 404)
        self._prove()
        text = self._page().text
        self.assertIn("MESSAGE-PUBLIC-essai", text)
        self.assertNotIn("NOTE-INTERNE-essai", text)
        self._post("/message", {"text": "<b>BONJOUR-essai</b>"})
        msg = self.env["mail.message"].search([
            ("model", "=", "meeting.agenda"), ("res_id", "=", self.agenda.id),
            ("author_id", "=", self.guest.id)])
        self.assertEqual(len(msg), 1)
        self.assertEqual(msg.subtype_id, self.env.ref("mail.mt_comment"))
        self.assertNotIn("<b>", str(msg.body))
        self.assertIn("BONJOUR-essai", self._page().text)


@tagged("post_install", "-at_install")
class TestLinkOnly(_Fixture, _Outbox, TransactionCase):
    """What a guest receives from a sensitive meeting's agenda or report."""

    def setUp(self):
        super().setUp()
        self._base()
        self.agenda = self._agenda()
        self.colleague = new_test_user(self.env, login="collegue-essai",
                                       groups="base.group_user",
                                       email="collegue-essai@essai.test")

    def _send(self, recipients, attach=True):
        marks = self._marks()
        att = self.env["ir.attachment"].create(
            {"name": "OdJ.pdf", "raw": b"%PDF-1.4", "mimetype": "application/pdf"})
        self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id,
            "subject": "Ordre du jour : TITRE-SECRET-essai",
            "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "recipient_ids": [(6, 0, recipients.ids)],
            "attachment_ids": [(6, 0, [att.id])] if attach else [],
        })
        with self._spy():
            self._flush(marks)
        return self.sent

    def test_guest_gets_the_link_only(self):
        with patch.object(type(self.env["ir.mail_server"]), "send_email",
                          return_value="<id@essai>"):
            sent = self._send(self.guest)
        self.assertEqual(len(sent), 1)
        body = sent[0]["body"]
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", body)
        self.assertNotIn("TITRE-SECRET-essai", body)
        self.assertIn(self.event.sudo().bf_landing_token, body)
        self.assertIn("protégée", body)

    def test_internal_colleague_keeps_the_content(self):
        with patch.object(type(self.env["ir.mail_server"]), "send_email",
                          return_value="<id@essai>"):
            sent = self._send(self.colleague.partner_id)
        self.assertIn("OBJECTIF-SENSIBLE-essai", sent[0]["body"])

    def test_outgoing_values_lose_the_attachments_and_the_subject(self):
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id,
            "subject": "Ordre du jour : TITRE-SECRET-essai",
            "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "recipient_ids": [(6, 0, self.guest.ids)],
            "attachment_ids": [(0, 0, {"name": "OdJ.pdf", "raw": b"%PDF-1.4"})],
        })
        (out,) = mail._prepare_outgoing_list()
        self.assertEqual(out["attachments"], [])
        self.assertNotIn("TITRE-SECRET-essai", out["subject"])
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", out["body_alternative"])

    def test_raw_outside_address_gets_the_link_only(self):
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id,
            "subject": "OdJ", "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "email_to": "quelquun@ailleurs.test",
        })
        (out,) = mail._prepare_outgoing_list()
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", out["body"])

    def test_not_sensitive_leaves_whole(self):
        self.event.bf_sensitive = False
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id,
            "subject": "OdJ", "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "recipient_ids": [(6, 0, self.guest.ids)],
        })
        (out,) = mail._prepare_outgoing_list()
        self.assertIn("OBJECTIF-SENSIBLE-essai", out["body"])

    def test_codes_per_hour_per_address(self):
        Otp = self.env["bf.meeting.landing.otp"].sudo()
        for _i in range(7):
            Otp._send("invitee-essai@essai.test", self.event, "fr_CA")
            Otp._in_flight("invitee-essai@essai.test")._kill()
        self.assertEqual(Otp.search_count([("email", "=", "invitee-essai@essai.test")]), 5)

    def test_no_code_when_the_queue_is_off(self):
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = False
        Otp = self.env["bf.meeting.landing.otp"].sudo()
        self.assertFalse(Otp._send("invitee-essai@essai.test", self.event, "fr_CA"))
        self.assertFalse(Otp.search([("email", "=", "invitee-essai@essai.test")]))

    def test_sensitive_without_a_room_has_a_page(self):
        event = _event(self.env, videocall_location=False, bf_sensitive=True)
        self.assertTrue(event._bf_landing_url())
        event.bf_sensitive = False
        self.assertFalse(event._bf_landing_url())

    def _outgoing(self, **vals):
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id,
            "subject": "Ordre du jour : TITRE-SECRET-essai",
            "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "recipient_ids": [(6, 0, self.guest.ids)],
            "attachment_ids": [(0, 0, {"name": "OdJ.pdf", "raw": b"%PDF-1.4"})],
            **vals})
        (out,) = mail._prepare_outgoing_list()
        return out

    def _assert_stripped(self, out):
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", str(out["body"]))
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", out["body_alternative"])
        self.assertNotIn("TITRE-SECRET-essai", out["subject"])
        self.assertEqual(out["attachments"], [])

    def test_page_switched_off_still_strips(self):
        """Page off: no page to point to, and still no content by email."""
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        self.assertTrue(self.agenda.bf_landing_sensitive)
        out = self._outgoing()
        self._assert_stripped(out)
        self.assertNotIn("/rencontre/", str(out["body"]))
        self.assertIn("Demandez-le", str(out["body"]))

    def test_fails_closed_when_the_link_only_email_cannot_be_built(self):
        MM = type(self.env["mail.mail"])
        with patch.object(MM, "_bf_landing_link_only_values", side_effect=ValueError("x")):
            self._assert_stripped(self._outgoing())

    def test_fails_closed_when_sensitivity_cannot_be_read(self):
        MM = type(self.env["mail.mail"])
        with patch.object(MM, "_bf_landing_sensitive_event", side_effect=ValueError("x")):
            self._assert_stripped(self._outgoing())

    def test_sensitivity_is_read_on_the_current_occurrence(self):
        """A series edit leaves the agenda on the archived occurrence; the box
        is ticked on its successor."""
        successor = _event(self.env, bf_sensitive=True)
        self.event.bf_sensitive = False
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_landing_previous_id = %s WHERE id = %s",
            (self.event.id, successor.id))
        self.env.invalidate_all()
        self.assertTrue(self.agenda.bf_landing_sensitive)
        out = self._outgoing()
        self._assert_stripped(out)
        self.assertIn(successor.sudo().bf_landing_token, str(out["body"]))

    def test_resend_draws_a_new_code_after_two_minutes(self):
        Otp = self.env["bf.meeting.landing.otp"].sudo()
        email = "invitee-essai@essai.test"
        Otp._send(email, self.event, "fr_CA", ip="1.1.1.1")
        first = Otp._in_flight(email)
        Otp._send(email, self.event, "fr_CA", ip="1.1.1.1", resend=True)
        self.assertEqual(Otp._in_flight(email), first, "too early: the same code")
        first.sent_at = fields.Datetime.subtract(fields.Datetime.now(), minutes=3)
        Otp._send(email, self.event, "fr_CA", ip="1.1.1.1", resend=True)
        self.assertNotEqual(Otp._in_flight(email), first)

    def test_tries_burnt_from_one_network_address_do_not_lock_another(self):
        Otp = self.env["bf.meeting.landing.otp"].sudo()
        email = "invitee-essai@essai.test"
        now = fields.Datetime.now()
        Otp.create({"email": email, "event_id": self.event.id, "sent_at": now,
                    "expires_at": now, "attempts": 20, "ip_address": "6.6.6.6"})
        self.assertTrue(Otp._tries_spent(email, "6.6.6.6"))
        self.assertFalse(Otp._tries_spent(email, "1.1.1.1"))
        self.assertTrue(Otp._send(email, self.event, "fr_CA", ip="1.1.1.1"))

    def test_sent_documents_are_noted_on_success_only(self):
        self.event.bf_sensitive = False
        doc = self._doc(self.agenda, "pre-lecture.pdf")
        Proof = self.env["bf.meeting.landing.sent.document"].sudo()

        def mail(kind="email_outgoing"):
            return self.env["mail.mail"].create({
                "model": "meeting.agenda", "res_id": self.agenda.id, "subject": "OdJ",
                "message_type": kind,
                "body_html": f"<a href='/web/content/{doc.id}?access_token=t'>d</a>",
                "recipient_ids": [(6, 0, self.guest.ids)]})
        mail()._postprocess_sent_message(success_pids=[], failure_type="mail_smtp")
        self.assertFalse(Proof.search([("attachment_id", "=", doc.id)]))
        # Reached only a colleague: did not leave the house.
        # Records, as the queue hands them (not ids).
        mail()._postprocess_sent_message(success_pids=list(self.colleague.partner_id))
        self.assertFalse(Proof.search([("attachment_id", "=", doc.id)]))
        # A message of the thread that is not the agenda itself (a guest's
        # chat message carrying the address, its follower notice).
        mail("comment")._postprocess_sent_message(success_pids=list(self.guest))
        self.assertFalse(Proof.search([("attachment_id", "=", doc.id)]))
        mail()._postprocess_sent_message(success_pids=list(self.guest))
        self.assertEqual(Proof.search([("attachment_id", "=", doc.id)]).checksum,
                         doc.checksum)

    def test_sent_document_noted_through_the_real_queue(self):
        """The queue's own call, with its own `success_pids` (partner records)."""
        self.event.bf_sensitive = False
        doc = self._doc(self.agenda, "par-la-file.pdf")
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id, "subject": "OdJ",
            "message_type": "email_outgoing",
            "body_html": f"<a href='/web/content/{doc.id}?access_token=t'>d</a>",
            "recipient_ids": [(6, 0, self.guest.ids)]})
        with patch.object(type(self.env["ir.mail_server"]), "send_email",
                          return_value="<id@essai>"):
            mail.send()
        self.assertTrue(self.env["bf.meeting.landing.sent.document"].sudo().search(
            [("attachment_id", "=", doc.id)]))

    def test_sensitive_documents_are_not_noted(self):
        doc = self._doc(self.agenda, "pre-lecture.pdf")
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": self.agenda.id, "subject": "OdJ",
            "body_html": f"<a href='/web/content/{doc.id}?access_token=t'>d</a>",
            "recipient_ids": [(6, 0, self.guest.ids)]})
        mail._postprocess_sent_message(success_pids=self.guest.ids)
        self.assertFalse(self.env["bf.meeting.landing.sent.document"].sudo().search(
            [("attachment_id", "=", doc.id)]))


@tagged("post_install", "-at_install")
class TestEventPageField(_Fixture, TransactionCase):
    """The page's address on the event form."""

    def setUp(self):
        super().setUp()
        self._base()
        self.event.bf_sensitive = False
        self.employee = new_test_user(self.env, login="employe-essai",
                                      groups="base.group_user")

    def _seen_by(self, user):
        return self.event.with_user(user).bf_landing_page_url

    def test_nobody_without_agenda_or_report(self):
        self.assertFalse(self._seen_by(self.env.user))

    def test_reader_of_the_agenda_sees_it(self):
        self._agenda()
        url = self._seen_by(self.env.user)
        self.assertTrue(url and url.endswith(self.event.sudo().bf_landing_token))

    def test_employee_who_cannot_read_the_agenda_does_not(self):
        self._agenda()
        with patch.object(type(self.env["meeting.agenda"]), "has_access",
                          return_value=False), \
                patch.object(type(self.env["meeting.record"]), "has_access",
                             return_value=False):
            self.assertFalse(self._seen_by(self.employee))

    def test_sensitive_meeting_shows_it(self):
        self.event.bf_sensitive = True
        self.assertTrue(self._seen_by(self.employee))

    def test_no_token_drawn_for_who_may_not_see_it(self):
        event = _event(self.env)
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_landing_token = NULL WHERE id = %s", (event.id,))
        event.invalidate_recordset()
        self.assertFalse(event.with_user(self.employee).bf_landing_page_url)
        self.assertFalse(event.sudo().bf_landing_token)
