# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The screens of the module read English in English and French in French.

The source is English; the French lives in i18n/fr_CA.po. Without these tests
an empty fr_CA.po would pass: every other test reads the source. The French
already stored in the database by the upgrade is erased first, then the
catalogue is reloaded, so the tests measure the catalogue the module ships.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

MODULE = "bf_receipt_ca"


@tagged("post_install", "-at_install")
class TestLangueDeLInterface(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cr = cls.env.cr
        cr.execute(
            """UPDATE ir_model_fields f SET field_description = field_description - 'fr_CA'
                 FROM ir_model_data d
                WHERE d.model = 'ir.model.fields' AND d.res_id = f.id AND d.module = %s""",
            [MODULE],
        )
        cr.execute(
            """UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'
                 FROM ir_model_data d
                WHERE d.model = 'ir.model.fields.selection' AND d.res_id = s.id AND d.module = %s""",
            [MODULE],
        )
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms([MODULE], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()

    def _libelle(self, model, field, lang):
        return (
            self.env["ir.model.fields"].with_context(lang=lang)
            ._get(model, field).field_description
        )

    def test_libelles_de_la_fiche_societe(self):
        self.assertEqual(
            self._libelle("res.company", "charity_registration_number", "en_CA"),
            "Registration number (CRA)",
        )
        self.assertEqual(
            self._libelle("res.company", "charity_registration_number", "fr_CA"),
            "Numéro d'enregistrement (ARC)",
        )
        self.assertEqual(
            self._libelle("res.company", "receipt_place_of_issue", "fr_CA"),
            "Lieu de délivrance",
        )

    def test_etats_du_recu(self):
        field = self.env["donation.tax.receipt"]._fields["state"]
        fr = dict(field._description_selection(self.env(context={"lang": "fr_CA"})))
        en = dict(field._description_selection(self.env(context={"lang": "en_CA"})))
        self.assertEqual((fr["issued"], fr["cancelled"]), ("Émis", "Annulé"))
        self.assertEqual((en["issued"], en["cancelled"]), ("Issued", "Cancelled"))

    def test_le_refus_parle_la_langue_de_l_usager(self):
        partner = self.env["res.partner"].create({"name": "Donateur Refus"})
        receipt = self.env["donation.tax.receipt"].create({
            "amount": 10, "partner_id": partner.id, "type": "each",
            "company_id": self.env.company.id,
            "currency_id": self.env.company.currency_id.id,
        })
        receipt.state = "cancelled"
        for lang, attendu in (("fr_CA", "est déjà annulé"), ("en_CA", "is already cancelled")):
            with self.subTest(lang=lang), self.assertRaises(UserError) as refus:
                receipt.with_context(lang=lang).action_void()
            self.assertIn(attendu, str(refus.exception))
