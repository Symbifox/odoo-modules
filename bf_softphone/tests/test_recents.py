"""Onglet Récents : les appels de l'usager
seulement, numéro compris, même sans le groupe des archives d'appels."""

import time

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRecents(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tel = cls.env.ref("bf_softphone.group_softphone_user")
        base = cls.env.ref("base.group_user")
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.moi = Users.create({"name": "Récents Moi", "login": "recents.moi.essai@essai.invalid",
                                "groups_id": [(6, 0, [base.id, tel.id])]})
        cls.autre = Users.create({"name": "Récents Autre", "login": "recents.autre.essai@essai.invalid",
                                  "groups_id": [(6, 0, [base.id, tel.id])]})
        cls.sans = Users.create({"name": "Récents Sans", "login": "recents.sans.essai@essai.invalid",
                                 "groups_id": [(6, 0, [base.id])]})
        Call = cls.env["call.archive.call"].sudo()
        maintenant = int(time.time() * 1000)
        cls.mien, _c = Call._ingest_one(phone_raw="5145550142", owner_id=cls.moi.id,
                                        call_type="missed", date_ms=maintenant - 60000,
                                        duration=0, batch_id="softphone")
        cls.sien, _c = Call._ingest_one(phone_raw="5145550199", owner_id=cls.autre.id,
                                        call_type="incoming", date_ms=maintenant - 30000,
                                        duration=42, batch_id="softphone")

    def test_mes_appels_seulement_avec_le_numero(self):
        # Le membre du téléphone n'a PAS le groupe des archives d'appels.
        self.assertFalse(self.moi.has_group("bf_sms_archive.group_sms_user"))
        rows = self.env["res.users"].with_user(self.moi).softphone_recent_calls()
        ids = [r["id"] for r in rows]
        self.assertIn(self.mien.id, ids)
        self.assertNotIn(self.sien.id, ids)
        r = next(r for r in rows if r["id"] == self.mien.id)
        self.assertEqual(r["type"], "missed")
        self.assertIn("5145550142", r["number"].replace("+1", ""))

    def test_un_poste_reste_un_poste(self):
        Call = self.env["call.archive.call"].sudo()
        poste, _c = Call._ingest_one(phone_raw="1004", owner_id=self.moi.id, call_type="outgoing",
                                     date_ms=int(time.time() * 1000) - 5000, duration=3,
                                     batch_id="softphone")
        rows = self.env["res.users"].with_user(self.moi).softphone_recent_calls()
        r = next(r for r in rows if r["id"] == poste.id)
        self.assertEqual(r["number"], "1004")

    def test_hors_du_groupe_refuse(self):
        with self.assertRaises(AccessError):
            self.env["res.users"].with_user(self.sans).softphone_recent_calls()

    def test_limite_bornee(self):
        rows = self.env["res.users"].with_user(self.moi).softphone_recent_calls(limit="n'importe")
        self.assertTrue(len(rows) >= 1)
        self.assertLessEqual(len(self.env["res.users"].with_user(self.moi).softphone_recent_calls(limit=10**6)), 100)
