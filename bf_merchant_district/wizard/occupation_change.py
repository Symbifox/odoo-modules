from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class MerchantOccupationChange(models.TransientModel):
    """A new occupant moves in: the previous occupation ends the day before.

    The new occupant takes over the rights and duties of the previous one (Cities and
    Towns Act, s. 458.30). Doing it in one step keeps the register without a gap and
    without an overlap, which two separate edits would not guarantee.
    """

    _name = "bf.merchant.occupation.change"
    _description = "Change of occupant"
    _check_company_auto = True

    premises_id = fields.Many2one("bf.merchant.premises", string="Premises unit", required=True,
                                  readonly=True)
    company_id = fields.Many2one(related="premises_id.company_id")
    previous_id = fields.Many2one("bf.merchant.occupation", string="Previous occupation",
                                  compute="_compute_previous")
    date_start = fields.Date(string="Moves in on", required=True,
                             default=fields.Date.context_today)
    vacant_only = fields.Boolean(
        string="The premises becomes vacant",
        help="The occupant leaves and nobody moves in: the occupation ends the day before "
             "this date.")
    partner_id = fields.Many2one("res.partner", string="New business", check_company=True)
    trade_name = fields.Char()
    category_id = fields.Many2one("bf.merchant.category", string="Commercial category")

    @api.depends("premises_id", "date_start")
    def _compute_previous(self):
        for change in self:
            previous = self.env["bf.merchant.occupation"].search([
                ("premises_id", "=", change.premises_id.id),
                ("date_start", "<", change.date_start or fields.Date.context_today(self)),
                "|", ("date_end", "=", False),
                ("date_end", ">=", change.date_start or fields.Date.context_today(self)),
            ], limit=1)
            change.previous_id = previous

    def action_apply(self):
        self.ensure_one()
        if not self.vacant_only and not self.partner_id:
            raise UserError(self.env._("Name the business that moves in."))
        later = self.env["bf.merchant.occupation"].search([
            ("premises_id", "=", self.premises_id.id),
            ("date_start", ">=", self.date_start)], limit=1)
        if later:
            raise UserError(self.env._(
                "%(premises)s already has an occupation from %(start)s: %(name)s. Correct "
                "it on the occupation itself.", premises=self.premises_id.display_name,
                start=later.date_start, name=later.display_name))
        if self.vacant_only and not self.previous_id:
            raise UserError(self.env._(
                "%(premises)s has no occupation running on %(day)s: there is nobody to "
                "move out.", premises=self.premises_id.display_name, day=self.date_start))
        if self.previous_id:
            self.previous_id.date_end = self.date_start - timedelta(days=1)
        if self.vacant_only:
            return {"type": "ir.actions.act_window_close"}
        occupation = self.env["bf.merchant.occupation"].create({
            "premises_id": self.premises_id.id,
            "partner_id": self.partner_id.id,
            "trade_name": self.trade_name,
            "category_id": self.category_id.id,
            "date_start": self.date_start,
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.merchant.occupation",
            "res_id": occupation.id,
            "view_mode": "form",
            "target": "current",
        }
