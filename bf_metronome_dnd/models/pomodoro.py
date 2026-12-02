# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo import api, models


class MetronomePomodoro(models.Model):
    _inherit = "bf.metronome.pomodoro"

    @api.model
    def bf_pomodoro_start(self, phase=None, intention=None):
        result = super().bf_pomodoro_start(phase=phase, intention=intention)
        self.env["bf.dnd"]._bf_metronome_sync(self.env.user)
        return result

    @api.model
    def bf_pomodoro_stop(self):
        result = super().bf_pomodoro_stop()
        self.env["bf.dnd"]._bf_metronome_sync(self.env.user)
        return result
