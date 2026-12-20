from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_sender_display = fields.Selection(
        related="company_id.bf_sender_display", readonly=False)
