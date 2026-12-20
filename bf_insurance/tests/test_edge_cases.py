from datetime import date

from dateutil.relativedelta import relativedelta
from lxml import etree

from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from odoo.addons.bf_insurance.models.policy import _same_length_after

from .test_policy import BfInsuranceCase


@tagged("post_install", "-at_install")
class TestEdgeCases(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login="qa2-essai", groups="bf_insurance.group_bf_insurance_user",
            email="qa2-essai@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def test_context_key_does_not_open_protected_fields(self):
        policy = self._policy(coverage_ids=[])
        as_user = policy.with_user(self.user).with_context(bf_insurance_internal=True)
        with self.assertRaises(UserError):
            as_user.write({"state": "active"})
        with self.assertRaises(UserError):
            self.Policy.with_user(self.user).with_context(bf_insurance_internal=True).create({
                "name": "x", "date_start": self.today,
                "date_end": self.today + relativedelta(years=1), "state": "renewed",
            })

    def test_early_renewal_still_reminded(self):
        policy = self._policy(date_end=self.today + relativedelta(days=200))
        policy.action_activate()
        policy.action_renew()  # drafted early, then left aside
        self.assertEqual(policy.state, "renewing")
        policy.date_end = self.today + relativedelta(days=30)
        self.Policy._cron_check_deadlines()
        self.assertEqual(len(policy.activity_ids), 1)

    def test_archived_responsible_falls_back(self):
        resp = new_test_user(
            self.env, login="qa2-resp-essai", groups="bf_insurance.group_bf_insurance_user",
            email="qa2-resp@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        policy = self._policy(date_end=self.today + relativedelta(days=30), user_id=resp.id)
        policy.action_activate()
        policy.sudo().create_uid = resp
        resp.active = False
        admin = new_test_user(
            self.env, login="qa2-admin-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa2-admin@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        self.Policy._cron_check_deadlines()
        self.assertEqual(policy.activity_ids.user_id, admin)

    def test_previous_period_only_on_draft(self):
        a = self._policy()
        a.action_activate()
        b = self._policy()
        b.action_activate()
        with self.assertRaises(UserError):
            b.with_user(self.user).previous_policy_id = a

    def test_extended_reporting_not_copied_nor_before_end(self):
        prev = self._policy(
            trigger="claims_made", retroactive_date=date(2015, 1, 1),
            extended_reporting_until=self.today + relativedelta(years=3),
        )
        prev.action_activate()
        renewal = self.Policy.browse(prev.action_renew()["res_id"])
        self.assertFalse(renewal.extended_reporting_until)
        prev.extended_reporting_until = prev.date_end - relativedelta(days=1)
        occ = self._policy(
            previous_policy_id=prev.id, date_start=prev.date_end,
            date_end=prev.date_end + relativedelta(years=1),
        )
        self.assertIn("extended reporting", occ.warning)

    def test_same_day_month_end_keeps_its_day(self):
        self.assertEqual(_same_length_after(date(2027, 1, 28), date(2027, 2, 28), date(2027, 2, 28)), date(2027, 3, 28))
        self.assertEqual(_same_length_after(date(2026, 5, 30), date(2026, 11, 30), date(2026, 11, 30)), date(2027, 5, 30))

    def test_reactivated_policy_keeps_its_renewal_state(self):
        policy = self._policy()
        policy.action_activate()
        policy.action_renew()
        policy.action_cancel()
        policy.action_draft()
        policy.action_activate()
        self.assertEqual(policy.state, "renewing")

    def test_line_company_follows_policy(self):
        other = self.env["res.company"].create({"name": "Autre essai b"})
        policy = self._policy()
        with self.assertRaises(ValidationError):
            policy.coverage_ids.company_id = other

    def test_lead_days_positive(self):
        with self.assertRaises(ValidationError):
            self._policy(renewal_lead_days=0)
        with self.assertRaises(ValidationError):
            self.company.bf_insurance_renewal_lead_days = -5

    def test_reminder_in_the_language_of_the_person(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.user.lang = "fr_CA"
        policy = self._policy(date_end=date.today() + relativedelta(days=30), user_id=self.user.id)
        policy.action_activate()
        self.Policy.with_context(lang="en_US")._cron_check_deadlines()
        self.assertTrue(policy.activity_ids.summary.startswith("Renouveler"))

    def test_claim_count_from_an_older_period(self):
        a = self._policy()
        a.action_activate()
        b = self.Policy.browse(a.action_renew()["res_id"])
        b.action_activate()
        self.env["bf.insurance.claim"].create({"policy_id": b.id, "date_loss": self.today})
        self.assertEqual(a.history_claim_count, 1)
        self.assertEqual(b.history_claim_count, 1)

    def test_user_without_email_renews(self):
        nomail = new_test_user(
            self.env, login="qa2-nomail-essai", groups="bf_insurance.group_bf_insurance_user",
            company_id=self.company.id, company_ids=[(6, 0, [self.company.id])],
        )
        nomail.partner_id.email = False
        policy = self._policy()
        policy.action_activate()
        action = policy.with_user(nomail).action_renew()
        self.assertTrue(action["res_id"])

    def test_start_button_and_start_date_translated_apart(self):
        """Labels that shared one source string are translated apart: the
        button that starts a subcontract reads « Démarrer » while its start
        date keeps « Début »; a closed contract stays « Fermé » while the
        claim filters read « Sinistres ouverts / fermés »."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(
            ["bf_insurance"], ["fr_CA"], overwrite=True
        )
        # get_views is cached per view and language: read what the terms just loaded.
        self.env.registry.clear_cache("templates")
        view = self.env.ref("bf_insurance.view_bf_insurance_subcontract_form")
        sub = self.env["bf.insurance.subcontract"].with_context(lang="fr_CA")
        result = sub.get_views([(view.id, "form")])
        arch = etree.fromstring(result["views"]["form"]["arch"])
        [button] = arch.xpath("//button[@name='action_start']")
        self.assertEqual(button.get("string"), "Démarrer")
        fields = result["models"]["bf.insurance.subcontract"]["fields"]
        self.assertEqual(fields["date_start"]["string"], "Début")
        states = dict(fields["state"]["selection"])
        self.assertEqual(states["closed"], "Fermé")
        claim_search = self.env.ref("bf_insurance.view_bf_insurance_claim_search")
        claims = self.env["bf.insurance.claim"].with_context(lang="fr_CA")
        result = claims.get_views([(claim_search.id, "search")])
        arch = etree.fromstring(result["views"]["search"]["arch"])
        labels = {f.get("name"): f.get("string") for f in arch.xpath("//filter")}
        self.assertEqual(labels["open"], "Sinistres ouverts")
        self.assertEqual(labels["closed"], "Sinistres fermés")
        en = sub.with_context(lang="en_US").get_views([(view.id, "form")])
        arch = etree.fromstring(en["views"]["form"]["arch"])
        [button] = arch.xpath("//button[@name='action_start']")
        self.assertEqual(button.get("string"), "Start work")
