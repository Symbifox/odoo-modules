from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class BfInsuranceCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A company of its own: what the base already holds (a demo, a seed)
        # must not change what the overview or the cron find.
        cls.company = cls.env["res.company"].create({"name": "Société d'essai assurances"})
        cls.env.user.company_ids |= cls.company
        # The messages are asserted in English: a base whose superuser
        # speaks French (a demo) must give the same results.
        cls.env = cls.env(
            context=dict(cls.env.context, allowed_company_ids=[cls.company.id], lang="en_US")
        )
        cls.today = fields.Date.context_today(cls.env["bf.insurance.policy"])
        cls.Policy = cls.env["bf.insurance.policy"]
        cls.cgl = cls.env.ref("bf_insurance.coverage_type_cgl")
        cls.eo = cls.env.ref("bf_insurance.coverage_type_professional")
        cls.rbq = cls.env.ref("bf_insurance.coverage_type_rbq_bond")
        cls.insurer = cls.env["res.partner"].create({"name": "Assureur Exemple"})
        # A real person in charge: the reminder never goes to the system account.
        cls.responsible = cls.env["res.users"].create({
            "name": "Responsable essai", "login": "qa-resp-base-essai",
            "email": "qa-resp-base@example.com",
            "company_id": cls.company.id, "company_ids": [(6, 0, [cls.company.id])],
            "groups_id": [(6, 0, [cls.env.ref("bf_insurance.group_bf_insurance_user").id])],
        })

    def _policy(self, **vals):
        values = {
            "name": "RC générale",
            "insurer_id": self.insurer.id,
            "user_id": self.responsible.id,
            "date_start": self.today - relativedelta(months=6),
            "date_end": self.today + relativedelta(months=6),
            "coverage_ids": [
                (0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 2000000})
            ],
        }
        values.update(vals)
        return self.Policy.create(values)


