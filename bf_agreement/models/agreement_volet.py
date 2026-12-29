from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.misc import formatLang

KINDS = [
    ("fixed", "Fixed fee"),
    ("capped", "Hours worked, capped"),
    ("hourly", "Hours worked, no cap"),
    ("recurring", "Recurring service"),
    ("revenue_share", "Share of sales"),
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
    hours_high = fields.Float(
        string="High estimate (hours)",
        help="Capped or hourly lines: the high end of the estimate, between the "
        "estimate and the cap. Installments are often computed on it.",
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
    share_percent = fields.Float(
        string="Share of sales (%)",
        help="Share of sales lines: the percentage of the net sales paid to the "
        "firm. The merge fields of the clauses read the first such line.",
    )
    share_months = fields.Integer(
        string="Share period (months)",
        help="Share of sales lines: how many months the share is paid.",
    )
    schedule_id = fields.Many2one(
        "bf.agreement.schedule",
        string="Schedule",
        copy=False,
        domain="[('agreement_id', '=', agreement_id), ('content', '=', 'scope')]",
        help="The schedule that prints this line. Empty: the first scope schedule.",
    )
    amount_min = fields.Monetary(compute="_compute_amounts", store=True)
    amount_max = fields.Monetary(compute="_compute_amounts", store=True)

    _sql_constraints = [
        (
            "hours_cap_positive",
            "CHECK(hours_cap >= 0)",
            "An hour cap cannot be negative.",
        ),
        (
            "hours_high_positive",
            "CHECK(hours_high >= 0)",
            "A high estimate cannot be negative.",
        ),
        (
            "share_percent_range",
            "CHECK(share_percent >= 0 AND share_percent <= 100)",
            "A share of sales is between 0 and 100 %.",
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
            elif volet.kind == "revenue_share":
                # Paid on sales nobody knows yet: no amount enters the totals.
                low = high = 0.0
            else:
                low, high = 0.0, volet.hours * volet.rate
            volet.amount_min = low * factor
            volet.amount_max = high * factor

    @api.constrains("hours", "hours_high", "hours_cap")
    def _check_hours_high(self):
        for volet in self:
            # Only the kinds that print it: a value left by an earlier kind
            # is ignored, not checked against a cap that no longer shows.
            if not volet.hours_high or volet.kind not in ("capped", "hourly"):
                continue
            if volet.hours_high < volet.hours:
                raise ValidationError(
                    _("%s: the high estimate is below the estimate.", volet.name)
                )
            if (
                volet.kind == "capped"
                and volet.hours_cap
                and volet.hours_high > volet.hours_cap
            ):
                raise ValidationError(
                    _("%s: the high estimate is above the cap.", volet.name)
                )

    @api.constrains("schedule_id", "agreement_id")
    def _check_schedule(self):
        for volet in self:
            if (
                volet.schedule_id
                and volet.schedule_id.agreement_id != volet.agreement_id
            ):
                raise ValidationError(
                    _("%s: the schedule belongs to another agreement.", volet.name)
                )
            if volet.schedule_id and volet.schedule_id.content != "scope":
                raise ValidationError(
                    _(
                        "%s: only a schedule of scope lines prints scope lines.",
                        volet.name,
                    )
                )

    def _printed_hours_high(self):
        """The high estimate, for the kinds that use one."""
        self.ensure_one()
        return self.hours_high if self.kind in ("capped", "hourly") else 0.0

    def _share_percent_label(self):
        """« 10 % » or « 12,5 % », the same in the clauses and the schedule."""
        self.ensure_one()
        if not self.share_percent:
            return ""
        env = self.with_context(lang=self.agreement_id.lang).env
        digits = 0 if float(self.share_percent).is_integer() else 2
        return formatLang(env, self.share_percent, digits=digits) + "\u00a0%"

    def _billing_label(self):
        """How the schedule describes the billing of the line."""
        self.ensure_one()
        if self.kind == "revenue_share":
            env = self.with_context(lang=self.agreement_id.lang).env
            parts = []
            if self.share_percent:
                parts.append(
                    env._("%(share)s of net sales", share=self._share_percent_label())
                )
            if self.share_months:
                parts.append(env._("for %(months)s months", months=self.share_months))
            return ", ".join(parts)
        return dict(self._fields["kind"]._description_selection(self.env))[self.kind]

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
