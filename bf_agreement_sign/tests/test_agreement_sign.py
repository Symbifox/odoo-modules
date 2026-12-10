from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestAgreementSign(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.client = cls.env["res.partner"].create(
            {"name": "Client fictif", "is_company": True, "email": "c@example.com"}
        )
        cls.signatory = cls.env["res.partner"].create(
            {
                "name": "Personne signataire",
                "parent_id": cls.client.id,
                "email": "s@example.com",
            }
        )

    def _agreement(self, **vals):
        return self.env["bf.agreement"].create(
            dict(
                {
                    "title": "Entente",
                    "partner_id": self.client.id,
                    "partner_signatory_id": self.signatory.id,
                    "document_file": "JVBERi0xLjQK",
                    "document_filename": "entente-preparee.pdf",
                },
                **vals,
            )
        )

    def _request(self, agreement, **vals):
        return self.env["bf.sign.request"].create(
            dict(
                {
                    "name": "ESSAI-ENTENTE",
                    "res_model": "bf.agreement",
                    "res_id": agreement.id,
                },
                **vals,
            )
        )

    def test_hooks(self):
        agreement = self._agreement()
        self.assertEqual(agreement._sign_document_file(), agreement.document_file)
        self.assertEqual(agreement._sign_document_filename(), "entente-preparee.pdf")
        signers = agreement._sign_default_signers()
        self.assertEqual([s["partner_id"] for s in signers], [self.signatory.id])
        agreement.partner_signatory_id = False
        self.assertEqual(
            agreement._sign_default_signers()[0]["partner_id"], self.client.id
        )
        self.assertTrue(self.env.ref(agreement._sign_report_ref()))

    def test_clauses_without_pdf_use_the_report(self):
        agreement = self._agreement(document_file=False)
        self.assertIsNone(agreement._sign_document_file())
        self.assertEqual(
            agreement._sign_document_filename(),
            agreement.name.replace("/", "-") + ".pdf",
        )

    def test_send_for_signature_marks_sent_and_opens_request(self):
        agreement = self._agreement()
        action = agreement.action_send_for_signature()
        self.assertEqual(agreement.state, "sent")
        request = self.env["bf.sign.request"].browse(action["res_id"])
        self.assertEqual(
            (request.res_model, request.res_id), ("bf.agreement", agreement.id)
        )
        self.assertEqual(agreement.sign_request_count, 1)

    def test_send_for_signature_checks_like_mark_as_sent(self):
        agreement = self._agreement(document_file=False)
        with self.assertRaises(UserError):
            agreement.action_send_for_signature()
        self.assertEqual(agreement.state, "draft")

    def test_signed_agreement_cannot_go_to_signature(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement.action_mark_signed()
        with self.assertRaises(UserError):
            agreement.action_send_for_signature()

    def test_signature_marks_signed_not_in_force(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement._sign_on_signed(
            self._request(agreement, signed_on="2026-11-20 15:00:00")
        )
        self.assertEqual(agreement.state, "signed")
        self.assertEqual(str(agreement.date_signed), "2026-11-20")
        self.assertFalse(agreement.activity_ids)

    def test_late_signature_does_not_move_the_agreement(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement.action_mark_signed()
        agreement.action_activate()
        agreement._sign_on_signed(self._request(agreement))
        self.assertEqual(agreement.state, "active")

    def test_refusal_leaves_it_sent(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement._sign_on_refused(self._request(agreement), self.signatory, "Prix")
        self.assertEqual(agreement.state, "sent")
        self.assertIn("Prix", agreement.message_ids[0].body)

    def test_refusal_reason_ending_with_a_period(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement._sign_on_refused(
            self._request(agreement), self.signatory, "Le montant ne convient pas."
        )
        body = str(agreement.message_ids[0].body)
        self.assertIn("Le montant ne convient pas", body)
        self.assertNotIn("..", body)
