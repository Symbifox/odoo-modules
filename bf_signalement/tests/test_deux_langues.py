"""Le module se lit dans les deux langues, gabarits compris.

Les autres essais ne prouvent que la SOURCE anglaise. Ceux-ci lisent le
français que la base sert, après chargement du catalogue.
"""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDeuxLangues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_signalement"], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", "bf.signalement"), ("name", "=", "mot_de_cloture")], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, "Closing word")
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Mot de clôture")

    def test_les_etats_se_lisent_dans_les_deux_langues(self):
        Recu = self.env["bf.signalement.recu"]
        for langue, attendu in (("en_US", "Being handled"), ("fr_CA", "En traitement")):
            vue = Recu.with_context(lang=langue)
            libelles = dict(vue._fields["state"]._description_selection(vue.env))
            self.assertEqual(libelles["en_cours"], attendu)

    def test_le_gabarit_du_recours_porte_les_deux_corps(self):
        """🔴 Le corps vit dans un `<data noupdate="1">`."""
        gabarit = self.env.ref("bf_signalement.mail_template_signalement_recours")
        corps_en = gabarit.with_context(lang="en_US").body_html or ""
        corps_fr = gabarit.with_context(lang="fr_CA").body_html or ""
        self.assertIn("What happened", corps_en)
        self.assertIn("Ce qui s'est passé", corps_fr)
        self.assertNotIn("What happened", corps_fr)

    def test_les_deux_corps_du_recours_impriment_les_memes_champs(self):
        """🔴 Odoo charge une traduction de corps par identifiant XML, sans la comparer
        à la source : un .po périmé imprimait encore l'ancien champ."""
        import re
        gabarit = self.env.ref("bf_signalement.mail_template_signalement_recours")
        champs = {}
        for langue in ("en_US", "fr_CA"):
            corps = gabarit.with_context(lang=langue).body_html or ""
            champs[langue] = sorted(set(re.findall(r"object\.([a-z_]+)", corps)))
        self.assertTrue(champs["en_US"])
        self.assertEqual(champs["en_US"], champs["fr_CA"])
        self.assertIn("personne_visee_nom", champs["fr_CA"])
        self.assertNotIn("personne_visee_employee_id", champs["fr_CA"])
