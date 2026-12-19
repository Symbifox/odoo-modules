import base64

from dateutil.relativedelta import relativedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .test_policy import BfInsuranceCase


class CertificateCase(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.profile = cls.env.ref("bf_insurance.profile_subcontractor")
        cls.auto = cls.env.ref("bf_insurance.coverage_type_auto")
        cls.sub = cls.env["res.partner"].create({"name": "Électricité Exemple", "is_company": True})
        cls.sub.with_company(cls.company).bf_insurance_profile_id = cls.profile
        cls.Cert = cls.env["bf.insurance.certificate"]
        cls.user = new_test_user(
            cls.env, login="qa-cert-essai", groups="bf_insurance.group_bf_insurance_user",
            email="qa-cert@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def _doc(self):
        return self.env["ir.attachment"].create(
            {"name": "attestation.pdf", "datas": base64.b64encode(b"%PDF-1.4 test")}
        )

    def _cert(self, check=True, **vals):
        values = {
            "partner_id": self.sub.id,
            "user_id": self.responsible.id,
            "date_start": self.today - relativedelta(months=2),
            "date_end": self.today + relativedelta(months=10),
            "additional_insured": True,
            "waiver": True,
            "notice_days": 30,
            "line_ids": [
                (0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 2000000}),
                (0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1000000}),
            ],
            "document_ids": [(6, 0, self._doc().ids)],
        }
        values.update(vals)
        cert = self.Cert.create(values)
        if check:
            cert.action_check()
        return cert

    def _status(self):
        self.sub.invalidate_recordset()
        return self.sub.with_company(self.company).bf_insurance_status