@tagged("post_install", "-at_install")
class TestPolicy(BfInsuranceCase):
    def test_activate_needs_coverage(self):
        policy = self._policy(coverage_ids=[])
        with self.assertRaises(UserError):
            policy.action_activate()

    def test_activate_past_period_is_expired(self):
        policy = self._policy(
            date_start=self.today - relativedelta(years=2),
            date_end=self.today - relativedelta(years=1),
        )
        policy.action_activate()
        self.assertEqual(policy.state, "expired")

    def test_expiry_day_not_covered(self):
        policy = self._policy()
        policy.action_activate()
        self.assertTrue(policy._is_in_force(self.today))
        self.assertTrue(policy._is_in_force(policy.date_end - relativedelta(days=1)))
        self.assertFalse(policy._is_in_force(policy.date_end))
        self.assertFalse(policy._is_in_force(policy.date_start - relativedelta(days=1)))

    def test_dates_ordered(self):
        with self.assertRaises(Exception):
            with self.env.cr.savepoint():
                self._policy(date_end=self.today - relativedelta(years=1))

    def test_retroactive_after_start_refused(self):
        with self.assertRaises(ValidationError):
            self._policy(
                trigger="claims_made",
                retroactive_date=self.today + relativedelta(years=1),
            )

    def test_renew_copies_into_linked_draft(self):
        policy = self._policy(
            endorsement_ids=[(0, 0, {"kind": "waiver"})],
        )
        policy.action_activate()
        action = policy.action_renew()
        renewal = self.Policy.browse(action["res_id"])
        self.assertEqual(renewal.state, "draft")
        self.assertEqual(renewal.previous_policy_id, policy)
        self.assertEqual(renewal.date_start, policy.date_end)
        self.assertEqual(renewal.date_end, policy.date_end + relativedelta(years=1))
        self.assertEqual(renewal.coverage_ids.coverage_type_id, self.cgl)
        self.assertEqual(renewal.coverage_ids.limit_occurrence, 2000000)
        self.assertEqual(renewal.endorsement_ids.kind, "waiver")
        self.assertEqual(policy.state, "renewing")
        # Renewing again opens the same draft, it does not make a second one.
        self.assertEqual(policy.action_renew()["res_id"], renewal.id)
        renewal.action_activate()
        self.assertEqual(policy.state, "renewed")
        self.assertEqual(renewal.state, "active")

    def test_dropped_renewal_puts_previous_back_in_force(self):
        policy = self._policy()
        policy.action_activate()
        policy._internal().renewal_reminder_done = True
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.unlink()
        self.assertEqual(policy.state, "active")
        self.assertFalse(policy.renewal_reminder_done)
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.action_cancel()
        self.assertEqual(policy.state, "active")

    def test_in_force_policy_cannot_be_deleted(self):
        policy = self._policy()
        policy.action_activate()
        with self.assertRaises(UserError):
            policy.unlink()
        # Not even after cancelling it and putting it back to draft.
        policy.action_cancel()
        policy.action_draft()
        with self.assertRaises(UserError):
            policy.unlink()

    def test_state_not_writable_by_hand(self):
        policy = self._policy(coverage_ids=[])
        user = self.env["res.users"].create({
            "name": "QA écriture", "login": "qa-ecriture-essai",
            "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])],
            "groups_id": [(6, 0, [self.env.ref("bf_insurance.group_bf_insurance_user").id])],
        })
        for vals in ({"state": "active"}, {"renewal_reminder_done": True}, {"was_in_force": True}):
            with self.assertRaises(UserError):
                policy.with_user(user).write(vals)
        with self.assertRaises(UserError):
            self.Policy.with_user(user).create({
                "name": "x", "date_start": self.today, "date_end": self.today + relativedelta(years=1),
                "state": "active",
            })

    def test_renewal_length(self):
        from odoo.addons.bf_insurance.models.policy import _same_length_after as f
        self.assertEqual(f(date(2026, 8, 31), date(2027, 2, 28), date(2027, 2, 28)), date(2027, 8, 31))
        self.assertEqual(f(date(2027, 1, 31), date(2027, 2, 28), date(2027, 2, 28)), date(2027, 3, 31))
        self.assertEqual(f(date(2026, 3, 15), date(2027, 3, 15), date(2027, 3, 15)), date(2028, 3, 15))
        self.assertEqual(f(date(2027, 2, 28), date(2028, 2, 29), date(2028, 2, 29)), date(2029, 2, 28))
        self.assertEqual(f(date(2026, 3, 1), date(2026, 3, 11), date(2026, 3, 11)), date(2026, 3, 21))

    def test_chain_stays_in_one_company(self):
        other = self.env["res.company"].create({"name": "Autre essai"})
        self.env.user.company_ids |= other
        policy = self._policy()
        policy.action_activate()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        with self.assertRaises(UserError):
            renewal.company_id = other

    def test_previous_policy_cycle_refused(self):
        a = self._policy()
        b = self._policy(previous_policy_id=a.id)
        with self.assertRaises(ValidationError):
            a.previous_policy_id = b

    def test_covered_until_follows_bound_renewals(self):
        policy = self._policy()
        policy.action_activate()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        self.assertEqual(policy._covered_until(self.today), policy.date_end)
        renewal.action_activate()
        self.assertEqual(policy._covered_until(self.today), renewal.date_end)


@tagged("post_install", "-at_install")
class TestRetroactiveWarnings(BfInsuranceCase):
    def _prev(self, **vals):
        values = {
            "trigger": "claims_made",
            "retroactive_date": date(2015, 1, 1),
            "date_start": self.today - relativedelta(years=1),
            "date_end": self.today,
        }
        values.update(vals)
        return self._policy(**values)

    def test_missing_retroactive_date(self):
        policy = self._policy(trigger="claims_made")
        self.assertIn("retroactive date", policy.warning)

    def test_retroactive_date_moved_forward(self):
        prev = self._prev()
        policy = self._policy(
            trigger="claims_made",
            previous_policy_id=prev.id,
            retroactive_date=self.today,
            date_start=self.today,
            date_end=self.today + relativedelta(years=1),
        )
        self.assertIn("moves forward", policy.warning)

    def test_retroactive_date_kept_no_warning(self):
        prev = self._prev()
        policy = self._policy(
            trigger="claims_made",
            previous_policy_id=prev.id,
            retroactive_date=date(2015, 1, 1),
            date_start=self.today,
            date_end=self.today + relativedelta(years=1),
        )
        self.assertFalse(policy.warning)

    def test_gap_between_periods(self):
        prev = self._prev(trigger="occurrence", retroactive_date=False)
        policy = self._policy(
            previous_policy_id=prev.id,
            date_start=self.today + relativedelta(days=10),
            date_end=self.today + relativedelta(years=1),
        )
        self.assertIn("10 day(s) without coverage", policy.warning)

    def test_claims_made_to_occurrence_needs_tail(self):
        prev = self._prev()
        policy = self._policy(
            previous_policy_id=prev.id,
            date_start=self.today,
            date_end=self.today + relativedelta(years=1),
        )
        self.assertIn("extended reporting", policy.warning)
        prev.extended_reporting_until = self.today + relativedelta(years=5)
        self.assertFalse(policy.warning)

    def test_retro_default_is_previous_start(self):
        prev = self._prev(retroactive_date=False)
        policy = self._policy(
            trigger="claims_made",
            previous_policy_id=prev.id,
            retroactive_date=prev.date_start + relativedelta(days=1),
            date_start=self.today,
            date_end=self.today + relativedelta(years=1),
        )
        self.assertIn("moves forward", policy.warning)


