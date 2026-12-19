from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfInsuranceCoverage(models.Model):
    _name = "bf.insurance.coverage"
    _description = "Coverage of a policy"
    _order = "policy_id, sequence, id"

    sequence = fields.Integer(default=10)
    policy_id = fields.Many2one(
        "bf.insurance.policy", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="policy_id.company_id", store=True)
    currency_id = fields.Many2one(related="policy_id.currency_id")
    coverage_type_id = fields.Many2one(
        "bf.insurance.coverage.type",
        string="Coverage",
        required=True,
        domain="[('category', '!=', 'attestation'), '|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    category = fields.Selection(related="coverage_type_id.category")
    limit_occurrence = fields.Monetary(
        string="Limit per occurrence",
        currency_field="currency_id",
        help="For a bond: the amount guaranteed.",
    )
    limit_aggregate = fields.Monetary(
        string="Aggregate limit", currency_field="currency_id"
    )
    deductible = fields.Monetary(currency_field="currency_id")
    note = fields.Char()

    @api.constrains("company_id", "policy_id")
    def _check_policy_company(self):
        for rec in self:
            if rec.company_id != rec.policy_id.company_id:
                raise ValidationError(
                    self.env._("This line belongs to the company of its policy.")
                )
