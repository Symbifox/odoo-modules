import json

from odoo import api, fields, models


class PrivacyLibresignTemplate(models.Model):
    """Configuration de modèle pour les demandes de signature LibreSign."""

    _name = "privacy.libresign.template"
    _description = "LibreSign template"
    _order = "purpose_id, name"

    name = fields.Char(
        string="Name",
        required=True,
        help="Internal name for this template",
    )
    purpose_id = fields.Many2one(
        comodel_name="privacy.purpose",
        string="Purpose",
        required=True,
        ondelete="cascade",
        index=True,
        help="The privacy purpose for which this template is used",
    )
    active = fields.Boolean(default=True)

    # PDF Template
    pdf_template = fields.Binary(
        string="PDF template",
        help="Upload a PDF to use as the signature document template",
    )
    pdf_template_filename = fields.Char(
        string="PDF file name",
    )

    # Field Mapping
    field_mapping = fields.Text(
        string="Field mapping",
        help="JSON mapping of Odoo fields to the document "
             "placeholders.\nExample:\n{\n    \"partner_name\": "
             "\"subject_partner_id.name\",\n    \"partner_email\": "
             "\"subject_partner_id.email\",\n    \"purpose_name\": "
             "\"purpose_id.name\",\n    \"company_name\": "
             "\"company_id.name\"\n}",
        default="""{
    "partner_name": "subject_partner_id.name",
    "partner_email": "subject_partner_id.email",
    "purpose_name": "purpose_id.name",
    "company_name": "company_id.name"
}""",
    )

    # Email Settings
    custom_message = fields.Text(
        string="Custom message",
        help="Custom message to include in the signature request",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    _sql_constraints = [
        (
            "purpose_company_uniq",
            "unique(purpose_id, company_id)",
            "Only one LibreSign template is allowed per purpose per company!",
        ),
    ]

    @api.depends("name", "purpose_id")
    def _compute_display_name(self):
        for record in self:
            if record.purpose_id:
                record.display_name = f"{record.name} ({record.purpose_id.name})"
            else:
                record.display_name = record.name or "Nouveau modèle"

    def get_field_values(self, consent):
        """Get field values for a consent record based on mapping."""
        self.ensure_one()

        values = {}
        try:
            mapping = json.loads(self.field_mapping or "{}")
        except json.JSONDecodeError:
            mapping = {}

        for field_name, odoo_path in mapping.items():
            value = consent
            for attr in odoo_path.split("."):
                if hasattr(value, attr):
                    value = getattr(value, attr)
                else:
                    value = ""
                    break
            values[field_name] = str(value) if value else ""

        return values
