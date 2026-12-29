"""The report sent through the email wizard, and the recipient guard.

Until 18.0.1.5.0 only action_send_report_direct asked for feedback: a
report sent through the wizard asked nobody, and a report sent directly
to the team alone still asked the client.
"""
from odoo import Command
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

    def test_wizard_to_the_client_asks(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact)
        self.assertEqual(len(self.ratings_of(meeting)), 1)
        self.assertTrue(meeting.bf_cx_feedback_requested)

    def test_wizard_to_the_team_alone_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.colleague)
        self.assertNothingSent(meeting, partner=self.client_company)
        self.assertFalse(meeting.bf_cx_feedback_requested)

    def test_wizard_with_another_template_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact, template=False)
        self.assertFalse(self.ratings_of(meeting))

    def test_wizard_gate_off_asks_nobody(self):
        self.set_gate("bf_cx.meeting_feedback", False)
        meeting = self._meeting()
        self._send_by_wizard(meeting, self.client_contact)
        self.assertNothingSent(meeting, partner=self.client_company)

    def test_direct_send_to_the_team_alone_asks_nobody(self):
        """The direct path passes the report recipients to the guard."""
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        meeting._bf_cx_request_feedback_safe(self.colleague)
        self.assertFalse(self.ratings_of(meeting))
        meeting._bf_cx_request_feedback_safe(self.client_contact)
        self.assertEqual(len(self.ratings_of(meeting)), 1)

    def test_direct_send_passes_the_report_recipients(self):
        """action_send_report_direct hands report_recipient_ids to the guard."""
        from unittest.mock import patch
        meeting = self._meeting()
        meeting.report_recipient_ids = [Command.set(self.colleague.ids)]
        Meeting = type(meeting)
        # The send itself (PDF, mail) is bf_meeting's: stub it at its source,
        # so that every override above it, ours included, still runs.
        base = next(c for c in Meeting.__mro__
                    if c.__module__.startswith("odoo.addons.bf_meeting.")
                    and "action_send_report_direct" in vars(c))
        with patch.object(Meeting, "_bf_cx_request_feedback_safe",
                          autospec=True) as asked, \
                patch.object(base, "action_send_report_direct", return_value=True):
            meeting.action_send_report_direct()
        asked.assert_called_once()
        self.assertEqual(asked.call_args.args[1], self.colleague)

    def test_a_failing_ask_never_breaks_the_wizard(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self._meeting()
        self.assertHookIsolated(
            meeting, "_bf_cx_maybe_request_feedback",
            lambda: self._send_by_wizard(meeting, self.client_contact))
