from odoo import _, fields, models
from odoo.exceptions import UserError


class BfAgreement(models.Model):
    _name = "bf.agreement"
    _inherit = ["bf.agreement", "bf.sign.mixin"]

    # -- bf.sign hooks --------------------------------------------------------
    def _sign_report_ref(self):
        return "bf_agreement.action_report_agreement"

    def _sign_document_file(self):
        """The prepared PDF, when there is one: it is what the client agreed
        to read, and rendering the clauses would put another document under the
        signature."""
        self.ensure_one()
        return self.document_file or None

    def _sign_document_filename(self):
        self.ensure_one()
        if self.document_file and self.document_filename:
            return self.document_filename
        return f"{self.name}.pdf".replace("/", "-")

    def _sign_default_signers(self):
        self.ensure_one()
        partner = self.partner_signatory_id or self.partner_id
        if not partner:
            return []
        return [
            {"name": partner.name, "email": partner.email, "partner_id": partner.id}
        ]

    def _sign_notice_users(self, request):
        self.ensure_one()
        return self.user_id or self.create_uid

    def _sign_on_signed(self, request):
        """Every signer signed: the agreement is signed, not yet in force."""
        self.ensure_one()
        if self.state != "sent":
            # A signature that arrives on an agreement already signed, in force
            # or reset to draft must not move it: record it and stop.
            self.message_post(
                body=_(
                    "Signature request %(request)s completed, but %(ref)s is "
                    "« %(state)s »: its status was not changed.",
                    request=request.name,
                    ref=self.name,
                    state=dict(self._fields["state"]._description_selection(self.env))[
                        self.state
                    ],
                )
            )
            return
        signed_on = fields.Date.context_today(self, request.signed_on or None)
        self.date_signed = self.date_signed or signed_on
        self.action_mark_signed()
        self.message_post(
            body=_(
                "Signed electronically (request %(request)s). Put it in force "
                "when the service starts: that arms the obligations.",
                request=request.name,
            )
        )

    def _sign_on_refused(self, request, signer, reason=None):
        self.ensure_one()
        self.message_post(
            body=_(
                "%(signer)s declined to sign (request %(request)s)%(reason)s. "
                "The agreement stays sent: reset it to draft to change it.",
                signer=signer.name if signer else _("A signer"),
                request=request.name,
                # The sentence ends with its own period: a reason that ends
                # with one would print two.
                reason=f" : {reason.strip().rstrip('.')}" if reason else "",
            )
        )

    # -- action -----------------------------------------------------------------
    def action_send_for_signature(self):
        self.ensure_one()
        if self.state == "draft":
            self.action_send()
        elif self.state != "sent":
            raise UserError(
                _("Only a draft agreement, or one already sent, goes to signature.")
            )
        return super().action_send_for_signature()