@tagged("post_install", "-at_install")
class TestCron(BfInsuranceCase):
    def test_reminder_once_inside_lead(self):
        policy = self._policy(
            date_end=self.today + relativedelta(days=60), renewal_lead_days=90
        )
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        acts = policy.activity_ids
        self.assertEqual(len(acts), 1)
        self.assertEqual(policy.renewal_activity_id, acts)
        self.assertLess(acts.date_deadline, policy.date_end)
        self.assertTrue(policy.renewal_reminder_done)
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)

    def test_no_reminder_outside_lead(self):
        policy = self._policy(
            date_end=self.today + relativedelta(days=120), renewal_lead_days=90
        )
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        self.assertFalse(policy.activity_ids)
        self.assertFalse(policy.renewal_reminder_done)

    def test_no_reminder_for_draft(self):
        policy = self._policy(date_end=self.today + relativedelta(days=10))
        self.Policy._cron_check_deadlines()
        self.assertFalse(policy.activity_ids)

    def test_expired_on_expiry_day(self):
        policy = self._policy(date_end=self.today + relativedelta(days=1))
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.state, "active")
        policy.date_end = self.today
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.state, "expired")

    def test_renewed_policy_not_expired_nor_reminded(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.action_activate()
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.state, "renewed")
        self.assertFalse(policy.activity_ids)

    def test_reminder_closed_after_rename_and_in_another_language(self):
        """The reminder is found again by its id, not by its translated
        summary: renamed policy, renewal bound by a user in French."""
        self.env["res.lang"]._activate_lang("fr_CA")
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        self.Policy.with_context(lang="en_US")._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)
        policy.name = "RC générale 2027"
        fr = policy.with_context(lang="fr_CA")
        renewal = self.Policy.browse(fr.action_renew()["res_id"]).with_context(lang="fr_CA")
        renewal.action_activate()
        self.assertFalse(policy.activity_ids)

    def test_late_binder_renews_expired_policy(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        policy.write({"date_end": self.today})  # the expiry has come
        policy._internal().state = "renewing"
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.state, "expired")
        renewal.action_activate()
        self.assertEqual(policy.state, "renewed")
        self.assertFalse(policy.activity_ids)
        self.assertTrue(policy.has_held_successor)
        with self.assertRaises(UserError):
            policy.action_renew()

    def test_dropped_renewal_does_not_double_the_reminder(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.action_cancel()
        self.assertEqual(policy.state, "active")
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)

    def test_extended_expiry_gets_a_new_reminder(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)
        policy.date_end = self.today + relativedelta(days=200)
        self.assertFalse(policy.activity_ids)
        self.assertFalse(policy.renewal_reminder_done)
        policy.date_end = self.today + relativedelta(days=40)
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)

    def test_extension_after_expiry_puts_back_in_force(self):
        policy = self._policy(date_end=self.today + relativedelta(days=1))
        policy.action_activate()
        policy.date_end = self.today
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.state, "expired")
        policy.date_end = self.today + relativedelta(months=3)
        self.assertEqual(policy.state, "active")

    def test_cancelling_a_bound_renewal_restores_previous(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.action_activate()
        self.assertEqual(policy.state, "renewed")
        renewal.action_cancel()
        self.assertEqual(policy.state, "active")
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)
        # Same, once the previous period is over: it is expired, not renewed.
        old = self._policy(
            date_start=self.today - relativedelta(years=1, days=5),
            date_end=self.today - relativedelta(days=5),
        )
        old.action_activate()
        renewal = self.Policy.browse(old.action_renew()["res_id"])
        renewal.action_activate()
        renewal.action_cancel()
        self.assertEqual(old.state, "expired")

    def test_reminder_closed_when_renewal_binds(self):
        policy = self._policy(date_end=self.today + relativedelta(days=30))
        policy.action_activate()
        self.Policy._cron_check_deadlines()
        self.assertTrue(policy.activity_ids)
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.action_activate()
        self.assertFalse(policy.activity_ids)


