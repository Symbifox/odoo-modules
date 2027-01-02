"""Post-report feedback request, through the common queue of bf_meeting.

Since bf_meeting 18.0.3.85.0 a report sent BY ODOO (direct
send, automatic send after the Gen review, email wizard) queues one request
per kind, due 24 h later; a report declared sent by hand, dragged, or written
over RPC queues nothing. This module answers the « cx » kind of that queue.

Who is asked: each recipient of the report who belongs to the client of the
project (same commercial entity), has an email, and was not asked anything
else for this meeting. One rating request per person, in their language. The
bf_cx anti-oversolicitation guard applies per contact (rating_send_request),
and `bf_cx.meeting_feedback` stays the global switch.
"""
import logging

from odoo import _, fields, models

from odoo.addons.bf_cx.models.bf_cx_feedback import param_is_true

_logger = logging.getLogger(__name__)

KIND = "cx"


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
    bf_cx_rating_partner_id = fields.Many2one(
        "res.partner",
        string="CX feedback asked of",
        copy=False,
        readonly=True,
        help="The last person asked for feedback on this meeting. The "
             "rating request is addressed to them, not to the client "
             "company of the project.",
    )

    def _bf_solicitation_kinds(self):
        return super()._bf_solicitation_kinds() + [(KIND, _("Client feedback"))]

    def _bf_solicitation_send(self, kind, solicitation, already):
        if kind != KIND:
            return super()._bf_solicitation_send(kind, solicitation, already)
        if self.bf_cx_feedback_requested:
            # Avisé avant la file (avant 18.0.1.6.0), ou par un appel direct :
            # un renvoi du compte rendu ne redemande rien.
            return self.env["res.partner"].with_context(
                bf_solicitation_reason=_("Feedback was already asked for this meeting."))
        return self._bf_cx_request_feedback(solicitation.recipient_ids, already)

    def _rating_get_partner(self):
        if self.bf_cx_rating_partner_id:
            return self.bf_cx_rating_partner_id
        return super()._rating_get_partner()

    def _bf_cx_client_recipients(self, recipients):
        """The recipients who belong to the client of the project."""
        self.ensure_one()
        client = self.partner_id.commercial_partner_id
        if not client:
            return self.env["res.partner"]
        return recipients.filtered(
            lambda p: p.commercial_partner_id == client and p.email)

    def _bf_cx_request_feedback(self, recipients, already):
        """Ask each client recipient for feedback; return who was asked."""
        self.ensure_one()
        Partner = self.env["res.partner"]
        if not param_is_true(self.env, "bf_cx.meeting_feedback", default=False):
            return Partner.with_context(
                bf_solicitation_reason=_("Client feedback is turned off."))
        template = self.env.ref(
            "bf_cx_meeting.mail_template_meeting_rating",
            raise_if_not_found=False,
        )
        if not template:
            return Partner
        asked = Partner
        for partner in self._bf_cx_client_recipients(recipients) - already:
            allowed, blocked = partner._bf_cx_split_solicitable()
            if blocked:
                self.message_post(
                    body=_(
                        "Feedback request not sent: %s was contacted "
                        "recently (over-solicitation guard)."
                    )
                    % partner.display_name
                )
                continue
            lang = self._bf_cx_contact_lang(partner)
            self.write({"bf_cx_rating_partner_id": partner.id})
            self.with_context(lang=lang or self.env.lang).rating_send_request(
                template, lang=lang, force_send=False
            )
            asked |= partner
        if asked:
            self.write({"bf_cx_feedback_requested": True})
        return asked

    def _bf_cx_maybe_request_feedback(self, recipients=None):
        """Ask at once, outside the queue (kept for direct callers).

        `recipients`: the partners the report reached; by default the client
        of the project. A meeting already asked is not asked again.
        """
        for record in self:
            if record.bf_cx_feedback_requested:
                continue
            record._bf_cx_request_feedback(
                recipients if recipients is not None else record.partner_id,
                self.env["res.partner"])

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
