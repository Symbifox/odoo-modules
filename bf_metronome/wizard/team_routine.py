# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A team's routine, set up by an administrator.

The only door in "everyone sets up their own routines": an administrator applies
a preset to the members of a group. Each member receives their OWN routine,
marked with who set it up; they see it in My routines, change it or archive it
like any other. Applying again never recreates a routine someone archived.
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.routine import WEEKDAYS

DAY_PRESETS = ("no_meeting_day", "weekly_review")


class MetronomeTeamRoutine(models.TransientModel):
    _name = "bf.metronome.team.routine"
    _description = "Metronome: set up a routine for a team"

    group_id = fields.Many2one(
        "res.groups", string="Team", required=True,
        help="Every active internal member of this group receives the routine.")
    preset = fields.Selection([
        ("no_meeting_day", "No-meeting day"),
        ("protected_morning", "Protected morning"),
        ("daily_focus", "Daily focus"),
        ("weekly_review", "Weekly review"),
    ], default="no_meeting_day", required=True)
    weekday = fields.Selection([
        ("mon", "Monday"), ("tue", "Tuesday"), ("wed", "Wednesday"),
        ("thu", "Thursday"), ("fri", "Friday"),
    ], string="Day", default="wed")
    tz_mode = fields.Selection([
        ("organization", "The organization's time zone"),
        ("person", "Each person's time zone"),
    ], string="Time zone", default="organization", required=True)
    member_count = fields.Integer(string="Members", compute="_compute_members")
    already_count = fields.Integer(string="Already set up", compute="_compute_members")

    @api.onchange("preset")
    def _onchange_preset(self):
        if self.preset == "weekly_review":
            self.weekday = "fri"
        elif self.preset == "no_meeting_day":
            self.weekday = "wed"

    def _bf_members(self):
        self.ensure_one()
        return self.group_id.sudo().users.filtered(lambda u: u.active and not u.share)

    def _bf_existing(self, users):
        """Routines this preset already gave, archived ones included: archiving (or deleting,
        which archives a team routine) is a choice. Recognized by their team key, which
        neither a change of preset nor the departure of the administrator alters."""
        return self.env["bf.metronome.routine"].sudo().with_context(active_test=False).search([
            ("user_id", "in", users.ids), ("team_key", "=", self.preset)])

    @api.depends("group_id", "preset")
    def _compute_members(self):
        for wizard in self:
            if not wizard.group_id:
                wizard.member_count = wizard.already_count = 0
                continue
            members = wizard._bf_members()
            wizard.member_count = len(members)
            wizard.already_count = len(wizard._bf_existing(members).user_id)

    def action_apply(self):
        self.ensure_one()
        if not self.env.user._is_admin():
            raise AccessError(_("Only an administrator sets up a routine for a team."))
        members = self._bf_members()
        if not members:
            raise UserError(_("This group has no active internal member."))
        done = self._bf_existing(members).user_id
        Routine = self.env["bf.metronome.routine"].sudo()
        created = Routine.browse()
        for user in members - done:
            vals = Routine._bf_preset_values(self.preset)
            if self.preset in DAY_PRESETS and self.weekday:
                vals.update(dict.fromkeys(WEEKDAYS, False))
                vals[self.weekday] = True
            # Named in the person's language: the routine is theirs.
            name = Routine.with_context(lang=user.lang)._bf_preset_values(self.preset).get("name")
            vals.update({
                "name": name or vals.get("name"),
                "preset": self.preset,
                "user_id": user.id,
                "assigned_by_id": self.env.uid,
                "team_key": self.preset,
                "company_id": user.company_id.id,
                "tz_mode": self.tz_mode,
            })
            created |= Routine.create(vals)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Team routine"),
                "message": _("%(created)s routine(s) set up; %(skipped)s person(s) already had one "
                             "(kept as they are, archived or not).",
                             created=len(created), skipped=len(members & done)),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
