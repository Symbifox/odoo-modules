from odoo import fields, models


class BfInsuranceSector(models.Model):
    """A line of business. It carries no rule of its own: it only proposes the
    coverages such a business usually needs, so a new sector is a record, never
    code."""

    _name = "bf.insurance.sector"
    _description = "Line of business (insurance)"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)
    coverage_type_ids = fields.Many2many(
        "bf.insurance.coverage.type",
        "bf_insurance_sector_coverage_type_rel",
        "sector_id",
        "coverage_type_id",
        string="Usual coverages",
    )
