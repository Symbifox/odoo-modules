"""Le module se lit dans les deux langues.

🔴 Les autres essais du module ne prouvent que la SOURCE : on pourrait livrer un
`fr_CA.po` vide ou abîmé et ils passeraient tous. Ceux-ci lisent le français
rendu par la base, et ils échouent si le catalogue livré ne porte pas les
libellés qu'ils nomment. Les trois témoins passent par trois chemins de
chargement différents : `ir.model.fields` (libellé et aide) et
`ir.model.fields.selection`.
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
            ['bf_floorplan'], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.floorplan'), ("name", "=", 'fond')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, 'Background image')
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, 'Fond de plan')

    def test_une_valeur_de_liste_se_lit_dans_les_deux_langues(self):
        modele = self.env['bf.floorplan.element']
        for langue, attendu in (("en_US", 'Checkout display'), ("fr_CA", 'Présentoir de caisse')):
            vue = modele.with_context(lang=langue)
            libelles = dict(vue._fields['genre']._description_selection(vue.env))
            self.assertEqual(libelles['presentoir_caisse'], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.floorplan'), ("name", "=", 'verrouille')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn('Un plan figé se consulte', aide_fr)
        self.assertIn('A locked plan can be viewed', aide_en)
        self.assertNotIn('A locked plan can be viewed', aide_fr)
