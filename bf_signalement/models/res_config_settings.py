# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_signalement_recours_email = fields.Char(
        related="company_id.bf_signalement_recours_email", readonly=False)
    bf_signalement_reception_ids = fields.Many2many(
        related="company_id.bf_signalement_reception_ids", readonly=False)
    bf_signalement_politique_url = fields.Char(
        related="company_id.bf_signalement_politique_url", readonly=False)
