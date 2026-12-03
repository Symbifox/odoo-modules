from odoo import api, fields, models


class PrivacyEmailSequence(models.Model):
    """Configuration des séquences de courriel pour les rappels de consentement."""

    _name = "privacy.email.sequence"
    _description = "Consent email sequence"
    _order = "purpose_id, sequence"

    name = fields.Char(
        string="Name",
        required=True,
        help="Internal name of this sequence step",
    )
    purpose_id = fields.Many2one(
        comodel_name="privacy.purpose",
        string="Purpose",
        required=True,
        ondelete="cascade",
        index=True,
        help="The purpose this email sequence applies to",
    )
    sequence = fields.Integer(
        string="Sequence",
        required=True,
        default=1,
        help="Order in the sequence (1 = first reminder, 2 = second, etc.)",
    )
    days_after_previous = fields.Integer(
        string="Days after the previous one",
        required=True,
        default=7,
        help="Number of days to wait after the previous step (or the "
             "initial request for step 1)",
    )
    mail_template_id = fields.Many2one(
        comodel_name="mail.template",
        string="Email template",
        required=True,
        domain="[('model_id.model', '=', 'privacy.consent')]",
        help="Email template to use for this reminder",
    )
    only_if_not_opened = fields.Boolean(
        string="Only if not opened",
        default=False,
        help="Send only if the previous email was not opened (requires "
             "the mail_tracking module)",
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    _sql_constraints = [
        (
            "purpose_sequence_uniq",
            "unique(purpose_id, sequence, company_id)",
            "Each sequence number must be unique per purpose!",
        ),
    ]

    @api.depends("name", "sequence")
    def _compute_display_name(self):
        for record in self:
            record.display_name = f"{record.name} (Étape {record.sequence})"
