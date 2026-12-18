from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    membership_directory = fields.Selection(
        [("closed", "Closed"),
         ("members", "Signed-in members"),
         ("public", "Public")],
        string="Member directory", required=True, default="closed",
        help="Closed by default (Law 25, s. 9.1: the most "
             "privacy-protective settings). When open, it shows only "
             "members in good standing who consented, and only their name "
             "and city.",
    )
