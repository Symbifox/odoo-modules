from odoo import fields, models

from .selection import REWRITE_SELECTION


class ResPartner(models.Model):
    _inherit = "res.partner"

    bf_link_rewrite = fields.Selection(
        REWRITE_SELECTION, string="Links in emails sent to this contact", default="default",
        required=True,
        help="Whether links in emails sent to this contact are replaced by tracked short "
             "links (/r/...). Takes precedence over the project and the general setting; a "
             "choice made on the message itself takes precedence over this one. When an "
             "email goes to several contacts, a single \"Never\" wins.")
