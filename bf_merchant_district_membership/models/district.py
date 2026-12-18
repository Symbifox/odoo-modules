from odoo import fields, models
from odoo.exceptions import UserError

from .membership import _OWN, OWN_KEY

# What makes the category of a district a category of establishments: organizations,
# admitted by law, one vote each, over the fiscal year, never renewed nor reminded.
LOCKED = {"member_kind", "admission", "voting", "period_mode", "period_start_month",
          "period_start_day", "duration_months", "grace_days", "renewal_days_before",
          "delegate_count", "company_id"}


class MerchantDistrict(models.Model):
    _inherit = "bf.merchant.district"

    membership_type_id = fields.Many2one(
        "bf.membership.type", string="Membership category", check_company=True,
        domain="[('company_id', '=', company_id)]",
        help="The category of the establishments' memberships: organizations, admitted "
             "by law, one vote each, over the district's fiscal year.")

    def action_create_membership_type(self):
        self.ensure_one()
        if self.membership_type_id:
            raise UserError(self.env._("%(district)s already has its membership category.",
                                       district=self.name))
        self.check_access("write")
        membership_type = self.env["bf.membership.type"].with_context(
                **{OWN_KEY: _OWN}).create({
            "name": self.env._("Establishment of %(district)s", district=self.name),
            "company_id": self.company_id.id,
            "member_kind": "organization",
            "fee": 0.0,
            "period_mode": "fixed",
            "period_start_month": self.fiscal_start_month,
            "period_start_day": self.fiscal_start_day,
            "duration_months": 12,
            "voting": True,
            "delegate_count": 1,
            "admission": "automatic",
            "grace_days": 0,
            "renewal_days_before": 0,
        })
        self.membership_type_id = membership_type
        return True

    def write(self, vals):
        result = super().write(vals)
        if {"fiscal_start_month", "fiscal_start_day"} & set(vals):
            for district in self.filtered("membership_type_id"):
                district.membership_type_id.sudo().with_context(**{OWN_KEY: _OWN}).write({
                    "period_start_month": district.fiscal_start_month,
                    "period_start_day": district.fiscal_start_day})
        return result


class MembershipType(models.Model):
    _inherit = "bf.membership.type"

    district_ids = fields.One2many("bf.merchant.district", "membership_type_id",
                                   string="Merchant districts")

    def write(self, vals):
        if LOCKED & vals.keys() and self.env.context.get(OWN_KEY) is not _OWN \
                and self.sudo().with_context(active_test=False).district_ids:
            raise UserError(self.env._(
                "The category of a merchant district follows the district and the law: "
                "%(fields)s do not change by hand.",
                fields=", ".join(sorted(LOCKED & vals.keys()))))
        return super().write(vals)
