from odoo import api, fields, models


class PrivacyPurpose(models.Model):
    _name = "privacy.purpose"
    _description = "Consent purpose"
    _inherit = ["privacy.framework.mixin"]
    _order = "sequence, name"

    code = fields.Char(
        string="Code",
        required=True,
        index=True,
        help="Unique code for this purpose (e.g. \"marketing\", \"recording\")",
    )
    name = fields.Char(
        string="Name",
        required=True,
        translate=True,
    )
    plain_language_summary = fields.Html(
        string="Plain-language summary",
        translate=True,
        sanitize_style=True,
        help="Clear explanation of the purpose in simple language (Law 25 "
             "requirement)",
    )
    requires_consent = fields.Boolean(
        string="Consent required",
        default=True,
        help="If checked, express consent is required for this purpose",
    )
    requires_express_opt_in = fields.Boolean(
        string="Express consent required",
        default=False,
        help="If checked, affirmative express consent is required (not "
             "implied)",
    )
    default_validity_days = fields.Integer(
        string="Default validity (days)",
        default=365,
        help="Number of days during which consent remains valid (0 = no "
             "expiry)",
    )
    channel_scope = fields.Selection(
        selection=[
            ("email", "Email"),
            ("sms", "SMS"),
            ("phone", "Phone"),
            ("video", "Video"),
            ("in_person", "In person"),
            ("all", "All channels"),
        ],
        string="Channel scope",
        default="all",
        help="Communication channel this purpose applies to",
    )
    context_scope = fields.Selection(
        selection=[
            ("project", "Project"),
            ("marketing", "Marketing"),
            ("meeting", "Meeting"),
            ("crm", "Sales/CRM"),
            ("general", "General"),
        ],
        string="Context scope",
        default="general",
        help="Context in which this purpose is usually used",
    )
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    # Auto-expiration for pending consents
    auto_expire_pending_days = fields.Integer(
        string="Auto-expire pending (days)",
        default=0,
        help="Automatically expire pending consent requests after this "
             "number of days (0 = no automatic expiry)",
    )

    # Related fields
    notice_ids = fields.One2many(
        comodel_name="privacy.notice",
        inverse_name="purpose_id",
        string="Consent templates",
    )
    consent_ids = fields.One2many(
        comodel_name="privacy.consent",
        inverse_name="purpose_id",
        string="Consents",
    )
    email_sequence_ids = fields.One2many(
        comodel_name="privacy.email.sequence",
        inverse_name="purpose_id",
        string="Email sequences",
    )
    retention_policy_ids = fields.One2many(
        comodel_name="privacy.retention.policy",
        inverse_name="purpose_id",
        string="Retention policies",
    )
    docuseal_template_ids = fields.One2many(
        comodel_name="privacy.docuseal.template",
        inverse_name="purpose_id",
        string="DocuSeal templates",
    )

    _sql_constraints = [
        (
            "code_company_uniq",
            "unique(code, company_id)",
            "The purpose code must be unique per company!",
        ),
    ]

    @api.depends("code", "name")
    def _compute_display_name(self):
        for record in self:
            if record.code:
                record.display_name = f"[{record.code}] {record.name}"
            else:
                record.display_name = record.name or ""
