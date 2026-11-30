"""Tasks linked to opportunities.

Every record these tests read is created here: nothing is assumed about the
opportunities, stages or tasks already in the database.
"""
from datetime import datetime, time, timedelta

from lxml import etree

from odoo import fields
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestCrmProject(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="UTC", tracking_disable=True))
        cls.company = cls.env.company
        cls.open_stage = cls.env["crm.stage"].create({"name": "BF open", "is_won": False, "sequence": 900})
        cls.won_stage = cls.env["crm.stage"].create({"name": "BF won", "is_won": True, "sequence": 901})
        Partner = cls.env["res.partner"]
        cls.acme = Partner.create({"name": "Acme Test", "is_company": True})
        cls.acme_person = Partner.create({"name": "Alice Acme", "parent_id": cls.acme.id})
        cls.beta = Partner.create({"name": "Beta Test", "is_company": True})
        cls.beta_person = Partner.create({"name": "Bob Beta", "parent_id": cls.beta.id})
        cls.lone = Partner.create({"name": "Lone Test", "is_company": True})
        cls.project_a = cls.env["project.project"].create({"name": "Prospecting Test"})
        cls.project_b = cls.env["project.project"].create({"name": "Onboarding Test"})
        Lead = cls.env["crm.lead"]
        cls.acme_opp = Lead.create({
            "name": "Acme deal", "type": "opportunity",
            "partner_id": cls.acme.id, "stage_id": cls.open_stage.id,
        })
        cls.beta_opp_1 = Lead.create({
            "name": "Beta deal 1", "type": "opportunity",
            "partner_id": cls.beta.id, "stage_id": cls.open_stage.id,
        })
        cls.beta_opp_2 = Lead.create({
            "name": "Beta deal 2", "type": "opportunity",
            "partner_id": cls.beta_person.id, "stage_id": cls.open_stage.id,
        })
        cls.today = fields.Date.context_today(Lead)

    def _task(self, **vals):
        vals.setdefault("name", "Follow-up")
        vals.setdefault("project_id", self.project_a.id)
        return self.env["project.task"].create(vals)

    def _deadline(self, days):
        return datetime.combine(self.today + timedelta(days=days), time(12, 0))

    # ------------------------------------------------------------------
    # The customer follows the opportunity
    # ------------------------------------------------------------------
    def test_create_with_opportunity_copies_its_customer(self):
        task = self._task(opportunity_id=self.acme_opp.id)
        self.assertEqual(task.partner_id, self.acme)

    def test_create_copies_customer_even_in_a_project_with_its_own(self):
        """Odoo 18 does not give a new task its project's customer (measured on
        on Odoo 18): the task has none of its own, so the opportunity's is copied."""
        mandate = self.env["project.project"].create({"name": "Mandate 3 Test", "partner_id": self.lone.id})
        bare = self._task(project_id=mandate.id)
        self.assertFalse(bare.partner_id)
        task = self._task(project_id=mandate.id, opportunity_id=self.acme_opp.id)
        self.assertEqual(task.partner_id, self.acme)

    def test_create_keeps_the_customer_given(self):
        task = self._task(opportunity_id=self.acme_opp.id, partner_id=self.acme_person.id)
        self.assertEqual(task.partner_id, self.acme_person)

    def test_write_opportunity_fills_only_tasks_without_customer(self):
        bare = self._task(name="bare")
        with_customer = self._task(name="with customer", partner_id=self.lone.id)
        (bare | with_customer).write({"opportunity_id": self.acme_opp.id})
        self.assertEqual(bare.partner_id, self.acme)
        self.assertEqual(with_customer.partner_id, self.lone,
                         "a customer already on the task is never replaced")

    def test_onchange_copies_customer_in_the_form(self):
        form = Form(self.env["project.task"].with_context(default_project_id=self.project_b.id))
        form.name = "From the form"
        form.opportunity_id = self.acme_opp
        self.assertEqual(form.partner_id, self.acme)
        task = form.save()
        self.assertEqual(task.opportunity_id, self.acme_opp)
        self.assertEqual(task.partner_id, self.acme)

    def test_opportunity_partner_is_the_company_of_the_customer(self):
        task = self._task(partner_id=self.beta_person.id, opportunity_id=self.beta_opp_1.id)
        self.assertEqual(task.bf_opportunity_partner_id, self.beta)

    # ------------------------------------------------------------------
    # Linking on its own: exactly one open opportunity
    # ------------------------------------------------------------------
    def test_autolink_single_open_opportunity_through_a_contact_person(self):
        task = self._task(partner_id=self.acme_person.id)
        self.assertEqual(task.opportunity_id, self.acme_opp)

    def test_autolink_in_any_project(self):
        task = self._task(partner_id=self.acme.id, project_id=self.project_b.id)
        self.assertEqual(task.opportunity_id, self.acme_opp)

    def test_no_autolink_in_a_project_with_its_own_customer(self):
        mandate = self.env["project.project"].create({"name": "Mandate Test", "partner_id": self.acme.id})
        task = self._task(partner_id=self.acme_person.id, project_id=mandate.id)
        self.assertFalse(task.opportunity_id, "a mandate's tasks are the work, not a deal's follow-up")
        company_customer = self._task(project_id=mandate.id, partner_id=self.acme.id)
        self.assertFalse(company_customer.opportunity_id)

    def test_no_autolink_for_a_task_without_project(self):
        task = self.env["project.task"].create({
            "name": "Private", "partner_id": self.acme.id, "user_ids": [(4, self.env.uid)],
        })
        self.assertFalse(task.project_id)
        self.assertFalse(task.opportunity_id)

    def test_manual_link_in_a_project_with_its_own_customer(self):
        mandate = self.env["project.project"].create({"name": "Mandate 2 Test", "partner_id": self.acme.id})
        task = self._task(project_id=mandate.id, opportunity_id=self.acme_opp.id)
        self.assertEqual(task.opportunity_id, self.acme_opp, "choosing by hand stays possible")

    def test_no_autolink_with_two_open_opportunities(self):
        task = self._task(partner_id=self.beta.id)
        self.assertFalse(task.opportunity_id)

    def test_no_autolink_without_customer(self):
        self.assertFalse(self._task().opportunity_id)

    def test_no_autolink_to_a_won_opportunity(self):
        self.acme_opp.stage_id = self.won_stage
        self.assertFalse(self._task(partner_id=self.acme.id).opportunity_id)

    def test_no_autolink_to_a_lost_opportunity(self):
        self.acme_opp.action_archive()
        self.assertFalse(self._task(partner_id=self.acme.id).opportunity_id)

    def test_no_autolink_to_a_lead(self):
        self.env["crm.lead"].create({"name": "Lone lead", "type": "lead", "partner_id": self.lone.id})
        self.assertFalse(self._task(partner_id=self.lone.id).opportunity_id)

    def test_won_opportunity_does_not_make_the_open_one_ambiguous(self):
        self.env["crm.lead"].create({
            "name": "Acme won", "type": "opportunity",
            "partner_id": self.acme.id, "stage_id": self.won_stage.id,
        })
        self.assertEqual(self._task(partner_id=self.acme.id).opportunity_id, self.acme_opp)

    def test_no_autolink_to_another_company(self):
        other = self.env["res.company"].create({"name": "Other Test"})
        self.env["crm.lead"].create({
            "name": "Lone deal elsewhere", "type": "opportunity", "partner_id": self.lone.id,
            "stage_id": self.open_stage.id, "company_id": other.id, "team_id": False, "user_id": False,
        })
        project = self.env["project.project"].create({"name": "Here Test", "company_id": self.company.id})
        task = self._task(partner_id=self.lone.id, project_id=project.id)
        self.assertEqual(task.company_id, self.company)
        self.assertFalse(task.opportunity_id)

    def test_autolink_when_the_task_has_no_company(self):
        """Projects without a company give their tasks none (most BF projects)."""
        task = self._task(partner_id=self.acme.id)
        self.assertFalse(task.company_id)
        self.assertTrue(self.acme_opp.company_id)
        self.assertEqual(task.opportunity_id, self.acme_opp)

    def test_explicit_opportunity_is_kept(self):
        task = self._task(partner_id=self.beta.id, opportunity_id=self.beta_opp_2.id)
        self.assertEqual(task.opportunity_id, self.beta_opp_2)

    def test_explicit_opportunity_is_kept_when_the_rule_would_pick_another(self):
        """Acme has exactly one OPEN opportunity; a task created on purpose with
        Acme's won opportunity must keep it, not be moved to the open one."""
        won = self.env["crm.lead"].create({
            "name": "Acme won deal", "type": "opportunity",
            "partner_id": self.acme.id, "stage_id": self.won_stage.id,
        })
        task = self._task(partner_id=self.acme.id, opportunity_id=won.id)
        self.assertEqual(task.opportunity_id, won)

    def test_context_switches_autolink_off(self):
        task = self.env["project.task"].with_context(bf_crm_project_no_autolink=True).create({
            "name": "No guess", "project_id": self.project_a.id, "partner_id": self.acme.id,
        })
        self.assertFalse(task.opportunity_id)

    def test_autolink_only_on_create(self):
        task = self._task()
        task.partner_id = self.acme
        self.assertFalse(task.opportunity_id, "the rule runs when a task is created, not later")

    def test_autolink_batch_create(self):
        tasks = self.env["project.task"].create([
            {"name": "a", "project_id": self.project_a.id, "partner_id": self.acme.id},
            {"name": "b", "project_id": self.project_a.id, "partner_id": self.beta.id},
            {"name": "c", "project_id": self.project_b.id, "partner_id": self.acme_person.id},
        ])
        self.assertEqual(tasks.mapped("opportunity_id"), self.acme_opp)
        self.assertFalse(tasks[1].opportunity_id)
        self.assertEqual(tasks[2].opportunity_id, self.acme_opp)

    # ------------------------------------------------------------------
    # What the opportunity shows
    # ------------------------------------------------------------------
    def test_counts_and_next_deadline_across_projects(self):
        self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(10))
        self._task(opportunity_id=self.acme_opp.id, project_id=self.project_b.id,
                   date_deadline=self._deadline(4))
        self._task(opportunity_id=self.acme_opp.id)
        done = self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(1))
        done.state = "1_done"
        canceled = self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(2))
        canceled.state = "1_canceled"
        self.acme_opp.invalidate_recordset()
        self.assertEqual(self.acme_opp.bf_open_task_count, 3)
        self.assertEqual(self.acme_opp.bf_next_task_deadline, self.today + timedelta(days=4))
        self.assertFalse(self.acme_opp.bf_next_task_overdue)

    def test_waiting_task_is_open(self):
        task = self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(3))
        task.state = "04_waiting_normal"
        self.acme_opp.invalidate_recordset()
        self.assertEqual(self.acme_opp.bf_open_task_count, 1)
        self.assertEqual(self.acme_opp.bf_next_task_deadline, self.today + timedelta(days=3))

    def test_overdue_and_today(self):
        self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(0))
        self.acme_opp.invalidate_recordset()
        self.assertFalse(self.acme_opp.bf_next_task_overdue, "due today is not past")
        self._task(opportunity_id=self.acme_opp.id, date_deadline=self._deadline(-2))
        self.acme_opp.invalidate_recordset()
        self.assertEqual(self.acme_opp.bf_next_task_deadline, self.today - timedelta(days=2))
        self.assertTrue(self.acme_opp.bf_next_task_overdue)

    def test_nothing_shown_without_tasks(self):
        self.assertEqual(self.lone_opp().bf_open_task_count, 0)
        self.assertFalse(self.lone_opp().bf_next_task_deadline)

    def lone_opp(self):
        if not hasattr(self, "_lone_opp"):
            self._lone_opp = self.env["crm.lead"].create({
                "name": "Lone deal", "type": "opportunity",
                "partner_id": self.lone.id, "stage_id": self.open_stage.id,
            })
        return self._lone_opp

    # ------------------------------------------------------------------
    # "No next action"
    # ------------------------------------------------------------------
    def _no_next_action(self):
        leads = self.acme_opp | self.beta_opp_1 | self.beta_opp_2 | self.lone_opp()
        found = self.env["crm.lead"].search([("bf_no_next_action", "=", True), ("id", "in", leads.ids)])
        leads.invalidate_recordset()
        computed = leads.filtered("bf_no_next_action")
        self.assertEqual(found, computed, "the filter and the computed field must agree")
        return found

    def test_no_next_action_reading(self):
        # acme: an open task with a deadline, in another project
        self._task(opportunity_id=self.acme_opp.id, project_id=self.project_b.id,
                   date_deadline=self._deadline(20))
        # beta 1: an activity only
        self.beta_opp_1.activity_schedule("mail.mail_activity_data_todo", summary="Call")
        # beta 2: an open task WITHOUT deadline, and a done task with one
        self._task(opportunity_id=self.beta_opp_2.id, partner_id=self.beta.id)
        done = self._task(opportunity_id=self.beta_opp_2.id, date_deadline=self._deadline(5))
        done.state = "1_done"
        # lone: nothing at all
        self.assertEqual(self._no_next_action(), self.beta_opp_2 | self.lone_opp())

    def test_overdue_task_still_counts_as_next_action(self):
        self._task(opportunity_id=self.lone_opp().id, date_deadline=self._deadline(-30))
        self.assertNotIn(self.lone_opp(), self._no_next_action())

    def test_won_and_lost_have_no_next_action_flag(self):
        self.acme_opp.stage_id = self.won_stage
        self.beta_opp_1.action_archive()
        found = self._no_next_action()
        self.assertNotIn(self.acme_opp, found)
        self.assertNotIn(self.beta_opp_1, found)
        lost = self.env["crm.lead"].with_context(active_test=False).search([
            ("bf_no_next_action", "=", True), ("id", "=", self.beta_opp_1.id),
        ])
        self.assertFalse(lost, "with the Lost filter, an archived opportunity is not 'open'")

    def test_leads_are_not_flagged(self):
        lead = self.env["crm.lead"].create({"name": "Raw lead", "type": "lead", "partner_id": self.lone.id})
        self.assertFalse(lead.bf_no_next_action)
        self.assertFalse(self.env["crm.lead"].search([("bf_no_next_action", "=", True), ("id", "=", lead.id)]))

    def test_negated_search_is_the_complement(self):
        self.beta_opp_1.activity_schedule("mail.mail_activity_data_todo", summary="Call")
        leads = self.acme_opp | self.beta_opp_1 | self.beta_opp_2
        yes = self.env["crm.lead"].search([("bf_no_next_action", "=", True), ("id", "in", leads.ids)])
        no = self.env["crm.lead"].search([("bf_no_next_action", "!=", True), ("id", "in", leads.ids)])
        also_no = self.env["crm.lead"].search([("bf_no_next_action", "=", False), ("id", "in", leads.ids)])
        self.assertEqual(yes, self.acme_opp | self.beta_opp_2)
        self.assertEqual(no, self.beta_opp_1)
        self.assertEqual(also_no, no)

    def test_filter_is_in_its_own_group_of_the_pipeline_search(self):
        arch = self.env["crm.lead"].get_views([(False, "search")])["views"]["search"]["arch"]
        self.assertIn('name="bf_no_next_action"', arch)
        root = etree.fromstring(arch)
        node = root.xpath("//filter[@name='bf_no_next_action']")[0]
        self.assertEqual(node.getprevious().tag, "separator", "a separator must open its group")
        self.assertEqual(node.getnext().tag, "separator", "a separator must close its group")

    # ------------------------------------------------------------------
    # The Tasks button
    # ------------------------------------------------------------------
    def test_tasks_button_action(self):
        action = self.acme_opp.action_view_bf_tasks()
        self.assertEqual(action["res_model"], "project.task")
        self.assertEqual(action["domain"], [("opportunity_id", "=", self.acme_opp.id)])
        self.assertEqual(action["context"]["default_opportunity_id"], self.acme_opp.id)
        self.assertNotIn("default_partner_id", action["context"],
                         "a default_partner_id would leak into every record created in the call")
        task = self.env["project.task"].with_context(
            **action["context"], default_project_id=self.project_a.id,
        ).create({"name": "From the button"})
        self.assertEqual(task.opportunity_id, self.acme_opp)
        self.assertEqual(task.partner_id, self.acme)

    # ------------------------------------------------------------------
    # Access: each side opens without the other's rights
    # ------------------------------------------------------------------
    def test_project_user_without_sales_opens_a_linked_task(self):
        user = new_test_user(self.env, login="crm_link_project", groups="base.group_user,project.group_project_user")
        task = self._task(opportunity_id=self.acme_opp.id, user_ids=[(4, user.id)])
        Task = self.env["project.task"].with_user(user)
        views = Task.get_views([(False, "form"), (False, "list")])
        self.assertNotIn("opportunity_id", views["views"]["form"]["arch"])
        spec = {name: {} for name in views["models"]["project.task"]["fields"]
                if name in ("name", "partner_id", "project_id")}
        Task.browse(task.id).web_read(spec)
        new = Task.create({"name": "Created by a project user", "project_id": self.project_a.id,
                           "partner_id": self.acme.id})
        self.assertEqual(new.sudo().opportunity_id, self.acme_opp,
                         "the rule links even when the creator cannot see opportunities")

    def test_salesman_without_project_opens_the_opportunity(self):
        user = new_test_user(self.env, login="crm_link_sales", groups="base.group_user,sales_team.group_sale_salesman_all_leads")
        self.assertFalse(user.has_group("project.group_project_user"))
        Lead = self.env["crm.lead"].with_user(user)
        views = Lead.get_views([(False, "form"), (False, "kanban"), (False, "search")])
        ours = ("bf_open_task_count", "bf_next_task_deadline", "bf_next_task_overdue",
                "bf_no_next_action", "action_view_bf_tasks")
        for kind in ("form", "kanban", "search"):
            arch = views["views"][kind]["arch"]
            for name in ours:
                self.assertNotIn(name, arch, f"the {kind} view must not carry {name}")
        fields_of_form = views["models"]["crm.lead"]["fields"]
        self.assertNotIn("bf_open_task_count", fields_of_form)
        Lead.browse(self.acme_opp.id).web_read({"name": {}, "partner_id": {}})

    def test_user_with_both_rights_sees_everything(self):
        """The two absence checks above mean something only if the same views
        do carry the fields for a user who has both rights."""
        user = new_test_user(self.env, login="crm_link_both",
                             groups="base.group_user,project.group_project_user,sales_team.group_sale_salesman")
        lead_views = self.env["crm.lead"].with_user(user).get_views(
            [(False, "form"), (False, "kanban"), (False, "search")])["views"]
        self.assertIn("action_view_bf_tasks", lead_views["form"]["arch"])
        self.assertIn("bf_open_task_count", lead_views["form"]["arch"])
        self.assertIn('name="bf_next_task_deadline"', lead_views["kanban"]["arch"])
        self.assertIn('name="bf_next_task_overdue"', lead_views["kanban"]["arch"])
        self.assertIn('name="bf_no_next_action"', lead_views["search"]["arch"])
        task_views = self.env["project.task"].with_user(user).get_views(
            [(False, "form"), (False, "list"), (False, "search")])["views"]
        for kind in ("form", "list", "search"):
            self.assertIn("opportunity_id", task_views[kind]["arch"], kind)

    # ------------------------------------------------------------------
    # Adversarial review of 2026-11-30
    # ------------------------------------------------------------------
    def test_project_user_without_sales_duplicates_tasks_and_projects(self):
        """Integration accounts are often project users without sales rights:
        copy_data used to read the restricted field and raise AccessError."""
        user = new_test_user(self.env, login="crm_link_copier", groups="base.group_user,project.group_project_manager")
        self.assertFalse(user.has_group("sales_team.group_sale_salesman"))
        # Beta has two open opportunities: the rule never links its tasks, so
        # only the copy itself can carry the link over.
        linked = self._task(name="linked", opportunity_id=self.beta_opp_2.id, project_id=self.project_b.id)
        bare = self._task(name="bare", project_id=self.project_b.id)
        self.assertEqual(linked.partner_id, self.beta_person)
        # A cold cache: a value already cached would hide the field access check.
        self.env.invalidate_all()
        copy_linked = linked.with_user(user).copy()
        self.env.invalidate_all()
        copy_bare = bare.with_user(user).copy()
        self.assertEqual(copy_linked.sudo().opportunity_id, self.beta_opp_2, "a copy keeps its opportunity")
        self.assertFalse(copy_bare.sudo().opportunity_id)
        self.env.invalidate_all()
        new_project = self.project_b.with_user(user).copy()
        copied = new_project.sudo().task_ids.filtered(lambda t: t.name.startswith("linked"))
        # the task and the copy made above both live in project_b
        self.assertEqual(len(copied), 2)
        self.assertEqual(copied.mapped("opportunity_id"), self.beta_opp_2)

    def test_copy_with_explicit_default_wins(self):
        linked = self._task(opportunity_id=self.acme_opp.id)
        self.assertFalse(linked.copy({"opportunity_id": False}).opportunity_id)

    def test_inactive_context_never_links_to_a_lost_opportunity(self):
        """Copies run with active_test=False: a lost opportunity must stay lost."""
        lost = self.env["crm.lead"].create({
            "name": "Lone lost", "type": "opportunity",
            "partner_id": self.lone.id, "stage_id": self.open_stage.id,
        })
        lost.action_archive()
        Task = self.env["project.task"].with_context(active_test=False)
        task = Task.create({"name": "t", "project_id": self.project_a.id, "partner_id": self.lone.id})
        self.assertFalse(task.opportunity_id, "a lost opportunity is not open, whatever the context")
        open_one = self.lone_opp()
        task = Task.create({"name": "t2", "project_id": self.project_a.id, "partner_id": self.lone.id})
        self.assertEqual(task.opportunity_id, open_one, "a lost one does not make the open one ambiguous")
        source = self._task(partner_id=self.lone.id, opportunity_id=open_one.id)
        copied = source.with_context(active_test=False).copy()
        self.assertEqual(copied.opportunity_id, open_one)

    def test_merge_moves_the_tasks_to_the_kept_opportunity(self):
        on_two = self._task(opportunity_id=self.beta_opp_2.id)
        on_one = self._task(opportunity_id=self.beta_opp_1.id)
        head = (self.beta_opp_1 | self.beta_opp_2)._merge_opportunity(auto_unlink=True)
        self.assertEqual(len((self.beta_opp_1 | self.beta_opp_2).exists()), 1)
        self.assertEqual(on_two.opportunity_id, head)
        self.assertEqual(on_one.opportunity_id, head)

    def test_count_holds_while_the_opportunity_is_edited(self):
        self._task(opportunity_id=self.acme_opp.id)
        self._task(opportunity_id=self.acme_opp.id)
        other_stage = self.env["crm.stage"].create({"name": "BF other", "is_won": False, "sequence": 902})
        # What the web client does when a stage is clicked on a saved record.
        spec = {"stage_id": {}, "type": {}, "bf_open_task_count": {}, "bf_next_task_deadline": {}}
        result = self.acme_opp.onchange({"stage_id": other_stage.id}, ["stage_id"], spec)
        self.assertEqual(result["value"].get("bf_open_task_count", 2), 2,
                         "the button must not drop to 0 before saving")
        self.acme_opp.invalidate_recordset()
        new = self.acme_opp.new({"stage_id": other_stage.id}, origin=self.acme_opp)
        self.assertEqual(new.bf_open_task_count, 2)

    def test_next_deadline_is_read_in_the_user_time_zone(self):
        """03:00 UTC is still the day before in Montreal."""
        day = self.today + timedelta(days=5)
        task = self._task(opportunity_id=self.acme_opp.id)
        # Written in SQL: bf_timezone (installed at BF) rewrites every deadline.
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_task SET date_deadline = %s WHERE id = %s",
                            (datetime.combine(day, time(3, 0)), task.id))
        self.env.invalidate_all()
        utc = self.acme_opp.with_context(tz="UTC")
        self.assertEqual(utc.bf_next_task_deadline, day)
        montreal = self.acme_opp.with_context(tz="America/Montreal")
        self.assertEqual(montreal.bf_next_task_deadline, day - timedelta(days=1),
                         "read right after the UTC reader, without invalidating: the cache must follow tz")

    def test_opportunity_without_stage_is_open_for_filter_and_rule(self):
        self.acme_opp.stage_id = False
        self.assertFalse(self.acme_opp.stage_id)
        self.assertIn(self.acme_opp, self._no_next_action())
        self.assertEqual(self._task(partner_id=self.acme.id).opportunity_id, self.acme_opp)

    def test_form_creation_sending_an_empty_opportunity_still_links(self):
        """The web client sends opportunity_id=False on every creation from the form."""
        task = self._task(partner_id=self.acme.id, opportunity_id=False)
        self.assertEqual(task.opportunity_id, self.acme_opp)

    # ------------------------------------------------------------------
    # Second adversarial review of 2026-11-30
    # ------------------------------------------------------------------
    def test_subtasks_keep_their_opportunity_when_copied(self):
        """Subtasks are copied by copy_data, not through copy(). Beta has two open
        opportunities, so the rule can never link them by itself."""
        user = new_test_user(self.env, login="crm_link_sub", groups="base.group_user,project.group_project_manager")
        parent = self._task(name="parent", project_id=self.project_b.id, opportunity_id=self.beta_opp_2.id)
        child = self._task(name="child", project_id=self.project_b.id, parent_id=parent.id,
                           opportunity_id=self.beta_opp_1.id)
        self.assertEqual(child.opportunity_id, self.beta_opp_1)
        self.env.invalidate_all()
        copied = parent.with_user(user).copy().sudo()
        self.assertEqual(copied.opportunity_id, self.beta_opp_2)
        self.assertEqual(len(copied.child_ids), 1)
        self.assertEqual(copied.child_ids.opportunity_id, self.beta_opp_1)
        self.env.invalidate_all()
        new_project = self.project_b.with_user(user).copy().sudo()
        copied_child = new_project.with_context(active_test=False).task_ids.filtered(
            lambda t: t.name.startswith("child"))
        self.assertTrue(copied_child)
        self.assertEqual(copied_child.mapped("opportunity_id"), self.beta_opp_1)

    def test_a_link_removed_by_hand_stays_removed_on_copy(self):
        task = self._task(partner_id=self.acme.id)
        self.assertEqual(task.opportunity_id, self.acme_opp)
        task.opportunity_id = False
        copied = task.copy()
        self.assertFalse(copied.opportunity_id, "a copy reproduces its source; the rule does not run")

    def test_copies_do_not_carry_the_quiet_context(self):
        copied = self._task(partner_id=self.lone.id).copy()
        self.assertFalse(copied.env.context.get("bf_crm_project_no_autolink"))
        later = copied.env["project.task"].create({
            "name": "after a copy", "project_id": self.project_a.id, "partner_id": self.acme.id,
        })
        self.assertEqual(later.opportunity_id, self.acme_opp)
