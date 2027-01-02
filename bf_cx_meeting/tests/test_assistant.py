"""Who is asked for feedback after a meeting, and when.

Until 18.0.1.5.0 each way of sending the report asked on the spot, and the
request went to the client of the project (often the company). Since
18.0.1.6.0 a report sent BY ODOO (direct send, email wizard) queues one
« cx » request in bf_meeting, due 24 h later; the queue asks each recipient
of the report who belongs to the client, one request per person, and never a
person already asked something else for the same meeting. A report declared
sent by hand asks nobody. A report sent to the team alone asks nobody.
"""
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.bf_cx.tests.common import CxBridgeCase


@tagged("post_install", "-at_install")
class TestMeetingFeedbackWizard(CxBridgeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client_company = cls.env["res.partner"].create({
            "name": "Client inc. (essai)", "is_company": True,
            "email": "client-societe@example.com"})
        cls.client_contact = cls.env["res.partner"].create({
            "name": "Personne cliente (essai)", "parent_id": cls.client_company.id,
            "email": "personne-cliente@example.com"})
        cls.client_contact_2 = cls.env["res.partner"].create({
            "name": "Deuxième cliente (essai)", "parent_id": cls.client_company.id,
            "email": "deuxieme-cliente@example.com"})
        cls.colleague = cls.env["res.partner"].create({
            "name": "Collègue (essai)", "email": "collegue@example.com"})
        cls.project = cls.env["project.project"].create(
            {"name": "Projet assistant CX", "partner_id": cls.client_company.id})
        cls.template = cls.env.ref("bf_meeting.meeting_report_mail_template")

    def _meeting(self):
        return self.env["meeting.record"].create({
            "name": "Rencontre assistant CX",
            "project_id": self.project.id,
            "date": "2026-07-20 14:00:00",
            "meeting_type": "video",
        })

    def _send_by_wizard(self, meeting, partners, template=True):
        ctx = {
            "default_model": "meeting.record",
            "default_res_ids": meeting.ids,
            "default_composition_mode": "comment",
        }
        if template:
            ctx["default_template_id"] = self.template.id
        composer = self.env["mail.compose.message"].with_context(**ctx).create(
            {} if template else {"body": "Un simple mot"})
        composer.partner_ids = [Command.set(partners.ids)]
        composer._action_send_mail()
        return composer

    def _run_queue(self, meeting):
        meeting.sudo().solicitation_ids.write(
            {"due_date": fields.Datetime.now() - timedelta(minutes=1)})
        self.env["meeting.solicitation"]._cron_process()

    def _line(self, meeting):
        return meeting.sudo().solicitation_ids.filtered(lambda s: s.kind == "cx")

    def test_wizard_to_the_client_asks_the_person_after_24_hours(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact)
        self.assertEqual(meeting.report_state, "sent")
        self.assertFalse(self.ratings_of(meeting), "nothing leaves before 24 h")
        self._run_queue(meeting)
        ratings = self.ratings_of(meeting)
        self.assertEqual(ratings.partner_id, self.client_contact,
                         "the person who got the report, not the company")
        self.assertTrue(meeting.bf_cx_feedback_requested)
        self.assertEqual(self._line(meeting).state, "done")

    def test_each_client_recipient_is_asked_once(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(
            meeting, self.client_contact | self.client_contact_2 | self.colleague)
        self._run_queue(meeting)
        self.assertEqual(self.ratings_of(meeting).partner_id,
                         self.client_contact | self.client_contact_2)
        self.assertTrue(self.mails_to(self.client_contact_2))
        self.assertFalse(self.mails_to(self.client_company))

    def test_the_email_is_addressed_to_the_person(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact_2)
        self._run_queue(meeting)
        mail = self.mails_to(self.client_contact_2)
        self.assertTrue(mail)
        self.assertIn("Deuxième cliente", mail[:1].body_html)

    def test_a_person_already_asked_for_this_meeting_is_not_asked_again(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact | self.client_contact_2)
        with patch.object(type(meeting), "_bf_solicited_partners",
                          lambda s, exclude=None: self.client_contact):
            self._run_queue(meeting)
        self.assertEqual(self.ratings_of(meeting).partner_id, self.client_contact_2)

    def test_wizard_to_the_team_alone_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.colleague)
        self._run_queue(meeting)
        self.assertNothingSent(meeting, partner=self.client_company)
        self.assertFalse(meeting.bf_cx_feedback_requested)
        self.assertEqual(self._line(meeting).state, "skipped")

    def test_wizard_with_another_template_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact, template=False)
        self._run_queue(meeting)
        self.assertFalse(self.ratings_of(meeting))
        self.assertFalse(meeting.solicitation_ids)

    def test_wizard_gate_off_asks_nobody_and_says_why(self):
        self.set_gate("bf_cx.meeting_feedback", False)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact)
        self._run_queue(meeting)
        self.assertNothingSent(meeting, partner=self.client_company)
        self.assertEqual(self._line(meeting).state, "skipped")
        self.assertIn(self._line(meeting).reason,
                      ("Client feedback is turned off.", "L'avis du client est désactivé."))

    def test_direct_send_queues_the_report_recipients(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        meeting.report_recipient_ids = [Command.set(self.client_contact.ids)]
        meeting.action_send_report_direct()
        self.assertEqual(self._line(meeting).recipient_ids, self.client_contact)
        self._run_queue(meeting)
        self.assertEqual(self.ratings_of(meeting).partner_id, self.client_contact)

    def test_a_report_declared_sent_by_hand_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        meeting.report_recipient_ids = [Command.set(self.client_contact.ids)]
        meeting.action_mark_report_sent_manually()
        self._run_queue(meeting)
        self.assertFalse(self.ratings_of(meeting))
        self.assertFalse(meeting.solicitation_ids)

    def test_a_project_that_does_not_solicit_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        self.project.meeting_solicit_after = False
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact)
        self._run_queue(meeting)
        self.assertFalse(self.ratings_of(meeting))
        self.assertEqual(self._line(meeting).state, "skipped")

    def test_a_failing_ask_never_breaks_the_wizard_nor_the_queue(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        with patch.object(type(meeting), "_bf_cx_request_feedback",
                          side_effect=RuntimeError("boom")), \
                self.assertLogs("odoo.addons.bf_meeting.models.meeting_solicitation",
                                level="ERROR"):
            self._send_by_wizard(meeting, self.client_contact)
            self._run_queue(meeting)
        self.assertEqual(meeting.report_state, "sent")
        self.assertEqual(self._line(meeting).state, "skipped")
        self.assertIn("boom", self._line(meeting).reason)

    def test_a_meeting_asked_before_the_queue_is_not_asked_again(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        meeting.bf_cx_feedback_requested = True
        self._send_by_wizard(meeting, self.client_contact)
        self._run_queue(meeting)
        self.assertFalse(self.ratings_of(meeting))
        self.assertEqual(self._line(meeting).state, "skipped")
        self.assertIn(self._line(meeting).reason,
                      ("Feedback was already asked for this meeting.",
                       "Un avis a déjà été demandé pour cette rencontre."))

    def test_the_request_comes_from_who_sent_the_report(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        sender = self.env["res.users"].create({
            "name": "Expéditrice CX (essai)", "login": "expeditrice-cx-essai",
            "email": "expeditrice@example.com",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("bf_meeting.group_meeting_manager").id])],
        })
        meeting = self._meeting()
        meeting.report_recipient_ids = [Command.set(self.client_contact.ids)]
        meeting.with_user(sender).action_send_report_direct()
        # Le compte rendu lui-même part déjà au nom de l'expéditrice : seuls
        # comptent les courriels nés au passage de la file.
        avant = self.mails_to(self.client_contact)
        self._run_queue(meeting)
        self.assertTrue(self.ratings_of(meeting))
        # Le courriel part dans la langue de la cliente : retrouvé par sa
        # destinataire, pas par son sujet.
        courriel = self.mails_to(self.client_contact) - avant
        self.assertEqual(len(courriel), 1, "une demande d'avis, et une seule")
        self.assertEqual(courriel.author_id, sender.partner_id)
        self.assertIn("expeditrice@example.com", courriel.email_from)
        self.assertNotIn("odoobot", (courriel.email_from or "").lower())