@tagged("post_install", "-at_install")
class TestCertificates(CertificateCase):

    def test_missing_then_compliant(self):
        self.assertEqual(self._status(), "missing")
        self._cert()
        self.assertEqual(self._status(), "ok")

    def test_draft_certificate_does_not_count(self):
        self._cert(check=False)
        self.assertEqual(self._status(), "missing")

    def test_limit_too_low(self):
        cert = self._cert(line_ids=[
            (0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 1000000}),
            (0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1000000}),
        ])
        self.assertEqual(self._status(), "short")
        self.assertIn("below", cert.gap_text)

    def test_endorsement_missing(self):
        cert = self._cert(additional_insured=False)
        self.assertEqual(self._status(), "short")
        self.assertIn("additional insured", cert.gap_text)

    def test_expiring_and_expired(self):
        self.company.bf_insurance_certificate_lead_days = 30
        cert = self._cert(date_end=self.today + relativedelta(days=10))
        self.assertEqual(self._status(), "expiring")
        cert.sudo().date_end = self.today
        self.assertEqual(self._status(), "expired")

    def test_status_follows_the_company(self):
        other = self.env["res.company"].create({"name": "Autre essai c"})
        self.sub.with_company(other).bf_insurance_profile_id = self.profile
        self._cert()
        self.assertEqual(self._status(), "ok")
        self.sub.invalidate_recordset()
        # The certificate belongs to the first company: none in the other.
        self.assertEqual(self.sub.with_company(other).bf_insurance_status, "missing")

    def test_check_needs_lines_and_document(self):
        with self.assertRaises(UserError):
            self._cert(line_ids=[])
        with self.assertRaises(UserError):
            self._cert(document_ids=[])

    def test_checked_certificate_is_frozen(self):
        cert = self._cert()
        as_user = cert.with_user(self.user)
        with self.assertRaises(UserError):
            as_user.date_end = self.today + relativedelta(years=3)
        with self.assertRaises(UserError):
            as_user.line_ids[0].limit_occurrence = 9000000
        with self.assertRaises(UserError):
            as_user.write({"state": "draft"})
        with self.assertRaises(UserError):
            cert.unlink()
        as_user.note = "Relu avec le courtier"

    def test_state_not_writable_by_hand(self):
        cert = self._cert(check=False)
        with self.assertRaises(UserError):
            cert.with_user(self.user).write({"state": "checked"})
        with self.assertRaises(UserError):
            self.Cert.with_user(self.user).create({
                "partner_id": self.sub.id, "date_start": self.today,
                "date_end": self.today + relativedelta(years=1), "state": "checked",
            })

    def test_reminder_once_and_answered_by_new_certificate(self):
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=20))
        self.Cert._cron_check_certificates()
        self.Cert._cron_check_certificates()
        self.assertEqual(len(old.activity_ids), 1)
        self._cert(date_start=old.date_end, date_end=old.date_end + relativedelta(years=1))
        self.assertFalse(old.activity_ids)

    def test_kept_done_reminder_releases_its_link(self):
        """An activity type that keeps done activities archives them: the
        reminder link must not keep pointing to the archived one."""
        self.env.ref("mail.mail_activity_data_todo").keep_done = True
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=20))
        self.Cert._cron_check_certificates()
        old.activity_ids.action_feedback(feedback="vu")
        self.assertFalse(old.reminder_activity_id)
        self.Cert._cron_check_certificates()
        self.assertEqual(len(old.activity_ids), 1)

    def test_no_reminder_when_newer_certificate(self):
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=20))
        self._cert(date_end=self.today + relativedelta(years=1))
        self.Cert._cron_check_certificates()
        self.assertFalse(old.activity_ids)

    def test_follow_up_lists_partners_with_gaps(self):
        Partner = self.env["res.partner"].with_company(self.company)
        ok = Partner.create({"name": "Plomberie Exemple"})
        ok.bf_insurance_profile_id = self.profile
        self._cert(partner_id=ok.id)
        domain = Partner._action_bf_insurance_follow_up()["domain"]
        found = Partner.search(domain)
        self.assertIn(self.sub, found)
        self.assertNotIn(ok, found)

    def test_follow_up_action_runs_for_a_reader(self):
        action = self.env.ref("bf_insurance.action_bf_insurance_follow_up")
        result = action.with_user(self.user).with_company(self.company).run()
        self.assertEqual(result["res_model"], "res.partner")

    def test_partner_insurance_fields_hidden_without_group(self):
        basic = new_test_user(self.env, login="qa-basic-essai", groups="base.group_user",
                              company_id=self.company.id, company_ids=[(6, 0, [self.company.id])])
        with self.assertRaises(AccessError):
            self.sub.with_user(basic).read(["bf_insurance_status"])


    def test_line_cannot_move_to_a_checked_certificate(self):
        checked = self._cert(line_ids=[
            (0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 1000000}),
            (0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1000000}),
        ])
        draft = self._cert(check=False)
        with self.assertRaises(UserError):
            draft.line_ids[0].with_user(self.user).write({"certificate_id": checked.id})
        self.assertEqual(self._status(), "short")

    def test_proof_is_readable_by_a_colleague_and_frozen(self):
        doc = self.env["ir.attachment"].with_user(self.user).create(
            {"name": "attestation.pdf", "datas": base64.b64encode(b"%PDF-1.4 vraie")}
        )
        cert = self._cert(check=False, document_ids=[(6, 0, doc.ids)])
        cert = cert.with_user(self.user)
        cert.write({"document_ids": [(6, 0, doc.ids)]})
        self.assertEqual((doc.sudo().res_model, doc.sudo().res_id), (cert._name, cert.id))
        colleague = new_test_user(
            self.env, login="qa-coll-essai", groups="bf_insurance.group_bf_insurance_user",
            company_id=self.company.id, company_ids=[(6, 0, [self.company.id])],
        )
        doc.with_user(colleague).read(["name", "datas"])
        cert.action_check()
        with self.assertRaises(UserError):
            doc.with_user(self.user).write({"datas": base64.b64encode(b"%PDF falsifie")})
        with self.assertRaises(UserError):
            doc.with_user(self.user).unlink()
        with self.assertRaises(UserError):
            cert.write({"document_ids": [(5, 0, 0)]})

    def test_someone_elses_loose_file_is_not_adopted(self):
        loose = self.env["ir.attachment"].with_user(self.responsible).create(
            {"name": "autre.pdf", "datas": base64.b64encode(b"%PDF autre")}
        )
        cert = self._cert(check=False)
        with self.assertRaisesRegex(UserError, "another record"):
            cert.with_user(self.user).write({"document_ids": [(4, loose.id)]})
        self.assertFalse(loose.sudo().res_id)

    def test_reminder_rests_on_the_expiring_coverage(self):
        self.company.bf_insurance_certificate_lead_days = 30
        cgl_only = self._cert(line_ids=[(0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 2000000})])
        auto_only = self._cert(
            date_end=self.today + relativedelta(days=10),
            line_ids=[(0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1000000})],
        )
        self.assertEqual(self._status(), "expiring")
        self.Cert._cron_check_certificates()
        self.assertEqual(len(auto_only.activity_ids), 1)
        self.assertFalse(cgl_only.activity_ids)
        # An insufficient new certificate does not answer the reminder.
        self._cert(
            date_start=auto_only.date_end, date_end=auto_only.date_end + relativedelta(years=1),
            line_ids=[(0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1})],
        )
        self.assertEqual(len(auto_only.activity_ids), 1)
        self.assertEqual(self._status(), "expiring")

    def test_same_expiry_gives_one_reminder(self):
        self.company.bf_insurance_certificate_lead_days = 30
        end = self.today + relativedelta(days=20)
        a = self._cert(date_end=end)
        self.Cert._cron_check_certificates()
        b = self._cert(date_end=end)
        self.Cert._cron_check_certificates()
        self.Cert._cron_check_certificates()
        self.assertEqual(len(a.activity_ids) + len(b.activity_ids), 1)

    def test_renewal_received_ahead_settles_the_partner(self):
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=10))
        self.assertEqual(self._status(), "expiring")
        self._cert(date_start=old.date_end, date_end=old.date_end + relativedelta(years=1))
        self.assertEqual(self._status(), "ok")
        Partner = self.env["res.partner"].with_company(self.company)
        self.assertNotIn(self.sub, Partner.search(Partner._action_bf_insurance_follow_up()["domain"]))

    def test_removing_requirements_closes_the_reminder(self):
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=10))
        self.Cert._cron_check_certificates()
        self.assertTrue(old.activity_ids)
        self.sub.with_company(self.company).bf_insurance_profile_id = False
        self.Cert._cron_check_certificates()
        self.assertFalse(old.activity_ids)

    def test_reminder_goes_to_an_administrator_when_responsible_is_archived(self):
        self.company.bf_insurance_certificate_lead_days = 30
        admin = new_test_user(
            self.env, login="qa-admin-cert-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-admin-cert@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        old = self._cert(date_end=self.today + relativedelta(days=10))
        self.responsible.active = False
        self.Cert._cron_check_certificates()
        self.assertEqual(old.activity_ids.user_id, admin)

    def test_requirement_in_another_currency_is_converted(self):
        foreign = self.env.ref("base.EUR")
        if foreign == self.company.currency_id:
            foreign = self.env.ref("base.USD")
        foreign.active = True
        self.assertNotEqual(foreign, self.company.currency_id)
        foreign.rate_ids.unlink()
        # 0.5 unit of the foreign currency per unit of the company currency.
        self.env["res.currency.rate"].create(
            {"currency_id": foreign.id, "rate": 0.5, "company_id": self.company.id, "name": "2000-01-01"}
        )
        line = self.profile.line_ids.filtered(lambda ln: ln.coverage_type_id == self.cgl)
        line.write({"currency_id": foreign.id, "min_limit_occurrence": 2000000})
        cert = self._cert()
        # 2 M in the foreign currency is 4 M in the company's: 2 M is short.
        self.assertEqual(self._status(), "short", cert.gap_text)

    def test_insufficient_certificate_alone_raises_no_reminder(self):
        self.company.bf_insurance_certificate_lead_days = 30
        cert = self._cert(additional_insured=False)
        self.Cert._cron_check_certificates()
        self.assertEqual(self._status(), "short")
        self.assertFalse(cert.activity_ids)

    def test_proof_adopted_when_a_user_records_the_certificate(self):
        doc = self.env["ir.attachment"].with_user(self.user).create(
            {"name": "attestation.pdf", "datas": base64.b64encode(b"%PDF-1.4 usager")}
        )
        cert = self.Cert.with_user(self.user).create({
            "partner_id": self.sub.id,
            "date_start": self.today,
            "date_end": self.today + relativedelta(years=1),
            "line_ids": [(0, 0, {"coverage_type_id": self.cgl.id, "limit_occurrence": 2000000})],
            "document_ids": [(6, 0, doc.ids)],
        })
        self.assertEqual((doc.sudo().res_model, doc.sudo().res_id), (cert._name, cert.id))

    def test_a_file_of_another_record_cannot_be_linked(self):
        other = self._cert(check=False)
        theirs = other.document_ids
        mine = self._cert(check=False)
        with self.assertRaisesRegex(UserError, "another record"):
            mine.with_user(self.user).write({"document_ids": [(4, theirs.id)]})

    def test_a_frozen_proof_cannot_be_made_public(self):
        cert = self._cert()
        with self.assertRaises(UserError):
            cert.document_ids.with_user(self.user).write({"public": True})

    def test_storage_migration_rewrites_the_same_bytes(self):
        cert = self._cert()
        doc = cert.document_ids.with_user(self.user)
        doc.write({"raw": doc.sudo().raw, "mimetype": doc.sudo().mimetype})
        with self.assertRaises(UserError):
            doc.write({"raw": b"%PDF autre contenu"})

    def test_a_contact_certificate_counts_for_its_company(self):
        contact = self.env["res.partner"].create({"name": "Jean Contact", "parent_id": self.sub.id})
        self._cert(partner_id=contact.id)
        self.assertEqual(self._status(), "ok")
        self.assertEqual(contact.with_company(self.company).bf_insurance_status, "ok")

    def test_archived_partner_reminder_is_closed(self):
        self.company.bf_insurance_certificate_lead_days = 30
        old = self._cert(date_end=self.today + relativedelta(days=10))
        self.Cert._cron_check_certificates()
        self.assertTrue(old.activity_ids)
        self.sub.active = False
        self.Cert._cron_check_certificates()
        self.assertFalse(old.activity_ids)


@tagged("post_install", "-at_install")
class TestSubcontracts(CertificateCase):
    def _subcontract(self, **vals):
        values = {
            "name": "Électricité, 125 rue Principale",
            "partner_id": self.sub.id,
            "user_id": self.responsible.id,
            "date_start": self.today - relativedelta(months=2),
            "date_end": self.today - relativedelta(days=1),
        }
        values.update(vals)
        return self.env["bf.insurance.subcontract"].with_company(self.company).create(values)

    def test_cnesst_required_from_profile(self):
        self.assertTrue(self._subcontract().cnesst_required)
        other = self.env["res.partner"].create({"name": "Sans exigence"})
        self.assertFalse(self._subcontract(partner_id=other.id).cnesst_required)

    def test_close_needs_the_end_of_contract_attestation(self):
        sub = self._subcontract()
        sub.action_start()
        with self.assertRaises(UserError):
            sub.action_close()
        sub.write({"cnesst_attestation_number": "123456", "cnesst_attestation_date": self.today})
        with self.assertRaises(UserError):
            sub.action_close()  # the document is the proof
        sub.cnesst_document_ids = [(6, 0, self._doc().ids)]
        sub.action_close()
        self.assertEqual(sub.state, "closed")
        with self.assertRaises(UserError):
            sub.with_user(self.user).cnesst_required = False

    def test_compliance_check_alone_does_not_close(self):
        sub = self._subcontract(compliance_check_date=self.today - relativedelta(months=3))
        sub.action_start()
        with self.assertRaises(UserError):
            sub.action_close()

    def test_attestation_cannot_predate_contract(self):
        sub = self._subcontract()
        with self.assertRaises(ValidationError):
            sub.cnesst_attestation_date = sub.date_start - relativedelta(days=1)

    def test_end_of_contract_reminder_once(self):
        sub = self._subcontract()
        sub.action_start()
        Sub = self.env["bf.insurance.subcontract"]
        Sub._cron_end_of_contract()
        Sub._cron_end_of_contract()
        self.assertEqual(len(sub.activity_ids), 1)
        sub.write({"cnesst_attestation_number": "1", "cnesst_attestation_date": self.today,
                   "cnesst_document_ids": [(6, 0, self._doc().ids)]})
        sub.action_close()
        self.assertFalse(sub.activity_ids)

    def test_state_not_writable_by_hand(self):
        sub = self._subcontract()
        with self.assertRaises(UserError):
            sub.with_user(self.user).write({"state": "closed"})

    def _close(self, sub):
        sub.write({"cnesst_attestation_number": "1", "cnesst_attestation_date": self.today,
                   "cnesst_document_ids": [(6, 0, self._doc().ids)]})
        sub.action_close()

    def test_closed_subcontract_is_frozen(self):
        sub = self._subcontract()
        sub.action_start()
        self._close(sub)
        mine = sub.with_user(self.user)
        for vals in ({"cnesst_attestation_number": False}, {"cnesst_document_ids": [(5, 0, 0)]},
                     {"partner_id": self.env["res.partner"].create({"name": "Autre"}).id}):
            with self.assertRaises(UserError):
                mine.write(vals)
        with self.assertRaises(UserError):
            sub.cnesst_document_ids.with_user(self.user).unlink()
        mine.description = "Travaux livrés"

    def test_unchecking_does_not_lift_the_requirement(self):
        sub = self._subcontract()
        sub.action_start()
        sub.with_user(self.user).cnesst_required = False
        with self.assertRaises(UserError):
            sub.with_user(self.user).action_close()

    def test_profile_set_after_creation_still_requires(self):
        other = self.env["res.partner"].create({"name": "Profil tardif"})
        sub = self._subcontract(partner_id=other.id)
        self.assertFalse(sub.cnesst_required)
        other.with_company(self.company).bf_insurance_profile_id = self.profile
        sub.action_start()
        self.env["bf.insurance.subcontract"]._cron_end_of_contract()
        self.assertEqual(len(sub.activity_ids), 1)
        with self.assertRaises(UserError):
            sub.action_close()

    def test_only_an_administrator_waives(self):
        sub = self._subcontract()
        sub.action_start()
        with self.assertRaises(UserError):
            sub.with_user(self.user).cnesst_waiver_reason = "Travailleur autonome sans employés"
        admin = new_test_user(
            self.env, login="qa-admin-sub-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-admin-sub@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        sub.with_user(admin).cnesst_waiver_reason = "Travailleur autonome sans employés"
        sub.with_user(self.user).action_close()
        self.assertEqual(sub.state, "closed")

    def test_partner_status_read_in_the_subcontract_company(self):
        sub = self._subcontract()
        self._cert()
        other = self.env["res.company"].create({"name": "Autre essai s"})
        self.env.user.company_ids |= other
        seen = sub.with_context(allowed_company_ids=[other.id, self.company.id])
        seen.invalidate_recordset()
        self.assertEqual(seen.partner_status, "ok")

    def test_closed_subcontract_cannot_be_deleted(self):
        sub = self._subcontract()
        sub.action_start()
        self._close(sub)
        admin = new_test_user(
            self.env, login="qa-admin-del-essai", groups="bf_insurance.group_bf_insurance_manager",
            company_id=self.company.id, company_ids=[(6, 0, [self.company.id])],
        )
        with self.assertRaises(UserError):
            sub.with_user(admin).unlink()
        self.assertTrue(sub.cnesst_document_ids.exists())

    def test_a_contact_of_the_subcontractor_still_requires_the_attestation(self):
        contact = self.env["res.partner"].create({"name": "Jean Contact", "parent_id": self.sub.id})
        sub = self._subcontract(partner_id=contact.id)
        self.assertTrue(sub.cnesst_required)
        sub.cnesst_required = False
        sub.action_start()
        self.assertTrue(sub.cnesst_needed)
        with self.assertRaises(UserError):
            sub.with_user(self.user).action_close()

    def test_subcontractor_is_fixed_once_started(self):
        sub = self._subcontract()
        sub.action_start()
        other = self.env["res.partner"].create({"name": "Sans exigence 2"})
        with self.assertRaises(UserError):
            sub.with_user(self.user).partner_id = other

    def test_copy_carries_neither_waiver_nor_attestation(self):
        sub = self._subcontract(cnesst_waiver_reason="Autonome", cnesst_attestation_number="9",
                                cnesst_attestation_date=self.today)
        dup = sub.copy()
        self.assertFalse(dup.cnesst_waiver_reason or dup.cnesst_attestation_number or dup.cnesst_attestation_date)
