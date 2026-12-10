from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    bf_doc_protect_new_projects = fields.Boolean(
        string="Protect the documents of new projects",
        help="New projects start with document protection turned on, and a "
        "random password.",
    )
