# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo import _, fields, models
from odoo.exceptions import UserError


class CalendarEventType(models.Model):
    _inherit = "calendar.event.type"

    bf_is_leave = fields.Boolean(
        string="Time off",
        help="An event with this tag is time off for its organizer: their out-of-office reply, "
             "declined invitations and absence status follow it, and their booking pages say "
             "they are away.")

    def _bf_events(self):
        return self.env["calendar.event"].sudo().with_context(active_test=False).search(
            [("categ_ids", "in", self.ids)])

    def write(self, vals):
        # 🔴 Ticking or unticking the box on a tag already in use would turn its
        # events into time off (or back) behind their organizers' backs, and the
        # recomputation stamps their write_date (every CalDAV etag moved with no
        # journal entry). A new tag does it cleanly.
        if "bf_is_leave" in vals:
            changed = self.filtered(lambda t: t.bf_is_leave != bool(vals["bf_is_leave"]))
            if changed and changed._bf_events():
                raise UserError(_(
                    "Events already carry this tag: make a new tag rather than turning this "
                    "one into time off, or back."))
        return super().write(vals)

    def unlink(self):
        events = self.filtered("bf_is_leave")._bf_events()
        result = super().unlink()
        # Their time off ends with the tag: absences and replies switched off.
        events.exists().with_env(self.env)._bf_leave_sync()
        return result
