from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_doc_protect_new_projects = fields.Boolean(
        related="company_id.bf_doc_protect_new_projects", readonly=False
    )
