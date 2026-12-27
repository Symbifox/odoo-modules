from odoo import api, fields, models
from odoo.exceptions import UserError


class PrivacyConsentWithdrawWizard(models.TransientModel):
    _name = "privacy.consent.withdraw.wizard"
    _description = "Consent withdrawal wizard"

    consent_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Consent",
        required=True,
        readonly=True,
    )
    partner_id = fields.Many2one(
        related="consent_id.subject_partner_id",
        string="Contact",
        readonly=True,
    )
    purpose_id = fields.Many2one(
        related="consent_id.purpose_id",
        string="Purpose",
        readonly=True,
    )
    withdrawal_reason = fields.Selection(
        selection=[
            ("request", "Request from the person concerned"),
            ("data_deletion", "Data deletion request"),
            ("error", "Consent given in error"),
            ("no_longer_needed", "No longer needed"),
            ("other", "Other"),
        ],
        string="Reason",
        required=True,
    )
    withdrawal_notes = fields.Text(
        string="Additional notes",
        help="Any additional details about this withdrawal",
    )
    update_preferences = fields.Boolean(
        string="Update contact preferences",
        default=True,
        help="Also update the contact's preferences according to this "
             "withdrawal",
    )

    def action_withdraw(self):
        """Withdraw the consent and update records."""
        self.ensure_one()

        if self.consent_id.status != "granted":
            raise UserError(self.env._('Only a granted consent can be withdrawn.'))

        # Build reason text
        # Écrit au consentement (pièce de preuve) : dans la langue du registre, comme le
        # « Raison : » qui l'encadre ; `.selection` rendrait la source anglaise.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        reason_label = dict(self._fields["withdrawal_reason"]._description_selection(
            self.with_context(lang=langue).env)).get(
            self.withdrawal_reason, self.withdrawal_reason
        )
        reason_text = f"Raison : {reason_label}"
        if self.withdrawal_notes:
            reason_text += f"\n{self.withdrawal_notes}"

        # Update consent
        self.consent_id.write({
            "status": "withdrawn",
            "withdrawn_at": fields.Datetime.now(),
            "withdrawal_reason": reason_text,
        })

        # Post message
        self.consent_id.message_post(
            body=f"Consentement retiré.\n{reason_text}",
            message_type="notification",
        )

        # Update preferences if requested
        if self.update_preferences:
            self._update_contact_preferences()

        return {"type": "ir.actions.act_window_close"}

    def _update_contact_preferences(self):
        """Update contact preferences based on purpose type."""
        partner = self.consent_id.subject_partner_id
        purpose_code = self.consent_id.purpose_id.code
        # A withdrawn consent to commercial messages is handled by
        # `privacy.consent._privacy_withdrawal_effects`, which looks at the person's
        # OTHER consents before touching the mailing blacklist and the preference.
        # Writing "marketing: no" here as well blacklisted the address even when the
        # to-do of the withdrawal said it had been kept off.
        if purpose_code not in ("recording", "reference"):
            return

        Preference = self.env["privacy.contact.preference"]
        preference = Preference.search([
            ("partner_id", "=", partner.id),
            ("company_id", "=", self.env.company.id),
        ], limit=1)

        if not preference:
            # Create preference record
            preference = Preference.create({
                "partner_id": partner.id,
            })

        # Update based on purpose
        if purpose_code in ("recording", "reference"):
            # Just add a note
            note = f"Consentement pour {purpose_code} retiré le {fields.Date.today()}"
            existing_notes = preference.notes or ""
            preference.write({
                "notes": f"{existing_notes}\n{note}".strip(),
            })
