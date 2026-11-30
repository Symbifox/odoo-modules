# -*- coding: utf-8 -*-
"""L'enveloppe du courriel échappe ce qu'elle lit sur la société.

Le gabarit était formaté PUIS enveloppé dans Markup : le nom, le site et les
couleurs de la société y entraient tels quels. Le site et les couleurs sont
de plus filtrés sur leur forme.

Depuis la 18.0.1.18.1, l'enveloppe est la mise en page commune des courriels maison : le
site, le logo, les liens légaux et la couleur foncée sont ceux de
`bluefox_branding.bf_mail_layout`, qui les filtre (`res.company._bf_url_sure`,
`_bf_couleur_sure`). Ces essais lisent le courriel ENTIER, tel qu'il part.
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

    def test_site_et_couleurs_hors_forme_ecartes(self):
        # Échapper ne suffit pas dans un attribut : `javascript:` reste un lien
        # actif dans un href, et `;` ouvre une autre déclaration dans un style.
        # Seuls http(s) et l'hexadécimal entrent ; sinon le repli.
        societe = self.env.company
        # Sans espace en tête : `res.partner._clean_website` préfixerait « http:// »
        # en base, et l'essai ne mordrait plus que par le cache.
        valeurs = {"website": "JavaScript:alert(1)"}
        couleurs = [c for c in ("report_brand_primary", "report_brand_dark") if c in societe]
        for champ in couleurs:
            valeurs[champ] = "red;background:url(https://exemple.test/x)"
        liens = [c for c in ("brand_privacy_url", "brand_terms_url") if c in societe]
        for champ in liens:
            valeurs[champ] = "java\tscript:alert(2)"
        societe.write(valeurs)
        corps = self._corps()
        self.assertNotIn("javascript:", corps.lower())
        self.assertNotIn("java\tscript", corps)
        self.assertNotIn("background:url", corps)
        # L'ancienne enveloppe se repliait sur l'adresse de la base ; la mise en page
        # commune retire le lien (« # » sur le logo) plutôt que de le deviner.
        self.assertNotIn('href="JavaScript', corps)
        if couleurs:
            self.assertIn("#714B67", corps)
            self.assertIn("#212529", corps)

    def test_site_et_couleurs_valides_gardes(self):
        societe = self.env.company
        valeurs = {"website": "https://exemple.test/accueil"}
        if "report_brand_primary" in societe:
            valeurs["report_brand_primary"] = "#29abe2"
        if "report_brand_dark" in societe:
            valeurs["report_brand_dark"] = "#2E3132"
        if "brand_privacy_url" in societe:
            valeurs["brand_privacy_url"] = "http://exemple.test/vie-privee"
        societe.write(valeurs)
        corps = self._corps()
        self.assertIn('href="https://exemple.test/accueil"', corps)
        if "report_brand_primary" in societe:
            self.assertIn("#29abe2", corps)
        if "report_brand_dark" in societe:
            self.assertIn("#2E3132", corps)
        if "brand_privacy_url" in societe:
            self.assertIn('href="http://exemple.test/vie-privee"', corps)

    def test_lien_d_alerte_couleur_filtree(self):
        # Le courriel d'alerte de palier met la couleur dans le `style` de son
        # lien vers la banque, avant l'enveloppe : même filtre.
        societe = self.env.company
        if "report_brand_primary" not in societe:
            self.skipTest("pas de couleur de marque sur cette base")
        societe.write({"report_brand_primary": "red;background:url(https://exemple.test/x)"})
        banque = self.env["hour.bank.client"].new({"company_id": societe.id})
        corps = str(banque._bf_alert_body("10 h", "8 h", 2.0, "https://exemple.test/banque"))
        self.assertIn("https://exemple.test/banque", corps)
        self.assertNotIn("background:url", corps)
        self.assertIn("#714B67", corps)
