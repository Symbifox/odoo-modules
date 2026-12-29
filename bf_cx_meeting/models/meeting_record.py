"""Post-report feedback request.

Hooks both ways of sending the report: action_send_report_direct, and the
email wizard opened by action_send_report (see mail_compose_message.py),
which does not go through action_send_report_direct. Opt-in via
bf_cx.meeting_feedback, the bf_cx anti-oversolicitation cooldown applies
per contact, and the per-record flag bf_cx_feedback_requested prevents a
second request when the same report is resent past the cooldown.

The client is asked only when the report reached them: one of the
recipients belongs to the client of the project. A report sent to the
team alone asks nobody.
"""
import logging

from odoo import _, fields, models

from odoo.addons.bf_cx.models.bf_cx_feedback import param_is_true

_logger = logging.getLogger(__name__)


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    bf_cx_feedback_requested = fields.Boolean(
        string="CX feedback requested",
        copy=False,
        help=(
            "A feedback request was already sent for this meeting: "
            "sending the report again does not trigger another request."
        ),
    )

    def action_send_report_direct(self):
        res = super().action_send_report_direct()
        self._bf_cx_request_feedback_safe(self.report_recipient_ids)
        return res

    def _bf_cx_request_feedback_safe(self, recipients):
        """Ask for feedback without ever breaking the report send."""
        try:
            with self.env.cr.savepoint():
                self._bf_cx_maybe_request_feedback(recipients=recipients)
        except Exception:  # noqa: BLE001 - never break the report send
            _logger.exception(
                "bf_cx_meeting: feedback request failed for meeting %s",
                self.ids,
            )

    def _bf_cx_client_among(self, recipients):
        """True when one of `recipients` belongs to the client of the project.

        The rating request goes to `partner_id`, often the client company,
        while the report goes to its people: compare commercial entities.
        """
        self.ensure_one()
        client = self.partner_id.commercial_partner_id
        return bool(client) and any(
            p.commercial_partner_id == client for p in recipients)

    def _bf_cx_maybe_request_feedback(self, recipients=None):
        """Ask the client of each meeting for feedback, at most once.

        `recipients`: the partners the report was sent to. When given, a
        meeting whose report did not reach its client asks nothing.
        """
        if not param_is_true(self.env, "bf_cx.meeting_feedback", default=False):
            return
        template = self.env.ref(
            "bf_cx_meeting.mail_template_meeting_rating",
            raise_if_not_found=False,
        )
        if not template:
            return
        for record in self:
            if record.bf_cx_feedback_requested:
                continue
            partner = record.partner_id
            if not partner or not partner.email:
                continue
            if recipients is not None and not record._bf_cx_client_among(recipients):
                continue
            allowed, blocked = partner._bf_cx_split_solicitable()
            if blocked:
                record.message_post(
                    body=_(
                        "Feedback request not sent: %s was contacted "
                        "recently (over-solicitation guard)."
                    )
                    % partner.display_name
                )
                continue
            lang = record._bf_cx_contact_lang(partner)
            record.with_context(lang=lang or record.env.lang).rating_send_request(
                template, lang=lang, force_send=False
            )
            partner._bf_cx_mark_solicited()
            record.write({"bf_cx_feedback_requested": True})

    def _bf_cx_contact_lang(self, partner):
        """Language of the feedback email: the contact's, else the company's.

        A contact without a language would get the email in the language of
        the context, and a scheduled job has none: the English source. The
        company's language is the better guess. False when neither is
        installed (the template then decides).
        """
        installed = {code for code, _name in self.env["res.lang"].get_installed()}
        for lang in (partner.lang, self.env.company.partner_id.lang):
            if lang in installed:
                return lang
        return False
