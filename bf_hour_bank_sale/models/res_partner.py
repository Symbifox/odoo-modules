from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Qui fait les devis voit et tient le taux, comme qui facture.
    bf_hourly_rate = fields.Float(
        groups='account.group_account_invoice,project.group_project_manager,'
               'sales_team.group_sale_salesman',
    )
