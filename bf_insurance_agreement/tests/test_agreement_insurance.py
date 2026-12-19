from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.bf_insurance.tests.test_policy import BfInsuranceCase


@tagged("post_install", "-at_install")
class TestAgreementInsurance(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = cls.env["res.partner"].create({"name": "Client entente", "is_company": True})
        cls.req = cls.env["bf.insurance.requirement.profile"].create({
            "name": "Exigence d'entente",
            "line_ids": [(0, 0, {"coverage_type_id": cls.cgl.id, "min_limit_occurrence": 2000000})],
        })
        cls.agreement_user = new_test_user(
            cls.env, login="qa-entente-essai",
            groups="bf_agreement.group_bf_agreement_user",
            email="qa-entente@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def _agreement(self, **vals):
        values = {
            "title": "Entente avec assurance",
            "partner_id": self.client.id,
            "document_file": "JVBERi0xLjQK",
            "document_filename": "entente.pdf",
            "insurance_required": True,
            "bf_insurance_profile_id": self.req.id,
            "company_id": self.company.id,
        }
        values.update(vals)
        return self.env["bf.agreement"].create(values)

    def _in_force(self, agreement):
        agreement.action_send()
        agreement.action_mark_signed()
        agreement.action_activate()

    def test_gap_shown_until_a_policy_covers_it(self):
        agreement = self._agreement()
        self.assertIn("no policy in force", agreement.bf_insurance_gap_text)
        self._policy().action_activate()
        agreement.invalidate_recordset()
        self.assertFalse(agreement.bf_insurance_gap_text)

    def test_requirements_frozen_once_sent(self):
        agreement = self._agreement()
        agreement.action_send()
        with self.assertRaises(UserError):
            agreement.bf_insurance_profile_id = False

    def test_in_force_prepares_one_certificate_to_obtain(self):
        agreement = self._agreement()
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        self._in_force(agreement)
        certs = self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        self.assertEqual(len(certs), 1)
        self.assertEqual(certs.state, "draft")
        self.assertEqual(certs.holder_id, self.client)
        self.assertEqual(len(certs.activity_ids), 1)
        agreement._bf_insurance_prepare_certificate()
        self.assertEqual(
            self.env["bf.insurance.certificate.issued"].search_count([("agreement_id", "=", agreement.id)]), 1
        )

    def test_agreement_user_without_insurance_reads_the_agreement(self):
        agreement = self._agreement()
        as_user = agreement.with_user(self.agreement_user)
        as_user.read(["bf_insurance_profile_id", "bf_insurance_gap_text"])
        self.assertTrue(as_user.bf_insurance_profile_id.display_name)
        # In force by a user without insurance rights: an insurance
        # administrator of the company gets the certificate to obtain.
        admin = new_test_user(
            self.env, login="qa-entente-admin-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-entente-admin@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        agreement.action_send()
        agreement.action_mark_signed()
        as_user.action_activate()
        cert = self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        self.assertEqual(cert.user_id, admin)

    def test_no_requirements_no_certificate(self):
        agreement = self._agreement(bf_insurance_profile_id=False)
        self._in_force(agreement)
        self.assertFalse(
            self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        )

    def test_giving_closes_the_obtain_activity(self):
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        agreement = self._agreement()
        self._in_force(agreement)
        cert = self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        policy = self._policy()
        policy.action_activate()
        doc = self.env["ir.attachment"].create({"name": "a.pdf", "datas": "JVBERi0xLjQK"})
        cert.write({"policy_ids": [(6, 0, policy.ids)], "document_ids": [(6, 0, doc.ids)]})
        cert.action_give()
        self.assertFalse(cert.activity_ids)

    def test_unchecking_insurance_drops_the_requirements(self):
        agreement = self._agreement()
        agreement.insurance_required = False
        self.assertFalse(agreement.bf_insurance_profile_id)
        self.assertFalse(agreement.bf_insurance_gap_text)
        self._in_force(agreement)
        self.assertFalse(
            self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        )

    def test_ended_agreement_releases_its_certificates(self):
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        agreement = self._agreement()
        self._in_force(agreement)
        agreement.action_close()
        cert = self.env["bf.insurance.certificate.issued"].search([("agreement_id", "=", agreement.id)])
        self.assertEqual(cert.state, "withdrawn")
        self.assertFalse(cert.activity_ids)

    def test_no_second_certificate_to_obtain_for_the_client(self):
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        first = self._agreement()
        self._in_force(first)
        second = self._agreement(title="Deuxième entente")
        self._in_force(second)
        self.assertEqual(
            self.env["bf.insurance.certificate.issued"].search_count(
                [("commercial_holder_id", "=", self.client.id), ("state", "=", "draft")]
            ),
            1,
        )

    def test_profile_of_another_company_refused(self):
        other = self.env["res.company"].create({"name": "Autre essai e"})
        foreign = self.env["bf.insurance.requirement.profile"].create({"name": "Autre B", "company_id": other.id})
        with self.assertRaises(UserError):
            self._agreement(bf_insurance_profile_id=foreign.id)

    def test_requirements_imply_insurance_required(self):
        agreement = self._agreement(insurance_required=False, bf_insurance_profile_id=False)
        agreement.bf_insurance_profile_id = self.req
        self.assertTrue(agreement.insurance_required)

    def test_ending_one_agreement_keeps_what_another_needs(self):
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        first = self._agreement()
        self._in_force(first)
        second = self._agreement(title="Relais")
        self._in_force(second)
        first.action_close()
        cert = self.env["bf.insurance.certificate.issued"].search([("holder_id", "=", self.client.id)])
        self.assertEqual(cert.state, "draft")
        self.assertEqual(cert.agreement_id, second)

    def test_ending_the_relay_keeps_the_certificate_for_the_first(self):
        self.responsible.groups_id |= self.env.ref("bf_insurance.group_bf_insurance_manager")
        policy = self._policy()
        policy.action_activate()
        Issued = self.env["bf.insurance.certificate.issued"]

        def give(cert):
            doc = self.env["ir.attachment"].create({"name": "a.pdf", "datas": "JVBERi0xLjQK"})
            cert.write({"policy_ids": [(6, 0, policy.ids)], "document_ids": [(6, 0, doc.ids)]})
            cert.action_give()

        first = self._agreement()
        self._in_force(first)
        give(Issued.search([("agreement_id", "=", first.id)]))
        second = self._agreement(title="Relais")
        self._in_force(second)
        give(Issued.search([("agreement_id", "=", second.id)]))
        second.action_close()
        current = Issued.search([("holder_id", "=", self.client.id), ("state", "=", "given")])
        self.assertEqual(len(current), 1)
        self.assertEqual(current.agreement_id, first)
