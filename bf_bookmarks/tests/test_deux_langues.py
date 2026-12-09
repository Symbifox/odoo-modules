"""Le module se lit dans les deux langues.

🔴 Les autres essais du module ne prouvent que la SOURCE : on pourrait livrer un
`fr_CA.po` vide ou abîmé et ils passeraient tous. Ceux-ci lisent le français
rendu par la base, et ils échouent si le catalogue livré ne porte pas les
libellés qu'ils nomment.
"""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_bookmarks")
class TestDeuxLangues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_bookmarks"], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", "bf.bookmark"), ("name", "=", "url")], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, "Address")
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Adresse")

    def test_une_portee_se_lit_dans_les_deux_langues(self):
        dossier = self.env["bf.bookmark.folder"]
        for langue, attendu in (("en_US", "Team (department)"),
                                ("fr_CA", "Équipe (département)")):
            vue = dossier.with_context(lang=langue)
            libelles = dict(vue._fields["scope"]._description_selection(vue.env))
            self.assertEqual(libelles["department"], attendu)

    def test_les_racines_du_navigateur_gardent_le_nom_du_navigateur(self):
        """⚠️ Ces trois noms ne sont pas des traductions libres : l'extension
        apparie les dossiers aux noms que le navigateur donne à ses racines.
        Les changer d'un côté sans l'autre casserait l'appariement.
        """
        dossier = self.env["bf.bookmark.folder"]
        for langue, attendus in (
                ("en_US", {"toolbar": "Bookmarks bar", "other": "Other bookmarks",
                           "mobile": "Mobile bookmarks"}),
                ("fr_CA", {"toolbar": "Barre de favoris", "other": "Autres favoris",
                           "mobile": "Signets mobiles"})):
            vue = dossier.with_context(lang=langue)
            libelles = dict(vue._fields["browser_root"]._description_selection(vue.env))
            for cle, attendu in attendus.items():
                self.assertEqual(libelles[cle], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", "bf.bookmark.folder"), ("name", "=", "browser_root")], limit=1)
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn("racine de signets du navigateur", aide_fr)
        self.assertNotIn("browser bookmark root", aide_fr)
        self.assertIn("browser bookmark root", aide_en)
