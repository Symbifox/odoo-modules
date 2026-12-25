# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo import api, models


class BfEmailAbsence(models.Model):
    _inherit = "bf.email.absence"

    @api.model
    def _calendar_event_arms(self, user, event, pattern):
        # A time off that holds its absence arms the reply through it: the
        # detection by title must not arm a second one for the same days. One
        # that holds none (timed, someone else's, refused) leaves the detection
        # by title as it was.
        if event.sudo().bf_leave_absence_id.active:
            return False
        return super()._calendar_event_arms(user, event, pattern)
