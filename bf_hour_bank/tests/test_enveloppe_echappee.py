# -*- coding: utf-8 -*-
"""L'enveloppe du courriel échappe ce qu'elle lit sur la société.

Le gabarit était formaté PUIS enveloppé dans Markup : le nom, le site et les
couleurs de la société y entraient tels quels.
"""
from markupsafe import Markup

from odoo.tests import TransactionCase, tagged

PIEGE = '"><script>alert(1)</script>'


@tagged("post_install", "-at_install")
class TestEnveloppeEchappee(TransactionCase):

    def _corps(self, interieur=Markup("<p>Bonjour <b>x</b></p>")):
        return str(self.env["hour.bank.send.wizard"]._wrap_branded_body(interieur))

    def test_valeurs_de_la_societe_echappees(self):
        societe = self.env.company
        valeurs = {
            "name": "Dupont & Fils " + PIEGE,
            "email": "a" + PIEGE + "@exemple.test",
            "phone": "555 " + PIEGE,
            "website": "https://exemple.test/" + PIEGE,
        }
        for champ in ("report_brand_primary", "report_brand_dark"):
            if champ in societe:
                valeurs[champ] = "red;" + PIEGE
        if "brand_privacy_url" in societe:
            valeurs["brand_privacy_url"] = "https://exemple.test/vie-privee" + PIEGE
        societe.write(valeurs)
        corps = self._corps()
        self.assertNotIn("<script>", corps)
        self.assertNotIn('"><script', corps)
        self.assertIn("&lt;script&gt;", corps)
        self.assertIn("Dupont &amp; Fils", corps)
        # Le corps du message est du HTML : il passe tel quel, pas échappé.
        self.assertIn("<p>Bonjour <b>x</b></p>", corps)

    def test_liens_et_balisage_du_gabarit_intacts(self):
        societe = self.env.company
        societe.write({"email": "service@exemple.test", "phone": "555-555-0100"})
        corps = self._corps()
        self.assertIn('href="mailto:service@exemple.test"', corps)
        self.assertIn('href="tel:555-555-0100"', corps)
        # Rien du gabarit lui-même n'a été échappé une seconde fois.
        self.assertNotIn("&lt;a href", corps)
        self.assertNotIn("&lt;table", corps)
        self.assertNotIn("&lt;span", corps)

    def test_corps_texte_brut_garde_le_comportement(self):
        # Un appelant qui passe une chaîne de HTML (pas un Markup) la voit
        # rendue comme avant le correctif : le corps est de confiance.
        self.assertIn("<p>brut</p>", self._corps("<p>brut</p>"))
        self.assertIn("<table", self._corps(""))
