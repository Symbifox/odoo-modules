from odoo import fields, models


class PrivacyConsentVoidWizard(models.TransientModel):
    """Ask for the reason, then void the entry (`privacy.consent._privacy_void`).

    The right to void is checked there, on the user, before anything is written.
    """

    _name = "privacy.consent.void.wizard"
    _description = "Void a register entry recorded by mistake"

    consent_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Entry",
        required=True,
        readonly=True,
        ondelete="cascade",
    )
    partner_id = fields.Many2one(
        related="consent_id.subject_partner_id", string="Contact", readonly=True)
    purpose_id = fields.Many2one(
        related="consent_id.purpose_id", string="Purpose", readonly=True)
    status = fields.Selection(
        related="consent_id.status", string="Status", readonly=True)
    reason = fields.Text(
        string="Reason for voiding",
        required=True,
        help="Why this entry is an error: recorded on the wrong contact, never said by "
             "the person, a test. The reason is kept with the entry.",
    )

    def action_void(self):
        self.ensure_one()
        self.consent_id._privacy_void(self.reason)
        return {"type": "ir.actions.act_window_close"}
