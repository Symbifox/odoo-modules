from odoo import api, models


class GamificationBadge(models.Model):
    _inherit = 'bf.gamification.badge'

    @api.model
    def _bf_allowed_condition_models(self):
        return super()._bf_allowed_condition_models() | {'helpdesk.ticket'}
