from odoo import api, fields, models


class PrivacyRetentionPolicy(models.Model):
    """Politique de rétention des données par finalité."""

    _name = "privacy.retention.policy"
    _description = "Data retention policy"
    _order = "purpose_id, id"

    purpose_id = fields.Many2one(
        comodel_name="privacy.purpose",
        string="Purpose",
        required=True,
        ondelete="cascade",
        index=True,
        help="The purpose this retention policy applies to",
    )
    retention_days = fields.Integer(
        string="Retention days",
        required=True,
        default=365,
        help="Number of days the data is kept after the triggering event",
    )
    trigger_on = fields.Selection(
        selection=[
            ("expiration", "After expiry"),
            ("withdrawal", "After withdrawal"),
            ("both", "After expiry or withdrawal"),
        ],
        string="Trigger",
        default="both",
        required=True,
        help="When to start counting the retention period",
    )
    destruction_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymize the data"),
            ("delete", "Delete the records"),
            ("archive", "Archive only"),
            ("manual", "Manual review"),
        ],
        string="Destruction method",
        default="anonymize",
        required=True,
        help="How to handle the data after the retention period",
    )
    data_categories = fields.Text(
        string="Data categories",
        help="Categories of personal information covered by this policy",
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    notes = fields.Text(
        string="Notes",
        help="Additional notes about this retention policy",
    )

    # Statistics
    destruction_request_count = fields.Integer(
        string="Destruction requests",
        compute="_compute_destruction_request_count",
    )

    _sql_constraints = [
        (
            "purpose_company_uniq",
            "unique(purpose_id, company_id)",
            "Each purpose can only have one retention policy per company!",
        ),
    ]

    @api.depends("purpose_id")
    def _compute_display_name(self):
        for record in self:
            if record.purpose_id:
                record.display_name = f"Rétention : {record.purpose_id.name}"
            else:
                record.display_name = "Nouvelle politique de rétention"

    def _compute_destruction_request_count(self):
        for record in self:
            record.destruction_request_count = self.env["privacy.destruction.request"].search_count([
                ("policy_id", "=", record.id),
            ])

    def action_view_destruction_requests(self):
        """View destruction requests for this policy."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": f"Demandes de destruction - {self.purpose_id.name}",
            "res_model": "privacy.destruction.request",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("policy_id", "=", self.id)],
            "context": {"default_policy_id": self.id},
        }
