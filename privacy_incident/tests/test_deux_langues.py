"""Le module se lit dans les deux langues.

🔴 Les autres essais du module ne prouvent que la SOURCE : on pourrait livrer un
`fr_CA.po` vide ou abîmé et ils passeraient tous. Ceux-ci lisent le français
rendu par la base, et ils échouent si le catalogue livré ne porte pas les
libellés qu'ils nomment. Les trois témoins passent par trois chemins de
chargement différents : `ir.model.fields` (libellé et aide) et
`ir.model.fields.selection`.

Les témoins ont été choisis dans le catalogue LIVRÉ et résolus en base
(`scripts/i18n_source_anglaise/temoins.py`) : aucun nom de champ n'est écrit
de mémoire ici.
"""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDeuxLangues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠️ Jamais de `lang` posé sur `cls.env` : ça change le contexte de TOUTE
        # la création de données de la classe, pas seulement la lecture d'un
        # libellé. Chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(
            ['privacy_incident'], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'privacy.incident'), ("name", "=", 'subjects_notification_date')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, 'Date of the notice to the persons concerned')
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Date de l'avis aux personnes concernées")

    def test_une_valeur_de_liste_se_lit_dans_les_deux_langues(self):
        modele = self.env['privacy.incident']
        for langue, attendu in (("en_US", 'Individual notice likely to cause increased injury'), ("fr_CA", 'Avis individuel susceptible de causer un préjudice accru')):
            vue = modele.with_context(lang=langue)
            libelles = dict(vue._fields['public_notice_ground']._description_selection(vue.env))
            self.assertEqual(libelles['increased_harm'], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'privacy.incident'), ("name", "=", 'other_notified_note')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn('Toute personne ou tout organisme susceptible de diminuer le ', aide_fr)
        self.assertIn('Any person or body that could reduce the risk (s. 3.5, para.', aide_en)
        # Le témoin qui compte : la source anglaise ne doit PAS être ce que lit un
        # francophone. Sans cette ligne, un catalogue vide passerait.
        self.assertNotIn('Any person or body that could reduce the risk (s. 3.5, para.', aide_fr)

