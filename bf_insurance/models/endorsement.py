from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfInsuranceEndorsement(models.Model):
    """Additional insured, primary and non-contributory, waiver of subrogation:
    each needs its own endorsement, which a line on a certificate does not
    replace."""

    _name = "bf.insurance.endorsement"
    _description = "Policy endorsement"
    _order = "policy_id, id"

    policy_id = fields.Many2one(
        "bf.insurance.policy", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="policy_id.company_id", store=True)
    kind = fields.Selection(
        [
            ("additional_insured", "Additional insured"),
            ("primary", "Primary and non-contributory"),
            ("waiver", "Waiver of subrogation"),
            ("notice", "Notice of cancellation"),
            ("other", "Other"),
        ],
        required=True,
        default="additional_insured",
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="In favour of",
        help="The client, landlord or principal the endorsement names.",
    )
    reference = fields.Char(string="Endorsement number")
    date = fields.Date(string="Effective")
    notice_days = fields.Integer(
        string="Notice (days)",
        help="Notice of cancellation: days the insurer promises before "
        "cancelling or reducing the coverage.",
    )
    note = fields.Char()

    @api.constrains("company_id", "policy_id")
    def _check_policy_company(self):
        for rec in self:
            if rec.company_id != rec.policy_id.company_id:
                raise ValidationError(
                    self.env._("This line belongs to the company of its policy.")
                )
