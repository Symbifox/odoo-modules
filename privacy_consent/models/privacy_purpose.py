from odoo import api, fields, models
from odoo.exceptions import UserError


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
    commercial_messages = fields.Boolean(
        string="Covers commercial messages",
        help="This purpose IS the consent to receive commercial or promotional messages "
             "(newsletters, offers, invitations). Withdrawing such a consent puts the "
             "person's address on the mailing blacklist, and a person who unsubscribes "
             "withdraws it in the register. A purpose that is merely used in a marketing "
             "context (a testimonial, a photo) is not one: leave the box unchecked.",
    )
    cross_border = fields.Boolean(
        string="Communicated outside the jurisdiction",
        help="Personal information collected for this purpose is communicated, or kept "
             "on the organisation's behalf, outside the jurisdiction (in Québec: outside "
             "Québec, s. 17). A privacy impact assessment comes BEFORE such a "
             "communication, which is covered by a written agreement.",
    )
    cross_border_details = fields.Char(
        string="Where and to whom",
        help="The State (province, country) and the recipient or the provider.",
    )
    # Read here, written on the assessment: through this side, a manager
    # attached a purpose to a COMPLETED assessment, whose `purpose_ids` are frozen, and
    # the purpose stopped being reported as missing one.
    impact_assessment_ids = fields.Many2many(
        comodel_name="privacy.impact.assessment",
        relation="privacy_impact_assessment_purpose_rel",
        column1="purpose_id", column2="assessment_id",
        string="Privacy impact assessments",
        readonly=True,
    )
    impact_assessment_missing = fields.Boolean(
        string="Assessment missing",
        compute="_compute_impact_assessment_missing",
        search="_search_impact_assessment_missing",
        help="This purpose is communicated outside the jurisdiction and no completed "
             "assessment of that communication, concluding to an adequate protection, "
             "covers it.",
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

    def _privacy_refuse_assessment_link(self):
        raise UserError(self.env._(
            'A privacy impact assessment is attached to a purpose from the assessment '
            'itself ("Purposes concerned"), not from the purpose.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get("impact_assessment_ids") for vals in vals_list):
            self._privacy_refuse_assessment_link()
        return super().create(vals_list)

    def write(self, vals):
        # Lifted only for the system, like the guard of the assessment it protects.
        if not self.env.su and "impact_assessment_ids" in vals and (
                vals["impact_assessment_ids"] or self.sudo().impact_assessment_ids):
            self._privacy_refuse_assessment_link()
        return super().write(vals)

    @api.depends("code", "name")
    def _compute_display_name(self):
        for record in self:
            if record.code:
                record.display_name = f"[{record.code}] {record.name}"
            else:
                record.display_name = record.name or ""

    # --- communication outside the jurisdiction ---------------------

    def _covered_cross_border_purpose_ids(self):
        """Ids of the purposes a completed cross-border assessment covers, with an
        adequate protection found. An assessment in progress, one made for another
        reason, or one that found the protection inadequate, covers nothing."""
        assessments = self.env["privacy.impact.assessment"].sudo().search([
            ("state", "=", "done"),
            ("trigger", "=", "cross_border"),
            ("adequate_protection", "=", "yes"),
        ])
        return assessments.purpose_ids.ids

    @api.depends("cross_border", "impact_assessment_ids.state",
                 "impact_assessment_ids.trigger", "impact_assessment_ids.adequate_protection")
    def _compute_impact_assessment_missing(self):
        covered = set(self._covered_cross_border_purpose_ids())
        for purpose in self:
            purpose.impact_assessment_missing = bool(
                purpose.cross_border and purpose.id not in covered)

    def _search_impact_assessment_missing(self, operator, value):
        if operator not in ("=", "!="):
            raise NotImplementedError
        missing = (operator == "=") == bool(value)
        covered = self._covered_cross_border_purpose_ids()
        if missing:
            return [("cross_border", "=", True), ("id", "not in", covered)]
        return ["|", ("cross_border", "=", False), ("id", "in", covered)]
