from odoo import fields, models


class AssemblyVoter(models.Model):
    _inherit = "bf.membership.assembly.voter"

    premises_id = fields.Many2one(related="membership_id.premises_id",
                                  string="Premises unit")
    city_list_id = fields.Many2one(related="membership_id.city_list_id",
                                   string="Paid on the list")
