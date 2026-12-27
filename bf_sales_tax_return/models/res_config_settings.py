from odoo import fields, models

# On the settings wizard, `id` is the wizard's: the domains name the company.
_TAX_DOMAIN = "[('company_id', '=', company_id), ('amount_type', '!=', 'group')]"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    tax_return_gst_sale_tax_ids = fields.Many2many(
        related="company_id.tax_return_gst_sale_tax_ids", readonly=False,
        domain=_TAX_DOMAIN)
    tax_return_qst_sale_tax_ids = fields.Many2many(
        related="company_id.tax_return_qst_sale_tax_ids", readonly=False,
        domain=_TAX_DOMAIN)
    tax_return_gst_purchase_tax_ids = fields.Many2many(
        related="company_id.tax_return_gst_purchase_tax_ids", readonly=False,
        domain=_TAX_DOMAIN)
    tax_return_qst_purchase_tax_ids = fields.Many2many(
        related="company_id.tax_return_qst_purchase_tax_ids", readonly=False,
        domain=_TAX_DOMAIN)
    tax_return_exempt_tax_ids = fields.Many2many(
        related="company_id.tax_return_exempt_tax_ids", readonly=False,
        domain="[('company_id', '=', company_id), ('type_tax_use', '=', 'sale')]")
    tax_return_gst_number = fields.Char(
        related="company_id.tax_return_gst_number", readonly=False)
    tax_return_qst_number = fields.Char(
        related="company_id.tax_return_qst_number", readonly=False)
    tax_return_folder = fields.Char(
        related="company_id.tax_return_folder", readonly=False)

    def action_tax_return_suggest(self):
        """Fill the empty tax roles with the company's 5% and 9.975% taxes.

        Written on the company at once (a role already set is left alone),
        then the settings screen reloads to show them.
        """
        self.ensure_one()
        company = self.company_id
        for role, taxes in company._tax_return_suggestions().items():
            if taxes and not company[role]:
                company[role] = taxes
        return {"type": "ir.actions.client", "tag": "reload"}
