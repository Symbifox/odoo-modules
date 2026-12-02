# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from datetime import timedelta

from odoo import _, api, fields, models

FOCUS_FIELDS = ["bf_metronome_dnd_pomodoro", "bf_metronome_dnd_blocks"]


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_metronome_dnd_pomodoro = fields.Boolean(
        string="Do not disturb during a focus Pomodoro", default=True,
        help="On-screen notices (new email, calendar reminder) are held while a focus "
             "Pomodoro runs, and summed up at its end. Only if Do not disturb is turned "
             "on for the organization.")
    bf_metronome_dnd_blocks = fields.Boolean(
        string="Do not disturb during my Focus blocks",
        help="The same during your Focus blocks, until 15 minutes before their end so the "
             "reminder of the meeting that follows comes through. A reminder set earlier "
             "than that is held and named in the summary.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + FOCUS_FIELDS

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + FOCUS_FIELDS

    def write(self, vals):
        """Turning a focus preference on or off switches the mode at once, like the
        other settings of Do not disturb."""
        if not any(f in vals for f in FOCUS_FIELDS):
            return super().write(vals)
        result = super().write(vals)
        for user in self:
            self.env["bf.dnd"]._bf_metronome_sync(user)
        return result

    def _compute_bf_dnd_now(self):
        super()._compute_bf_dnd_now()
        for user in self:
            if user.bf_dnd_active and not user.bf_dnd_reason:
                user.bf_dnd_reason = _("concentration")

    @api.model
    def bf_dnd_state(self):
        result = super().bf_dnd_state()
        if result.get("active") and not result.get("reason"):
            result["reason"] = _("concentration")
        return result

    def action_bf_dnd_off(self):
        """Turning the mode off during focus works like during a meeting: an hour
        of "disturb me anyway", or the mode would come back at the next minute."""
        self.ensure_one()
        state = self.env["bf.dnd"]._state_for(self)
        if state["active"] and state["reason"] == "focus":
            self._bf_dnd_set({
                "bf_dnd_manual_until": False,
                "bf_dnd_manual_forever": False,
                "bf_dnd_manual_off_until": fields.Datetime.now() + timedelta(hours=1),
            })
            return True
        return super().action_bf_dnd_off()
