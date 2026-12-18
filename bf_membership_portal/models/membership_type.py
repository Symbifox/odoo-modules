from odoo import fields, models


class MembershipType(models.Model):
    _inherit = "bf.membership.type"

    public_signup = fields.Boolean(
        string="Online signup", tracking=True,
        help="The category appears on the public membership form. Off by "
             "default: the organization chooses which categories are open "
             "to the public.",
    )
