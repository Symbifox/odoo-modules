from odoo import _, api, fields, models

KINDS = [
    ("fixed", "Fixed fee"),
    ("capped", "Hours worked, capped"),
    ("hourly", "Hours worked, no cap"),
    ("recurring", "Recurring service"),
]


class BfAgreementVolet(models.Model):
    """A line of schedule A: what is sold, how it is billed, and the hours it
    allows. This is where the hours of the agreement become data."""

    _name = "bf.agreement.volet"
    _description = "Agreement scope line"
    _order = "sequence, id"

    agreement_id = fields.Many2one(
        "bf.agreement", required=True, ondelete="cascade", index=True
    )
    currency_id = fields.Many2one(related="agreement_id.currency_id")
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    description = fields.Text()
    kind = fields.Selection(KINDS, default="fixed", required=True)
    hours = fields.Float(
        help="Fixed fee: the hours included. Capped or hourly: the estimate."
    )
    hours_cap = fields.Float(
        string="Hour cap",
        help="Capped lines: past this, work stops and continuing needs an amendment.",
    )
    rate = fields.Monetary(string="Hourly rate")
    fixed_price = fields.Monetary(
        string="Price",
        help="Fixed fee or recurring price. Empty on a fixed fee: hours × rate.",
    )
    period_months = fields.Integer(
        string="Billing period (months)", default=12, help="Recurring service only."
    )
    discount = fields.Float(string="Discount (%)")
    amount_min = fields.Monetary(compute="_compute_amounts", store=True)
    amount_max = fields.Monetary(compute="_compute_amounts", store=True)

    _sql_constraints = [
        (
            "hours_cap_positive",
            "CHECK(hours_cap >= 0)",
            "An hour cap cannot be negative.",
        ),
        (
            "discount_range",
            "CHECK(discount >= 0 AND discount <= 100)",
            "A discount is between 0 and 100 %.",
        ),
    ]

    @api.depends("kind", "hours", "hours_cap", "rate", "fixed_price", "discount")
    def _compute_amounts(self):
        for volet in self:
            factor = 1 - (volet.discount or 0) / 100
            if volet.kind == "fixed":
                amount = volet.fixed_price or volet.hours * volet.rate
                low = high = amount
            elif volet.kind == "capped":
                low = volet.hours * volet.rate
                high = (volet.hours_cap or volet.hours) * volet.rate
            elif volet.kind == "recurring":
                low = high = volet.fixed_price
            else:
                low, high = 0.0, volet.hours * volet.rate
            volet.amount_min = low * factor
            volet.amount_max = high * factor

    @api.model_create_multi
    def create(self, vals_list):
        agreements = self.env["bf.agreement"].browse(
            {vals.get("agreement_id") for vals in vals_list if vals.get("agreement_id")}
        )
        agreements._check_editable(_("scope lines"))
        return super().create(vals_list)

    def write(self, vals):
        self.agreement_id._check_editable(_("scope lines"))
        return super().write(vals)

    def unlink(self):
        self.agreement_id._check_editable(_("scope lines"))
        return super().unlink()
