# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class DonationDonation(models.Model):
    """Capture the advantage and (for in-kind gifts) the property description
    so the generated tax receipt is CRA-compliant."""

    _inherit = "donation.donation"

    advantage_amount = fields.Monetary(
        string="Advantage amount",
        currency_field="company_currency_id",
        default=0.0,
        tracking=True,
        help="Value of any advantage the donor received (meal, ticket…). "
             "It is shown on the receipt and reduces the eligible amount.",
    )
    advantage_description = fields.Char(string="Advantage description")
    receipt_property_description = fields.Text(
        string="Property description (gift in kind)",
        help="Description of the donated property, shown on the receipt "
             "for gifts in kind.",
    )

    @api.constrains("advantage_amount", "tax_receipt_total")
    def _check_advantage_not_exceeding(self):
        for donation in self:
            if (
                donation.advantage_amount
                and donation.tax_receipt_total
                and donation.advantage_amount > donation.tax_receipt_total
            ):
                raise ValidationError(
                    _(
                        "The value of the advantage (%(adv)s) cannot "
                        "exceed the eligible amount of the donation "
                        "(%(elig)s).",
                        adv=donation.advantage_amount,
                        elig=donation.tax_receipt_total,
                    )
                )

    def _prepare_each_tax_receipt(self):
        vals = super()._prepare_each_tax_receipt()
        in_kind = bool(self.line_ids) and all(self.line_ids.mapped("in_kind"))
        vals.update(
            {
                "advantage_amount": self.advantage_amount,
                "advantage_description": self.advantage_description,
                "in_kind": in_kind,
                "property_description": self.receipt_property_description,
            }
        )
        if in_kind:
            vals["fmv"] = self.tax_receipt_total
        return vals
