# -*- coding: utf-8 -*-
"""Le plancher voyage avec la récurrence (1.0.4).

🔴 Relecture adverse du 2026-11-26 : l'occurrence suivante naît d'un `copy()` et
héritait du plancher de l'an passé. T2 2027, due le 2027-11-30, portait « Au plus
tôt le 2026-11-30 », et la règle la ramenait un an plus tôt. Le plancher est donc
REPORTÉ du même intervalle que l'échéance, comme elle.
"""
from odoo import api, models


class ProjectTaskRecurrence(models.Model):
    _inherit = "project.task.recurrence"

    @api.model
    def _get_recurring_fields_to_postpone(self):
        return super()._get_recurring_fields_to_postpone() + ["bf_schedule_floor"]
