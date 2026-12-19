import base64

from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .test_policy import BfInsuranceCase


@tagged("post_install", "-at_install")
class TestCertificatesGiven(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = cls.env["res.partner"].create({"name": "Ville Exemple", "is_company": True})
        cls.Issued = cls.env["bf.insurance.certificate.issued"]
        cls.req = cls.env["bf.insurance.requirement.profile"].create({
            "name": "Contrat municipal",
            "line_ids": [(0, 0, {
                "coverage_type_id": cls.cgl.id, "min_limit_occurrence": 2000000,
                "additional_insured": True, "notice_days": 30,
            })],
        })
        cls.user = new_test_user(
            cls.env, login="qa-given-essai", groups="bf_insurance.group_bf_insurance_user",
            email="qa-given@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def _doc(self):
        return self.env["ir.attachment"].create(
            {"name": "attestation-remise.pdf", "datas": base64.b64encode(b"%PDF-1.4 courtier")}
        )

    def _held(self, **vals):
        policy = self._policy(**vals)
        policy.action_activate()
        return policy

    def _covered(self, partner=None, **vals):
        return self._held(endorsement_ids=[
            (0, 0, {"kind": "additional_insured", "partner_id": (partner or self.client).id}),
            (0, 0, {"kind": "notice", "notice_days": 30}),
        ], **vals)

    def _given(self, policy, give=True, **vals):
        values = {
            "holder_id": self.client.id,
            "user_id": self.responsible.id,
            "policy_ids": [(6, 0, policy.ids)],
            "profile_id": self.req.id,
            "document_ids": [(6, 0, self._doc().ids)],
        }
        values.update(vals)
        cert = self.Issued.create(values)
        if give:
            cert.action_give()
        return cert

    def test_expiry_defaults_to_the_nearest_policy(self):
        a = self._covered()
        b = self._held(name="Autre", date_end=self.today + relativedelta(months=2))
        cert = self._given(a | b, give=False)
        self.assertEqual(cert.date_end, b.date_end)

    def test_no_gap_when_policies_meet_the_requirements(self):
        cert = self._given(self._covered(), give=False)
        self.assertFalse(cert.gap_text)

    def test_gaps_name_what_is_missing(self):
        policy = self._held(coverage_ids=[(0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 1000000})])
        cert = self._given(policy, give=False)
        self.assertIn("below", cert.gap_text)
        self.assertIn("additional insured", cert.gap_text)
        self.assertIn("notice", cert.gap_text)

    def test_endorsement_for_someone_else_does_not_count(self):
        other = self.env["res.partner"].create({"name": "Autre client"})
        cert = self._given(self._covered(partner=other), give=False)
        self.assertIn("additional insured", cert.gap_text)

    def test_gaps_read_only_the_policies_attested(self):
        self._covered()
        auto = self.env.ref("bf_insurance.coverage_type_auto")
        auto_policy = self._held(name="Auto", coverage_ids=[(0, 0, {"coverage_type_id": auto.id, "limit_occurrence": 2000000})])
        cert = self._given(auto_policy, give=False)
        self.assertIn("no policy in force", cert.gap_text)

    def test_umbrella_completes_the_liability_limit(self):
        self.req.line_ids.min_limit_occurrence = 5000000
        base = self._covered()
        umbrella = self._held(name="Parapluie", coverage_ids=[(0, 0, {
            "coverage_type_id": self.env.ref("bf_insurance.coverage_type_umbrella").id,
            "limit_occurrence": 3000000,
        })])
        cert = self._given(base, give=False)
        self.assertIn("below", cert.gap_text)
        cert.policy_ids = [(4, umbrella.id)]
        self.assertFalse(cert.gap_text)

    def test_expiry_cannot_outlast_the_policies(self):
        near = self._covered(date_end=self.today + relativedelta(months=2))
        far = self._held(name="Autre", date_end=self.today + relativedelta(months=11))
        # Between the two expiries: beyond the nearest one, refused.
        with self.assertRaises(ValidationError):
            self._given(near | far, give=False, date_end=self.today + relativedelta(months=6))

    def test_a_certified_policy_stays_correctable(self):
        policy = self._covered()
        cert = self._given(policy)
        policy.date_end = policy.date_end - relativedelta(months=1)
        self.env.flush_all()
        cert.action_withdraw()
        policy.date_end = policy.date_end - relativedelta(days=5)
        self.env.flush_all()

    def test_a_policy_not_held_cannot_be_certified(self):
        draft_policy = self._policy(name="Brouillon")
        cert = self._given(draft_policy, give=False)
        with self.assertRaisesRegex(UserError, "held and not expired"):
            cert.action_give()

    def test_each_site_keeps_its_certificate(self):
        policy = self._covered()
        site1 = self.env["res.partner"].create({"name": "Site 1", "parent_id": self.client.id})
        site2 = self.env["res.partner"].create({"name": "Site 2", "parent_id": self.client.id})
        first = self._given(policy, holder_id=site1.id, profile_id=False)
        self._given(policy, holder_id=site2.id, profile_id=False)
        self.assertEqual(first.state, "given")

    def test_renewal_given_ahead_is_measured_on_its_first_day(self):
        current = self._covered(date_end=self.today + relativedelta(days=10))
        renewal = self._covered(name="RC renouvelée", date_start=current.date_end,
                                date_end=current.date_end + relativedelta(years=1))
        cert = self._given(renewal)
        self.assertFalse(cert.gap_text)
        self.assertFalse(any("despite" in (m.body or "") for m in cert.message_ids))

    def test_no_gap_shown_before_policies_are_chosen(self):
        cert = self._given(self.Policy, give=False, document_ids=[])
        self.assertFalse(cert.gap_text)

    def test_missing_exchange_rate_is_said_not_guessed(self):
        clf = self.env["res.currency"].with_context(active_test=False).search([("name", "=", "CLF")], limit=1)
        if not clf:
            clf = self.env["res.currency"].create({"name": "XQA", "symbol": "XQ"})
        clf.active = True
        clf.rate_ids.unlink()
        self.req.line_ids.write({"currency_id": clf.id})
        cert = self._given(self._covered(), give=False)
        self.assertIn("no exchange rate", cert.gap_text)

    def test_umbrella_completes_the_aggregate_too(self):
        self.req.line_ids.write({"min_limit_occurrence": 0, "min_limit_aggregate": 5000000})
        base = self._covered()
        umbrella = self._held(name="Parapluie", coverage_ids=[(0, 0, {
            "coverage_type_id": self.env.ref("bf_insurance.coverage_type_umbrella").id,
            "limit_occurrence": 5000000, "limit_aggregate": 5000000,
        })])
        cert = self._given(base | umbrella, give=False)
        self.assertFalse(cert.gap_text)

    def test_give_refuses_expired_or_lapsed(self):
        policy = self._covered()
        cert = self._given(policy, give=False, date_end=self.today)
        with self.assertRaisesRegex(UserError, "already expired"):
            cert.action_give()

    def test_another_coverage_does_not_replace(self):
        self.company.bf_insurance_certificate_lead_days = 30
        auto = self.env.ref("bf_insurance.coverage_type_auto")
        auto_policy = self._held(name="Auto", date_end=self.today + relativedelta(days=10),
                                 coverage_ids=[(0, 0, {"coverage_type_id": auto.id, "limit_occurrence": 2000000})])
        auto_cert = self._given(auto_policy, profile_id=False)
        self.Issued._cron_check_given()
        self.assertEqual(len(auto_cert.activity_ids), 1)
        self._given(self._covered(), profile_id=False)
        self.assertEqual(auto_cert.state, "given")
        self.assertEqual(len(auto_cert.activity_ids), 1)

    def test_draft_can_be_dropped(self):
        cert = self._given(self._covered(), give=False)
        cert.with_user(self.user).action_withdraw()
        self.assertEqual(cert.state, "withdrawn")

    def test_archived_client_reminder_is_closed(self):
        self.company.bf_insurance_certificate_lead_days = 30
        cert = self._given(self._covered(date_end=self.today + relativedelta(days=10)))
        self.Issued._cron_check_given()
        self.assertTrue(cert.activity_ids)
        self.client.active = False
        self.Issued._cron_check_given()
        self.assertFalse(cert.activity_ids)

    def test_profile_of_another_company_refused(self):
        other = self.env["res.company"].create({"name": "Autre essai r"})
        foreign = self.env["bf.insurance.requirement.profile"].create({"name": "Autre", "company_id": other.id})
        with self.assertRaises(UserError):
            self._given(self._covered(), give=False, profile_id=foreign.id)

    def test_missing_coverage_is_a_gap(self):
        cert = self._given(self._covered(), give=False)
        self.req.line_ids = [(0, 0, {"coverage_type_id": self.eo.id})]
        cert.invalidate_recordset()
        self.assertIn("no policy in force", cert.gap_text)

    def test_give_needs_policies_and_the_document(self):
        policy = self._covered()
        with self.assertRaises(UserError):
            self._given(policy, document_ids=[])
        with self.assertRaises(UserError):
            self._given(self.Policy, document_ids=[(6, 0, self._doc().ids)])

    def test_given_is_frozen_and_kept(self):
        cert = self._given(self._covered())
        mine = cert.with_user(self.user)
        with self.assertRaisesRegex(UserError, "record of what the client received"):
            mine.date_end = self.today + relativedelta(days=1)
        with self.assertRaisesRegex(UserError, "record of what the client received|through its buttons"):
            mine.write({"state": "draft"})
        with self.assertRaisesRegex(UserError, "through its buttons"):
            mine.write({"state": "replaced"})
        with self.assertRaises(UserError):
            cert.document_ids.with_user(self.user).write({"datas": base64.b64encode(b"faux")})
        with self.assertRaises(UserError):
            cert.unlink()
        mine.keep_current = False

    def test_new_certificate_replaces_and_answers_the_reminder(self):
        self.company.bf_insurance_certificate_lead_days = 30
        policy = self._covered(date_end=self.today + relativedelta(days=10))
        old = self._given(policy)
        self.Issued._cron_check_given()
        self.Issued._cron_check_given()
        self.assertEqual(len(old.activity_ids), 1)
        renewal = self._covered(
            name="RC renouvelée", date_start=policy.date_end, date_end=policy.date_end + relativedelta(years=1)
        )
        self._given(renewal)
        self.assertEqual(old.state, "replaced")
        self.assertFalse(old.activity_ids)

    def test_no_reminder_when_no_longer_needed(self):
        self.company.bf_insurance_certificate_lead_days = 30
        policy = self._covered(date_end=self.today + relativedelta(days=10))
        kept = self._given(policy)
        kept.keep_current = False
        self.Issued._cron_check_given()
        self.assertFalse(kept.activity_ids)
        other = self._given(policy, holder_id=self.env["res.partner"].create({"name": "Client 2"}).id)
        self.Issued._cron_check_given()
        self.assertTrue(other.activity_ids)
        other.action_withdraw()
        self.assertFalse(other.activity_ids)
        self.assertEqual(other.state, "withdrawn")

    def test_gaps_are_kept_in_the_history_when_given(self):
        policy = self._held(coverage_ids=[(0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 1000000})])
        cert = self._given(policy)
        self.assertTrue(any("despite" in (m.body or "") for m in cert.message_ids))