@tagged("post_install", "-at_install")
class TestOverview(BfInsuranceCase):
    def test_overview_states(self):
        types = self.cgl | self.eo | self.rbq
        self.assertEqual(set(types.mapped("overview_state")), {"missing"})
        policy = self._policy(renewal_lead_days=30)
        policy.action_activate()
        types.invalidate_recordset()
        self.assertEqual(self.cgl.overview_state, "in_force")
        self.assertEqual(self.cgl.overview_policy_id, policy)
        self.assertEqual(self.eo.overview_state, "missing")
        policy.date_end = self.today + relativedelta(days=20)
        types.invalidate_recordset()
        self.assertEqual(self.cgl.overview_state, "expiring")

    def test_overview_is_per_company(self):
        other = self.env["res.company"].create({"name": "Autre société"})
        self.env.user.company_ids |= other
        policy = self._policy()
        policy.action_activate()
        # Read in the company of the policy first, then in the other one: the
        # cache must not serve the first answer to the second company.
        self.assertEqual(self.cgl.overview_state, "in_force")
        self.assertEqual(
            self.cgl.with_company(other).overview_state, "missing"
        )

    def test_overview_action_domain(self):
        company = self.env.company
        company.bf_insurance_sector_ids = self.env.ref("bf_insurance.sector_construction")
        action = self.env["bf.insurance.coverage.type"]._action_overview()
        found = self.env["bf.insurance.coverage.type"].search(action["domain"])
        self.assertIn(self.rbq, found)
        self.assertNotIn(self.eo, found)
        company.bf_insurance_sector_ids = False
        action = self.env["bf.insurance.coverage.type"]._action_overview()
        found = self.env["bf.insurance.coverage.type"].search(action["domain"])
        self.assertFalse(found & (self.rbq | self.eo))
        self._policy().action_activate()
        found = self.env["bf.insurance.coverage.type"].search(
            self.env["bf.insurance.coverage.type"]._action_overview()["domain"]
        )
        self.assertIn(self.cgl, found)

    def test_overview_follows_the_coverage_not_the_policy(self):
        cyber = self.env.ref("bf_insurance.coverage_type_cyber")
        policy = self._policy(date_end=self.today + relativedelta(days=200))
        policy.coverage_ids = [(0, 0, {"coverage_type_id": cyber.id})]
        policy.action_activate()
        renewal = self.Policy.browse(policy.action_renew()["res_id"])
        renewal.coverage_ids.filtered(lambda c: c.coverage_type_id == cyber).unlink()
        renewal.action_activate()
        (self.cgl | cyber).invalidate_recordset()
        self.assertEqual(self.cgl.overview_date_end, renewal.date_end)
        self.assertEqual(cyber.overview_date_end, policy.date_end)

    def test_attestation_not_in_overview(self):
        self.company.bf_insurance_sector_ids = self.env.ref("bf_insurance.sector_construction")
        cnesst = self.env.ref("bf_insurance.coverage_type_cnesst_end")
        found = self.env["bf.insurance.coverage.type"].search(
            self.env["bf.insurance.coverage.type"]._action_overview()["domain"]
        )
        self.assertNotIn(cnesst, found)

    def test_bond_is_not_insurance(self):
        self.assertFalse(self.rbq.is_insurance)
        self.assertTrue(self.cgl.is_insurance)
        policy = self._policy(
            name="Cautionnement de licence",
            coverage_ids=[(0, 0, {"coverage_type_id": self.rbq.id, "limit_occurrence": 40000})],
        )
        self.assertTrue(policy.has_bond)
