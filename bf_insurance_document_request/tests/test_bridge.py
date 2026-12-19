from unittest.mock import patch

from odoo.addons.bf_document_request.models.bf_document_request import (
    BfDocumentRequest as Base,
)
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestBridge(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Société pont essai"})
        cls.env.user.company_ids |= cls.company
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id], lang="en_US"))
        if not cls.env["secure.transfer.brand"].search([]):
            cls.env["secure.transfer.brand"].create({"name": "Marque d'essai"})
        cls.user = new_test_user(
            cls.env, login="qa-pont-essai",
            groups="bf_insurance.group_bf_insurance_user,bf_securetransfer.group_securetransfer_user",
            email="qa-pont@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Toiture Exemple", "email": "toiture@example.com"}
        )

    def test_ask_prepares_a_draft_request_for_a_proof_of_insurance(self):
        action = self.partner.with_user(self.user).action_bf_insurance_ask_certificate()
        request = self.env["bf.document.request"].browse(action["res_id"])
        self.assertEqual(request.state, "draft")
        self.assertEqual(request.partner_id, self.partner)
        self.assertTrue(request.bf_insurance_certificate_request)
        self.assertEqual(
            request.line_ids.document_type_id,
            self.env.ref("bf_document_request.doc_type_insurance"),
        )
        self.assertFalse(request.sent_at)

    def _asked(self):
        action = self.partner.with_user(self.user).action_bf_insurance_ask_certificate()
        return self.env["bf.document.request"].browse(action["res_id"])

    def test_upload_gives_the_requester_one_activity(self):
        request = self._asked()
        # The base's own work (storage, transfer) is not what is tested here:
        # the override of _submit, the hook the public page calls, is.
        with patch.object(Base, "_submit", return_value=True):
            request.sudo()._submit()
            request.sudo()._submit()
        self.assertEqual(request.activity_ids.user_id, self.user)
        self.assertEqual(len(request.activity_ids), 1)
        # A request that is not about insurance gets nothing.
        other = self.env["bf.document.request"].create({"partner_id": self.partner.id})
        with patch.object(Base, "_submit", return_value=True):
            other.sudo()._submit()
        self.assertFalse(other.activity_ids)

    def test_recording_the_certificate_closes_the_activity(self):
        request = self._asked()
        with patch.object(Base, "_submit", return_value=True):
            request.sudo()._submit()
        self.env["bf.insurance.certificate"].with_user(self.user).create({
            "partner_id": self.partner.id,
            "date_start": "2026-01-01",
            "date_end": "2027-01-01",
        })
        self.assertFalse(request.activity_ids)

    def test_archived_requester_falls_back_to_an_administrator(self):
        # An administrator who cannot open document requests is passed over.
        new_test_user(
            self.env, login="qa-pont-admin0-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-pont-admin0@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        admin = new_test_user(
            self.env, login="qa-pont-admin-essai",
            groups="bf_insurance.group_bf_insurance_manager,bf_securetransfer.group_securetransfer_user",
            email="qa-pont-admin@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        request = self._asked()
        self.user.active = False
        with patch.object(Base, "_submit", return_value=True):
            request.sudo()._submit()
        self.assertEqual(request.activity_ids.user_id, admin)

    def test_company_certificate_closes_a_request_to_its_contact(self):
        company_partner = self.env["res.partner"].create({"name": "Toiture inc.", "is_company": True})
        self.partner.parent_id = company_partner
        request = self._asked()
        request.sudo().company_id = False
        with patch.object(Base, "_submit", return_value=True):
            request.sudo()._submit()
        self.assertTrue(request.activity_ids)
        self.env["bf.insurance.certificate"].with_user(self.user).create({
            "partner_id": company_partner.id,
            "date_start": "2026-01-01",
            "date_end": "2027-01-01",
        })
        self.assertFalse(request.activity_ids)

    def test_kept_done_recording_activity_releases_its_link(self):
        self.env.ref("mail.mail_activity_data_todo").keep_done = True
        request = self._asked()
        with patch.object(Base, "_submit", return_value=True):
            request.sudo()._submit()
        activity = request.bf_insurance_activity_id
        self.assertTrue(activity)
        activity.action_feedback(feedback="vu")
        self.assertFalse(request.bf_insurance_activity_id)
