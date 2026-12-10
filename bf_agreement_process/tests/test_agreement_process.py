from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestAgreementProcess(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.partner = cls.env["res.partner"].create(
            {"name": "Client fictif", "is_company": True}
        )
        Process = cls.env["bf.process"]
        cls.covered = Process.create(
            {
                "name": "Facturer un client",
                "pool_name": "Client fictif",
                "partner_id": cls.partner.id,
            }
        )
        cls.other = Process.create(
            {
                "name": "Recruter",
                "pool_name": "Client fictif",
                "partner_id": cls.partner.id,
            }
        )
        cls.agreement = cls.env["bf.agreement"].create(
            {
                "title": "Entente",
                "partner_id": cls.partner.id,
                "process_ids": [(6, 0, cls.covered.ids)],
            }
        )

    def test_process_sees_its_agreements(self):
        self.assertEqual(self.covered.agreement_ids, self.agreement)
        self.assertEqual(self.covered.agreement_count, 1)
        self.assertEqual(self.other.agreement_count, 0)
        action = self.covered.action_view_agreements()
        self.assertEqual(
            self.env["bf.agreement"].search(action["domain"]), self.agreement
        )

    def test_risk_process_must_be_covered(self):
        Risk = self.env["bf.agreement.risk"]
        risk = Risk.create(
            {
                "agreement_id": self.agreement.id,
                "name": "Retard",
                "process_id": self.covered.id,
            }
        )
        self.assertEqual(risk.process_id, self.covered)
        with self.assertRaises(ValidationError):
            Risk.create(
                {
                    "agreement_id": self.agreement.id,
                    "name": "Hors portée",
                    "process_id": self.other.id,
                }
            )

    def test_processes_stay_editable_after_sending(self):
        self.agreement.document_file = "JVBERi0xLjQK"
        self.agreement.action_send()
        self.agreement.process_ids = [(4, self.other.id)]
        self.assertEqual(self.agreement.process_ids, self.covered | self.other)

    def test_agreement_user_without_process_maps(self):
        """An agreement user who does not see process maps still opens an
        agreement that covers some, and its risk register."""
        risk = self.env["bf.agreement.risk"].create(
            {
                "agreement_id": self.agreement.id,
                "name": "Retard",
                "process_id": self.covered.id,
            }
        )
        user = self.env["res.users"].create(
            {
                "name": "Usager sans cartes",
                "login": "sans.cartes@exemple.invalid",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("bf_agreement.group_bf_agreement_user").id,
                        ],
                    )
                ],
            }
        )
        agreement = self.agreement.with_user(user)
        self.assertNotIn("process_ids", agreement.fields_get())
        agreement.read()
        agreement.risk_ids.read()
        self.assertEqual(agreement.risk_ids, risk)
        views = self.env["bf.agreement"].with_user(user).get_views([(False, "form")])
        self.assertNotIn("process_ids", views["views"]["form"]["arch"])
        process_user = self.env["res.users"].create(
            {
                "name": "Usager des cartes",
                "login": "cartes@exemple.invalid",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("bf_process.group_bf_process_user").id,
                        ],
                    )
                ],
            }
        )
        self.covered.with_user(process_user).read()

    def test_copy_without_process_maps(self):
        self.env["bf.agreement.risk"].create(
            {
                "agreement_id": self.agreement.id,
                "name": "Retard",
                "process_id": self.covered.id,
            }
        )
        user = self.env["res.users"].create(
            {
                "name": "Copie sans cartes",
                "login": "copie.sans.cartes@exemple.invalid",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("bf_agreement.group_bf_agreement_user").id,
                        ],
                    )
                ],
            }
        )
        copy = self.agreement.with_user(user).copy()
        self.assertFalse(copy.sudo().process_ids)
        self.assertEqual(len(copy.risk_ids), 1)
        self.assertFalse(copy.risk_ids.sudo().process_id)
