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
            ['privacy_breach_notice'], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'privacy.breach.notice'), ("name", "=", 'assessment_facts')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, 'Other facts useful to the assessment')
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Autres faits utiles à l'évaluation")

    def test_une_valeur_de_liste_se_lit_dans_les_deux_langues(self):
        modele = self.env['privacy.breach.notice']
        for langue, attendu in (("en_US", 'Loss or other breach of protection'), ("fr_CA", 'Perte ou autre atteinte à la protection')):
            vue = modele.with_context(lang=langue)
            libelles = dict(vue._fields['nature']._description_selection(vue.env))
            self.assertEqual(libelles['loss'], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'privacy.breach.notice'), ("name", "=", 'law_enforcement_note')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn('Aviser les personnes peut être reporté tant que cela entrave', aide_fr)
        self.assertIn('Notifying the persons concerned may be deferred while it wou', aide_en)
        # Le témoin qui compte : la source anglaise ne doit PAS être ce que lit un
        # francophone. Sans cette ligne, un catalogue vide passerait.
        self.assertNotIn('Notifying the persons concerned may be deferred while it wou', aide_fr)


    def test_le_pdf_compose_dates_et_nombres_dans_la_langue_du_rendu(self):
        """« au », « (approximatif) » et « dont … résidant au Québec » étaient des littéraux
        français dans les `t-value` du rapport : un avis anglais les imprimait en français."""
        from datetime import date
        vals = {
            "occurred_from": date(2026, 11, 2), "occurred_to": date(2026, 11, 5), "occurred_approximate": True,
            "subject_count": 40, "subject_count_estimate": True, "subject_count_quebec": 12,
        }
        attendus = {
            "en_US": ("2026-11-02 to 2026-11-05 (approximate)", "40 (approximate), including 12 residing in Québec"),
            "fr_CA": ("2026-11-02 au 2026-11-05 (approximatif)", "40 (approximatif), dont 12 résidant au Québec"),
        }
        for langue, (quand, combien) in attendus.items():
            with self.subTest(langue=langue):
                avis = self.env["privacy.breach.notice"].with_context(lang=langue).new(vals)
                self.assertEqual(avis._report_occurred_text(), quand)
                self.assertEqual(avis._report_subject_count_text(), combien)
        nu = self.env["privacy.breach.notice"].new({"occurred_from": date(2026, 11, 2), "subject_count": 3})
        self.assertEqual(nu._report_occurred_text(), "2026-11-02")
        self.assertEqual(nu._report_subject_count_text(), "3")
        rapport = self.env.ref("privacy_breach_notice.report_breach_notice").arch_db
        self.assertIn("o._report_occurred_text()", rapport)
        self.assertIn("o._report_subject_count_text()", rapport)
        self.assertNotIn("approximatif", rapport)

    def test_l_etat_et_le_filtre_gardent_leur_accord(self):
        vue = self.env["privacy.breach.notice"].with_context(lang="fr_CA")
        self.assertEqual(dict(vue._fields["state"]._description_selection(vue.env))["acknowledged"], "Accusé reçu")
        arch = self.env.ref("privacy_breach_notice.view_breach_notice_search").with_context(lang="fr_CA").arch_db
        self.assertIn('string="Accusés"', arch)
