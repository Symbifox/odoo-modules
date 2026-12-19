from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfInsuranceClaim(models.Model):
    """A loss reported under a policy. It often names an injured person or a
    third party's property: only the claims group reads it."""

    _name = "bf.insurance.claim"
    _description = "Insurance claim"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_loss desc, id desc"

    name = fields.Char(
        string="Reference",
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: self.env._("New"),
    )
    policy_id = fields.Many2one(
        "bf.insurance.policy",
        required=True,
        index=True,
        ondelete="restrict",
        tracking=True,
        domain="[('state', '!=', 'draft')]",
    )
    company_id = fields.Many2one(
        related="policy_id.company_id", store=True, index=True
    )
    currency_id = fields.Many2one(related="policy_id.currency_id")
    user_id = fields.Many2one(
        "res.users", string="Responsible", default=lambda self: self.env.user
    )
    state = fields.Selection(
        [
            ("draft", "To report"),
            ("reported", "Reported"),
            ("review", "Under review"),
            ("settled", "Settled"),
            ("denied", "Denied"),
            ("withdrawn", "Withdrawn"),
        ],
        default="draft",
        required=True,
        tracking=True,
    )
    date_loss = fields.Date(string="Date of loss", required=True, tracking=True)
    date_reported = fields.Date(string="Reported on", tracking=True)
    insurer_reference = fields.Char(string="Insurer's claim number")
    adjuster_id = fields.Many2one("res.partner", string="Adjuster")
    description = fields.Text()
    amount_claimed = fields.Monetary(currency_field="currency_id", tracking=True)
    deductible_applied = fields.Monetary(
        string="Deductible", currency_field="currency_id"
    )
    amount_paid = fields.Monetary(
        string="Paid by the insurer", currency_field="currency_id", tracking=True
    )

    @api.constrains("company_id", "policy_id")
    def _check_policy_company(self):
        for claim in self:
            if claim.company_id != claim.policy_id.company_id:
                raise ValidationError(
                    self.env._("A claim belongs to the company of its policy.")
                )

    @api.model_create_multi
    def create(self, vals_list):
        seq = self.env["ir.sequence"]
        for vals in vals_list:
            if not vals.get("name") or vals["name"] == self.env._("New"):
                vals["name"] = seq.next_by_code("bf.insurance.claim") or self.env._("New")
        return super().create(vals_list)

    def action_report(self):
        today = fields.Date.context_today(self)
        for claim in self:
            claim.write(
                {"state": "reported", "date_reported": claim.date_reported or today}
            )
        return True

    def action_review(self):
        self.write({"state": "review"})
        return True

    def action_settle(self):
        self.write({"state": "settled"})
        return True

    def action_deny(self):
        self.write({"state": "denied"})
        return True

    def action_withdraw(self):
        self.write({"state": "withdrawn"})
        return True
