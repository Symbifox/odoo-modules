"""The two PDFs of the landing page (18.0.1.2.0).

The renderer is replaced: a test database may read no stored attachment, and
what is checked here is who gets which PDF, not wkhtmltopdf.
"""

from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from ..models.calendar_event import PARAM_ENABLED, ROUTE
from .test_landing import _event

AGENDA_REPORT = "bf_meeting.action_report_meeting_agenda"
PIXEL = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
         "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
RECORD_REPORT = "bf_meeting.action_report_meeting_record"


@tagged("post_install", "-at_install")
class TestLandingPdf(HttpCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        self.event = _event(self.env)
        self.project = self.env["project.project"].create(
            {"name": "Projet essai"})
        self.client_co = self.env["res.partner"].create(
            {"name": "Client inc.", "is_company": True})
        self.guest = self.env["res.partner"].create(
            {"name": "Invitée", "email": "invitee@essai.test",
             "parent_id": self.client_co.id})
        self.other = self.env["res.partner"].create(
            {"name": "Autre", "email": "autre@essai.test"})
        self.event.partner_ids = [(4, self.guest.id)]
        self.rendered = []
        self.render_contexts = []

    @contextmanager
    def _renderer(self):
        rendered = self.rendered

        def fake(report_self, report_ref, res_ids=None, data=None):
            rendered.append((report_ref, list(res_ids or [])))
            self.render_contexts.append(dict(report_self.env.context))
            return b"%PDF-1.4 essai", "pdf"

        Report = type(self.env["ir.actions.report"])
        with patch.object(Report, "_render_qweb_pdf", fake):
            yield

    def _base(self, token=None):
        return ROUTE + (token or self.event.bf_landing_token)

    def _page(self):
        res = self.url_open(self._base())
        self.assertEqual(res.status_code, 200)
        return res.text

    def _pdf(self, name, token=None):
        with self._renderer():
            return self.url_open(f"{self._base(token)}/{name}")

    def _agenda_unsent(self, **vals):
        return self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ essai",
            "project_id": self.project.id,
            "date": self.event.start,
            "calendar_event_id": self.event.id,
            "objectives": "OBJECTIF-ESSAI",
            **vals,
        })

    def _agenda(self, **vals):
        agenda = self._agenda_unsent(**vals)
        agenda.action_mark_sent_manually()
        return agenda

    def _record(self, recipients):
        record = self.env["meeting.record"].create({
            "name": "CR essai",
            "room_name": "Essai",
            "date": self.event.start,
            "project_id": self.project.id,
            "calendar_event_id": self.event.id,
            "summary": "RESUME-ESSAI",
        })
        record.write({"report_state": "sent",
                      "report_sent_date": fields.Datetime.now(),
                      "report_recipient_ids": [(6, 0, recipients.ids)]})
        return record

    # ------------------------------------------------------------------

    def test_nothing_sent_offers_no_pdf(self):
        text = self._page()
        self.assertNotIn(".pdf", text)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self.assertEqual(self._pdf("compte-rendu.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    def test_report_pdf(self):
        record = self._record(self.guest)
        self.assertIn("/compte-rendu.pdf", self._page())
        res = self._pdf("compte-rendu.pdf")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, b"%PDF-1.4 essai")
        self.assertEqual(res.headers["Content-Type"], "application/pdf")
        self.assertIn("attachment", res.headers["Content-Disposition"])
        self.assertIn(record._bf_nom_fichier_pdf(), res.headers["Content-Disposition"])
        self.assertIn("noindex", res.headers.get("X-Robots-Tag", ""))
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(self.rendered, [(RECORD_REPORT, [record.id])])

    def test_report_pdf_follows_the_report_rule(self):
        """Left an outside guest out: no report on the page, no PDF either."""
        self._record(self.other)
        self.assertNotIn("/compte-rendu.pdf", self._page())
        self.assertEqual(self._pdf("compte-rendu.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    def test_agenda_pdf(self):
        agenda = self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        self.assertIn("/ordre-du-jour.pdf", self._page())
        res = self._pdf("ordre-du-jour.pdf")
        self.assertEqual(res.status_code, 200)
        self.assertIn(agenda._bf_nom_fichier_pdf(), res.headers["Content-Disposition"])
        self.assertEqual(self.rendered, [(AGENDA_REPORT, [agenda.id])])

    def test_agenda_pdf_through_the_participants(self):
        """No recipient: the agenda email went to the participants. The
        guest's company counts for the guest."""
        self._agenda(participant_ids=[(6, 0, [self.client_co.id])])
        self.assertIn("/ordre-du-jour.pdf", self._page())
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)

    def test_agenda_shown_but_its_pdf_not_to_a_guest_it_never_reached(self):
        """The PDF lists the participants and the shared documents (token
        links): the page shows the agenda, the PDF stays with its recipients."""
        self._agenda(recipient_ids=[(6, 0, [self.other.id])],
                     participant_ids=[(6, 0, [self.guest.id])])
        text = self._page()
        self.assertIn("OBJECTIF-ESSAI", text)
        self.assertNotIn("/ordre-du-jour.pdf", text)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    def test_agenda_pdf_link_only_when_the_shown_agenda_is_the_sent_one(self):
        """18.0.2.2.0: a confirmed agenda not sent is shown; the PDF link
        would hand the OTHER agenda (the sent one) under its heading."""
        self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        self.assertIn("/ordre-du-jour.pdf", self._page())
        later = self._agenda_unsent(objectives="OBJECTIF-CONFIRME",
                                    date=self.event.start + timedelta(minutes=5))
        self.env.flush_all()
        self.env.cr.precommit.run()
        later.write({"state": "confirmed"})
        self.env.flush_all()
        self.env.cr.precommit.run()
        text = self._page()
        self.assertIn("OBJECTIF-CONFIRME", text)
        self.assertNotIn("/ordre-du-jour.pdf", text)

    def test_agenda_changed_since_sent_has_no_pdf(self):
        agenda = self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        agenda.write({"objectives": "OBJECTIF-RETOUCHE-INTERNE"})
        self.assertTrue(agenda.has_changes_since_sent)
        self.assertNotIn("/ordre-du-jour.pdf", self._page())
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    def test_bad_token_or_switched_off_is_404(self):
        self._record(self.guest)
        self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        self.assertEqual(self._pdf("compte-rendu.pdf", "A" * 43).status_code, 404)
        self.assertEqual(self._pdf("ordre-du-jour.pdf", "A" * 43).status_code, 404)
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        self.assertEqual(self._pdf("compte-rendu.pdf").status_code, 404)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    def test_another_meetings_token_does_not_open_this_report(self):
        self._record(self.guest)
        elsewhere = _event(self.env, name="Autre rencontre")
        self.assertEqual(
            self._pdf("compte-rendu.pdf", elsewhere.bf_landing_token).status_code, 404)
        self.assertEqual(self.rendered, [])

    # -- First adversarial review of 18.0.1.2.0 ------------------------

    def test_page_pdfs_are_rendered_without_shared_documents(self):
        """The real report, rendered as HTML (test mode), not the fake."""
        # The company logo may sit in external storage: a local one for the test.
        self.env.company.meeting_logo = PIXEL
        record = self._record(self.guest)
        # A file added to the tab after the email left.
        doc = self.env["ir.attachment"].create({
            "name": "Fichier-de-travail-ESSAI.txt",
            "raw": b"travail interne",
            "res_model": "meeting.record",
            "res_id": record.id,
            "bf_meeting_document": True,
        })
        self.assertTrue(record._bf_shared_document_links())
        doc.access_token = False
        self.env.flush_all()
        res = self.url_open(f"{self._base()}/compte-rendu.pdf")
        self.assertEqual(res.status_code, 200)
        self.assertIn("RESUME-ESSAI", res.text)   # the real report
        self.assertNotIn("Fichier-de-travail-ESSAI", res.text)
        self.assertNotIn("access_token", res.text)
        doc.invalidate_recordset()
        self.assertFalse(doc.access_token)   # the public GET created none

    def _sent_through_the_composer(self, agenda, partners):
        agenda.message_post(body="Voici l'ordre du jour", message_type="comment",
                            subtype_xmlid="mail.mt_comment",
                            partner_ids=partners.ids)

    def test_agenda_pdf_reads_who_the_composer_reached(self):
        """`recipient_ids` names the guest; the composer sent elsewhere."""
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.guest.id])])
        self._sent_through_the_composer(agenda, self.other)
        self.assertIn("OBJECTIF-ESSAI", self._page())
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self._sent_through_the_composer(agenda, self.guest)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)
        # A later public message to one colleague retakes bf_meeting's
        # snapshot: the PDF would show what the guest never received.
        self._sent_through_the_composer(agenda, self.other)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)

    def test_agenda_pdf_reads_who_the_direct_send_reached(self):
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.other.id])])
        self.env["mail.mail"].create({
            "model": "meeting.agenda",
            "res_id": agenda.id,
            "message_type": "email_outgoing",
            "subject": "Ordre du jour",
            "body_html": "<p>Ordre du jour</p>",
            "recipient_ids": [(6, 0, [self.guest.id])],
            "state": "sent",
        })
        agenda.write({"email_sent_date": fields.Datetime.now()})
        agenda._capture_sent_snapshot()
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)

    def test_agenda_pdf_recipients_changed_after_the_send(self):
        agenda = self._agenda(recipient_ids=[(6, 0, [self.other.id])])
        agenda.recipient_ids = [(4, self.guest.id)]
        self.assertFalse(agenda.has_changes_since_sent)
        # Declared by hand, no trace: the fields are all there is. A real
        # sending trace, when there is one, wins (tests above).
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)

    def test_agenda_without_a_snapshot_has_no_pdf(self):
        agenda = self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        # The snapshot write is still pending in the ORM: flush it first, or
        # it lands on top of the UPDATE.
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE meeting_agenda SET sent_snapshot_json = NULL WHERE id = %s",
            (agenda.id,))
        agenda.invalidate_recordset()
        self.assertFalse(agenda.has_changes_since_sent)
        self.assertIn("OBJECTIF-ESSAI", self._page())
        self.assertNotIn("/ordre-du-jour.pdf", self._page())
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)

    def test_no_outside_guest_no_pdf(self):
        self.event.partner_ids = [(3, self.guest.id)]
        self._record(self.guest)
        self._agenda(recipient_ids=[(6, 0, [self.guest.id])])
        text = self._page()
        self.assertIn("RESUME-ESSAI", text)
        self.assertNotIn(".pdf", text)
        self.assertEqual(self._pdf("compte-rendu.pdf").status_code, 404)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self.assertEqual(self.rendered, [])

    # -- Second adversarial review of 18.0.1.2.0 -----------------------

    def _incoming(self, agenda, partners):
        """A reply-all received on the agenda: `email`, with the copied partners."""
        agenda.message_post(body="Re: ordre du jour", message_type="email",
                            subtype_xmlid="mail.mt_comment",
                            partner_ids=partners.ids)

    def test_an_incoming_reply_is_not_a_sending(self):
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.other.id])])
        self._sent_through_the_composer(agenda, self.other)
        self._incoming(agenda, self.guest | self.other)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)

    def test_a_reply_does_not_hide_the_pdf(self):
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.guest.id])])
        self._sent_through_the_composer(agenda, self.guest)
        self._incoming(agenda, self.env["res.partner"])
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)

    def _direct_send(self, agenda, partners, state="sent"):
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda",
            "res_id": agenda.id,
            "message_type": "email_outgoing",
            "subject": "Ordre du jour",
            "body_html": "<p>Ordre du jour</p>",
            "recipient_ids": [(6, 0, partners.ids)],
            "state": state,
        })
        agenda.write({"email_sent_date": agenda.email_sent_date or fields.Datetime.now()})
        agenda._capture_sent_snapshot()
        return mail

    def test_a_purged_last_sending_proves_nothing(self):
        """Composer to the guest yesterday, direct send to someone else today,
        its mail purged: yesterday's recipients do not answer for today."""
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.guest.id])])
        self._sent_through_the_composer(agenda, self.guest)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE mail_message SET date = date - interval '1 day' "
            "WHERE model = 'meeting.agenda' AND res_id = %s", (agenda.id,))
        self.env["mail.message"].invalidate_model()
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)  # snapshot is newer
        agenda._capture_sent_snapshot()
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE meeting_agenda SET sent_snapshot_date = sent_snapshot_date - interval '1 day' "
            "WHERE id = %s", (agenda.id,))
        agenda.invalidate_recordset()
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)
        mail = self._direct_send(agenda, self.other)
        mail.unlink()
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)

    def test_a_failed_direct_send_reached_no_one(self):
        agenda = self._agenda_unsent(recipient_ids=[(6, 0, [self.guest.id])])
        self._direct_send(agenda, self.guest, state="exception")
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 404)
        self._direct_send(agenda, self.guest)
        self.assertEqual(self._pdf("ordre-du-jour.pdf").status_code, 200)
