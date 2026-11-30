from collections import defaultdict

from odoo import api, fields, models

# Opportunities are a CRM object: a project user who is not a salesperson
# cannot read crm.lead, and a many2one shown to them would make the task form
# raise an AccessError on opening. The field is therefore restricted to the
# sales group; the web client drops it from the views of everyone else.
SALES_GROUP = "sales_team.group_sale_salesman"


class ProjectTask(models.Model):
    _inherit = "project.task"

    opportunity_id = fields.Many2one(
        "crm.lead",
        string="Opportunity",
        index="btree_not_null",
        tracking=True,
        # Not copied by the ORM: copy_data reads every copied field with the
        # user's rights, and a project user without sales rights would get an
        # AccessError on any duplicate (task, project, project template). The
        # link is carried over in copy(), through sudo.
        copy=False,
        groups=SALES_GROUP,
        domain="[('type', '=', 'opportunity'), ('partner_id', 'child_of', bf_opportunity_partner_id)]"
               " if bf_opportunity_partner_id else [('type', '=', 'opportunity')]",
        help="The CRM opportunity this task follows up. A task created with a customer "
             "whose company has exactly one open opportunity is linked to it on its own, "
             "when the task's project has no customer of its own.",
    )
    bf_opportunity_partner_id = fields.Many2one(
        "res.partner",
        string="Company of the customer",
        compute="_compute_bf_opportunity_partner_id",
        groups=SALES_GROUP,
        help="Technical: the company of the task's customer, which narrows the "
             "opportunities offered.",
    )

    @api.depends("partner_id.commercial_partner_id")
    def _compute_bf_opportunity_partner_id(self):
        for task in self:
            task.bf_opportunity_partner_id = task.partner_id.commercial_partner_id

    @api.onchange("opportunity_id")
    def _onchange_opportunity_id(self):
        if self.opportunity_id.partner_id and not self.partner_id:
            self.partner_id = self.opportunity_id.partner_id

    @api.model_create_multi
    def create(self, vals_list):
        tasks = super().create(vals_list)
        # After the create, not in vals: the opportunity may come from a
        # default (the Tasks button passes default_opportunity_id), and a
        # customer the task took from its project must be kept.
        for task in tasks.sudo():
            if task.opportunity_id.partner_id and not task.partner_id:
                task.partner_id = task.opportunity_id.partner_id
        # An empty opportunity in vals is not a choice: the web client sends
        # every field of the form, so it sends opportunity_id=False on every
        # task created on screen.
        if not self.env.context.get("bf_crm_project_no_autolink"):
            tasks._bf_link_single_open_opportunity()
        return tasks

    def copy(self, default=None):
        """A copy reproduces its source, link or no link: the rule never runs on
        a copy (a link removed by hand stays removed), and each copied task,
        subtasks included, gets its source's opportunity back through sudo.

        Subtasks are copied by copy_data (Command.create), not through copy():
        Odoo's own _create_task_mapping pairs every source with its copy.
        """
        quiet = self.with_context(bf_crm_project_no_autolink=True)
        copies = super(ProjectTask, quiet).copy(default=default).with_env(self.env)
        named = bool(default) and "opportunity_id" in default
        sources = self.sudo().with_context(active_test=False)
        mapping, _dependencies = sources._create_task_mapping(copies.sudo().with_context(active_test=False))
        top_level = set(self.ids)
        for source_id, copied in mapping.items():
            if named and source_id in top_level:
                continue  # the caller chose this copy's opportunity
            source = sources.browse(source_id)
            if copied.opportunity_id != source.opportunity_id:
                copied.opportunity_id = source.opportunity_id
        return copies

    def write(self, vals):
        if not vals.get("opportunity_id") or "partner_id" in vals:
            return super().write(vals)
        partner = self.env["crm.lead"].sudo().browse(vals["opportunity_id"]).partner_id
        without_customer = self.filtered(lambda task: not task.partner_id)
        result = super().write(vals)
        if partner and without_customer:
            without_customer.write({"partner_id": partner.id})
        return result

    def _bf_link_single_open_opportunity(self):
        """Link each task that has a customer but no opportunity to the one open
        opportunity of the customer's company, when there is exactly one.

        Open = active, an opportunity (not a lead), in a stage that is not won.
        Two open opportunities or more: nothing is guessed. An opportunity of
        another company than the task's is never taken.

        Only tasks of a project that has no customer of its own are linked
        (prospecting, onboarding before the deal is won, internal projects).
        A project with a customer is a mandate for that customer: its tasks are
        the work, not the follow-up of a deal, and linking them would file a
        whole mandate under a side opportunity of the same company. A task
        without a project is left alone.
        """
        tasks = self.sudo().filtered(
            lambda task: task.partner_id
            and not task.opportunity_id
            and task.project_id
            and not task.project_id.partner_id
        )
        if not tasks:
            return
        companies = tasks.partner_id.commercial_partner_id
        # active is written out and active_test forced: copying a project runs
        # with active_test=False, which would otherwise count lost (archived)
        # opportunities as open.
        leads = self.env["crm.lead"].sudo().with_context(active_test=True).search([
            ("active", "=", True),
            ("type", "=", "opportunity"),
            "|", ("stage_id", "=", False), ("stage_id.is_won", "=", False),
            ("partner_id", "child_of", companies.ids),
        ])
        by_company = defaultdict(lambda: self.env["crm.lead"].sudo())
        for lead in leads:
            by_company[lead.partner_id.commercial_partner_id.id] |= lead
        for task in tasks:
            found = by_company.get(task.partner_id.commercial_partner_id.id)
            if not found or len(found) != 1:
                continue
            # Projects without a company give their tasks none: only two
            # companies that are both set and differ rule a link out.
            if found.company_id and task.company_id and found.company_id != task.company_id:
                continue
            task.opportunity_id = found
