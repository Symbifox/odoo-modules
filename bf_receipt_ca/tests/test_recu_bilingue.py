# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The official receipt is French, always; an English-speaking donor also gets
an English page after it (Charter of the French Language, s. 57).

The receipt's wording is fixed (models/receipt_labels.py, `t-translation="off"`):
whoever prints it, and whatever languages the database has, the French page
reads the same. These tests pin each of those promises.
"""
from odoo import fields
from odoo.tests import TransactionCase, tagged

REPORT = "donation_base.report_donation_tax_receipt"


@tagged("post_install", "-at_install")
class TestRecuBilingue(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.company = cls.env.company
        cls.company.charity_cra_url = "canada.ca/organismesdebienfaisance"
        cls.Receipt = cls.env["donation.tax.receipt"]

    def _recu(self, lang):
        partner = self.env["res.partner"].create(
            {"name": "Donateur Essai %s" % (lang or "sans langue"), "lang": lang}
        )
        return self.Receipt.create(
            {
                "date": fields.Date.today(),
                "donation_date": fields.Date.today(),
                "amount": 150,
                "advantage_amount": 20,
                "partner_id": partner.id,
                "company_id": self.company.id,
                "currency_id": self.company.currency_id.id,
                "type": "each",
            }
        )

    def _html(self, receipt, printer_lang="fr_CA"):
        Report = self.env["ir.actions.report"].with_context(lang=printer_lang)
        return Report._render_qweb_html(REPORT, receipt.ids)[0].decode()

    def test_un_donateur_francophone_recoit_le_recu_francais_seul(self):
        receipt = self._recu("fr_CA")
        self.assertEqual(receipt.bf_receipt_lang(), "fr")
        html = self._html(receipt)
        self.assertIn("Reçu officiel", html)
        self.assertIn("Montant admissible du don aux fins de", html)
        self.assertIn("canada.ca/organismesdebienfaisance", html)
        self.assertNotIn("Official receipt", html)
        self.assertNotIn("charities-giving", html)

    def test_un_donateur_sans_langue_recoit_le_francais(self):
        receipt = self._recu(False)
        self.assertEqual(receipt.bf_receipt_lang(), "fr")
        self.assertNotIn("Official receipt", self._html(receipt))

    def test_un_donateur_anglophone_recoit_le_francais_puis_l_anglais(self):
        receipt = self._recu("en_CA")
        self.assertEqual(receipt.bf_receipt_lang(), "en")
        html = self._html(receipt)
        self.assertIn("Reçu officiel", html)
        self.assertIn("Official receipt", html)
        self.assertLess(
            html.index("Reçu officiel"), html.index("Official receipt"),
            "the French page comes first",
        )
        self.assertIn("Eligible amount of gift for tax purposes", html)
        self.assertIn("English version of official receipt %s" % receipt.number, html)
        self.assertIn("canada.ca/charities-giving", html)
        self.assertIn("canada.ca/organismesdebienfaisance", html)
        self.assertEqual(html.count('class="page"'), 2)

    def test_le_recu_ne_se_traduit_pas_selon_l_imprimeur(self):
        """An English-speaking employee printing a French donor's receipt still
        gets the French receipt; a French-speaking one printing an English
        donor's receipt still gets the English page."""
        self.assertNotIn("Official receipt", self._html(self._recu("fr_CA"), "en_CA"))
        self.assertIn("Official receipt", self._html(self._recu("en_CA"), "fr_CA"))

    def test_une_adresse_arc_saisie_par_l_organisme_est_gardee(self):
        self.company.charity_cra_url = "exemple.org/recus"
        receipt = self._recu("en_CA")
        self.assertEqual(receipt.bf_receipt_labels("en")["cra_url"], "exemple.org/recus")
        self.assertEqual(receipt.bf_receipt_labels("fr")["cra_url"], "exemple.org/recus")

    def test_le_courriel_suit_la_langue_du_donateur(self):
        template = self.env.ref("donation_base.tax_receipt_email_template")
        for lang, attendu, absent in (
            ("en_CA", "Thank you very much for your donation", "Merci sincèrement"),
            ("fr_CA", "Merci sincèrement de votre don", "Thank you very much"),
        ):
            with self.subTest(lang=lang):
                receipt = self._recu(lang)
                corps = template._render_field("body_html", receipt.ids)[receipt.id]
                sujet = template._render_field("subject", receipt.ids)[receipt.id]
                self.assertIn(attendu, corps)
                self.assertNotIn(absent, corps)
                if lang == "en_CA":
                    self.assertIn("Official receipt", sujet)
                    self.assertIn("La version française de votre reçu officiel", corps)
                else:
                    self.assertIn("Reçu officiel", sujet)
