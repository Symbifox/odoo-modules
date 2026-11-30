from odoo import _, api, fields, models
from odoo.addons.project.models.project_task import CLOSED_STATES
from odoo.osv import expression

# Tasks are a Project object: a salesperson who is not a project user cannot
# read project.task. Every field below that reads tasks is restricted to the
# project group; the web client drops it from the views of everyone else.
PROJECT_GROUP = "project.group_project_user"


class CrmLead(models.Model):
    _inherit = "crm.lead"

    task_ids = fields.One2many(
        "project.task", "opportunity_id", string="Tasks", groups=PROJECT_GROUP,
    )
    bf_open_task_count = fields.Integer(
        string="Open tasks",
        compute="_compute_bf_task_follow_up",
        groups=PROJECT_GROUP,
    )
    bf_next_task_deadline = fields.Date(
        string="Next task deadline",
        compute="_compute_bf_task_follow_up",
        groups=PROJECT_GROUP,
        help="The earliest deadline among the open tasks of this opportunity, "
             "whatever their project.",
    )
    bf_next_task_overdue = fields.Boolean(
        string="Next task deadline is past",
        compute="_compute_bf_task_follow_up",
        groups=PROJECT_GROUP,
    )
    bf_no_next_action = fields.Boolean(
        string="No next action",
        compute="_compute_bf_task_follow_up",
        search="_search_bf_no_next_action",
        groups=PROJECT_GROUP,
        help="An open opportunity with neither an activity nor an open task that has a deadline.",
    )

    def _bf_open_task_domain(self, lead_ids):
        return [("opportunity_id", "in", lead_ids), ("state", "not in", list(CLOSED_STATES))]

    @api.depends("task_ids.state", "task_ids.date_deadline", "activity_ids", "stage_id.is_won", "type")
    @api.depends_context("tz", "uid")
    def _compute_bf_task_follow_up(self):
        # depends_context: the deadline is read in the user's time zone and the
        # tasks counted are those the user can see; without it, the cache would
        # serve the first reader's answer to the next one.
        # _origin: while a saved opportunity is being edited (a stage changed in
        # the form), the compute runs on a NewId; read the tasks of the record
        # it stands for, or the button would show 0 until saved.
        lead_ids = [lead._origin.id for lead in self if lead._origin.id]
        counts, deadlines = {}, {}
        if lead_ids:
            groups = self.env["project.task"]._read_group(
                self._bf_open_task_domain(lead_ids),
                ["opportunity_id"],
                ["__count", "date_deadline:min"],
            )
            for lead, count, deadline in groups:
                counts[lead.id] = count
                if deadline:
                    deadlines[lead.id] = fields.Datetime.context_timestamp(self, deadline).date()
        today = fields.Date.context_today(self)
        for lead in self:
            deadline = deadlines.get(lead._origin.id) if lead._origin.id else False
            lead.bf_open_task_count = counts.get(lead._origin.id, 0) if lead._origin.id else 0
            lead.bf_next_task_deadline = deadline or False
            lead.bf_next_task_overdue = bool(deadline and deadline < today)
            lead.bf_no_next_action = (
                lead._bf_is_open_opportunity() and not lead.activity_ids and not deadline
            )

    def _bf_is_open_opportunity(self):
        self.ensure_one()
        return self.active and self.type == "opportunity" and not self.stage_id.is_won

    def _search_bf_no_next_action(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise NotImplementedError(_("Unsupported search on %s.", "bf_no_next_action"))
        groups = self.env["project.task"]._read_group(
            [
                ("opportunity_id", "!=", False),
                ("state", "not in", list(CLOSED_STATES)),
                ("date_deadline", "!=", False),
            ],
            ["opportunity_id"],
        )
        followed = [lead.id for (lead,) in groups]
        # active is named so that the filter keeps meaning "open" when it is
        # combined with the Lost filter, which shows archived opportunities.
        domain = [
            ("active", "=", True),
            ("type", "=", "opportunity"),
            "|", ("stage_id", "=", False), ("stage_id.is_won", "=", False),
            ("activity_ids", "=", False),
            ("id", "not in", followed),
        ]
        if (operator == "=") == value:
            return domain
        return ["!"] + expression.normalize_domain(domain)

    def _merge_dependences(self, opportunities):
        """Merging opportunities deletes the absorbed ones, and the tasks linked
        to them would silently lose their link (ondelete set null): move them to
        the opportunity that is kept, like Odoo moves messages and activities."""
        result = super()._merge_dependences(opportunities)
        tasks = self.env["project.task"].sudo().with_context(active_test=False).search(
            [("opportunity_id", "in", opportunities.ids)]
        )
        if tasks:
            tasks.write({"opportunity_id": self.id})
        return result

    def action_view_bf_tasks(self):
        """Open the tasks of this opportunity, the open ones first, with the
        opportunity filled in for a new task."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tasks"),
            "res_model": "project.task",
            "view_mode": "list,kanban,form",
            "views": [(False, "list"), (False, "kanban"), (False, "form")],
            "domain": [("opportunity_id", "=", self.id)],
            "context": {
                "default_opportunity_id": self.id,
                "search_default_open_tasks": 1,
            },
        }
