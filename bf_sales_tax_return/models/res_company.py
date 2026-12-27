from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# The four tax roles a return reads, in the order of the settings screen.
TAX_ROLES = (
    "tax_return_gst_sale_tax_ids",
    "tax_return_qst_sale_tax_ids",
    "tax_return_gst_purchase_tax_ids",
    "tax_return_qst_purchase_tax_ids",
)

# What `action_tax_return_suggest` looks for: (role, use, rates). GST 5% and
# HST 13%, 14% or 15% make lines 103 and 106; QST 9.975% lines 203 and 206.
# With an HST tax in the role the rates differ, and the GST ratio check is
# left out (see `_single_rate`).
GST_HST_RATES = (5.0, 13.0, 14.0, 15.0)
SUGGESTIONS = (
    ("tax_return_gst_sale_tax_ids", "sale", GST_HST_RATES),
    ("tax_return_qst_sale_tax_ids", "sale", (9.975,)),
    ("tax_return_gst_purchase_tax_ids", "purchase", GST_HST_RATES),
    ("tax_return_qst_purchase_tax_ids", "purchase", (9.975,)),
)

_TAX_DOMAIN = "[('company_id', '=', id), ('amount_type', '!=', 'group')]"


class ResCompany(models.Model):
    _inherit = "res.company"

    # Group taxes ("14.975% GST+QST") are refused: the tax entries of an
    # invoice land on their children, never on the group itself.
    tax_return_gst_sale_tax_ids = fields.Many2many(
        "account.tax", "bf_tax_return_company_gst_sale_rel", "company_id", "tax_id",
        string="GST/HST on sales", domain=_TAX_DOMAIN,
        help="Taxes whose entries make line 103. Pick the individual taxes, "
             "not a group such as GST+QST.")
    tax_return_qst_sale_tax_ids = fields.Many2many(
        "account.tax", "bf_tax_return_company_qst_sale_rel", "company_id", "tax_id",
        string="QST on sales", domain=_TAX_DOMAIN,
        help="Taxes whose entries make line 203.")
    tax_return_gst_purchase_tax_ids = fields.Many2many(
        "account.tax", "bf_tax_return_company_gst_purchase_rel", "company_id", "tax_id",
        string="GST/HST on purchases (ITCs)", domain=_TAX_DOMAIN,
        help="Taxes whose entries make line 106.")
    tax_return_qst_purchase_tax_ids = fields.Many2many(
        "account.tax", "bf_tax_return_company_qst_purchase_rel", "company_id", "tax_id",
        string="QST on purchases (ITRs)", domain=_TAX_DOMAIN,
        help="Taxes whose entries make line 206.")
    tax_return_exempt_tax_ids = fields.Many2many(
        "account.tax", "bf_tax_return_company_exempt_rel", "company_id", "tax_id",
        string="Exempt or zero-rated sales taxes",
        domain="[('company_id', '=', id), ('type_tax_use', '=', 'sale')]",
        help="Sales lines bearing one of these taxes go to line 91 instead of "
             "line 90. Leave empty if you have no exempt or zero-rated supplies: "
             "a sale whose tax was forgotten stays a taxable supply.")
    tax_return_gst_number = fields.Char("GST/HST registration number")
    tax_return_qst_number = fields.Char("QST registration number")
    tax_return_folder = fields.Char(
        "Filing folder",
        help="Where the reports and confirmations are filed, for instance a "
             "Nextcloud path. Shown on each return.")

    @api.constrains(*TAX_ROLES, "tax_return_exempt_tax_ids")
    def _check_tax_return_taxes(self):
        for company in self:
            taxes = company.tax_return_exempt_tax_ids
            for role in TAX_ROLES:
                taxes |= company[role]
            if any(t.company_id != company for t in taxes):
                raise ValidationError(_(
                    "The taxes of a tax return must belong to the company %s.",
                    company.name))
            if any(t.amount_type == "group" for t in taxes - company.tax_return_exempt_tax_ids):
                raise ValidationError(_(
                    "Pick the individual taxes, not a group: the tax entries "
                    "of an invoice land on the taxes of the group."))

    def _tax_return_taxes(self):
        """The four roles as recordsets. Refuses when no sales tax is set."""
        self.ensure_one()
        if not (self.tax_return_gst_sale_tax_ids or self.tax_return_qst_sale_tax_ids):
            raise UserError(_(
                "No GST or QST is set for the tax return of %s. Set them in "
                "Invoicing > Configuration > Settings, under Taxes.", self.name))
        # An archived tax keeps its entries: a change of rate must not take
        # them out of the period, nor make every filed period look changed.
        company = self.with_context(active_test=False)
        return {role: company[role] for role in TAX_ROLES}

    def _tax_return_suggestions(self):
        """{role: taxes} found by use and rate among the company's taxes."""
        self.ensure_one()
        Tax = self.env["account.tax"].with_context(active_test=True)
        found = {}
        for role, use, rates in SUGGESTIONS:
            found[role] = Tax.search([
                ("company_id", "=", self.id),
                ("type_tax_use", "=", use),
                ("amount_type", "=", "percent"),
                ("amount", "in", rates),
            ])
        return found
