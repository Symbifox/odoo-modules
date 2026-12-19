from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .test_policy import BfInsuranceCase


@tagged("post_install", "-at_install")
class TestAccess(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login="qa-assurance", groups="bf_insurance.group_bf_insurance_user",
            email="qa-assurance@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )
        cls.claims_user = new_test_user(
            cls.env, login="qa-sinistres", groups="bf_insurance.group_bf_insurance_claims",
            email="qa-sinistres@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def test_user_keeps_policies_but_cannot_read_claims(self):
        policy = self._policy()
        policy.action_activate()
        claim = self.env["bf.insurance.claim"].create(
            {"policy_id": policy.id, "date_loss": self.today, "description": "Blessé : Jean Exemple"}
        )
        as_user = policy.with_user(self.user)
        self.assertEqual(as_user.name, "RC générale")
        as_user.write({"premium": 1200})
        with self.assertRaises(AccessError):
            claim.with_user(self.user).read(["description"])
        with self.assertRaises(AccessError):
            self.env["bf.insurance.claim"].with_user(self.user).create(
                {"policy_id": policy.id, "date_loss": self.today}
            )
        self.assertEqual(
            claim.with_user(self.claims_user).description, "Blessé : Jean Exemple"
        )

    def test_user_cannot_delete_or_edit_catalogue(self):
        policy = self._policy()
        with self.assertRaises(AccessError):
            policy.with_user(self.user).unlink()
        with self.assertRaises(AccessError):
            self.cgl.with_user(self.user).write({"name": "x"})

    def test_other_company_hidden(self):
        other = self.env["res.company"].create({"name": "Autre société"})
        policy = self._policy(company_id=other.id)
        found = self.env["bf.insurance.policy"].with_user(self.user).search(
            [("id", "=", policy.id)]
        )
        self.assertFalse(found)

    def test_claim_sequence(self):
        policy = self._policy()
        policy.action_activate()
        claim = self.env["bf.insurance.claim"].with_user(self.claims_user).create(
            {"policy_id": policy.id, "date_loss": self.today}
        )
        self.assertTrue(claim.name.startswith("CLM-"))
        claim.action_report()
        self.assertEqual(claim.state, "reported")
        # The reporter's day, in the reporter's time zone: the test runner's
        # may already be tomorrow (an evening run, a user in New Zealand).
        self.assertEqual(claim.date_reported, fields.Date.context_today(claim))

    def test_overview_action_runs_for_a_reader(self):
        """The overview is a server action: a user who cannot write on the
        catalogue must still open it."""
        action = self.env.ref("bf_insurance.action_bf_insurance_overview")
        result = action.with_user(self.user).run()
        self.assertEqual(result["res_model"], "bf.insurance.coverage.type")

    def test_claim_existence_not_searchable_without_group(self):
        policy = self._policy()
        policy.action_activate()
        self.env["bf.insurance.claim"].create({"policy_id": policy.id, "date_loss": self.today})
        self.assertNotIn("claim_ids", self.env["bf.insurance.policy"].with_user(self.user)._fields)

    def test_company_setup_by_insurance_admin(self):
        admin = new_test_user(
            self.env, login="qa-admin-assurance", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-admin@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        self.assertFalse(admin.has_group("base.group_system"))
        construction = self.env.ref("bf_insurance.sector_construction")
        Setup = self.env["bf.insurance.company.setup"].with_user(admin).with_company(self.company)
        wizard = Setup.create({"sector_ids": [(6, 0, construction.ids)], "renewal_lead_days": 60})
        wizard.action_apply()
        self.assertEqual(self.company.bf_insurance_sector_ids, construction)
        self.assertEqual(self.company.bf_insurance_renewal_lead_days, 60)
        with self.assertRaises(AccessError):
            self.env["bf.insurance.company.setup"].with_user(self.user).create({})
