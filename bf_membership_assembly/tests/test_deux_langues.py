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
from odoo.tools.translate import code_translations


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
        # 🔴 Piège 114 : la montée a déjà posé le fr_CA en base. Sans l'effacer ici, un
        # catalogue livré VIDE laisserait passer ces essais (mutant « catalogue vidé »).
        cr = cls.env.cr
        cr.execute("UPDATE ir_model_fields SET field_description = field_description - 'fr_CA'"
                   " WHERE model = %s AND name = %s", ('bf.membership.assembly', 'missing_representative_count'))
        cr.execute("UPDATE ir_model_fields SET help = help - 'fr_CA'"
                   " WHERE model = %s AND name = %s", ('bf.membership.assembly', 'attachment_ids'))
        cr.execute("UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
                   " FROM ir_model_fields f WHERE s.field_id = f.id AND f.model = %s AND f.name = %s",
                   ('bf.membership.assembly', 'quorum_mode'))
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms(
            ['bf_membership_assembly'], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.membership.assembly'), ("name", "=", 'missing_representative_count')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, 'Organizations without a delegate')
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, 'Organisations sans délégué')

    def test_une_valeur_de_liste_se_lit_dans_les_deux_langues(self):
        modele = self.env['bf.membership.assembly']
        for langue, attendu in (("en_US", 'A majority of voters'), ("fr_CA", 'La majorité des votants')):
            vue = modele.with_context(lang=langue)
            libelles = dict(vue._fields['quorum_mode']._description_selection(vue.env))
            self.assertEqual(libelles['majority'], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.membership.assembly'), ("name", "=", 'attachment_ids')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn('Ordre du jour, états financiers, projet de règlement. Ils ac', aide_fr)
        self.assertIn('Agenda, financial statements, draft by-law. They accompany t', aide_en)
        # Le témoin qui compte : la source anglaise ne doit PAS être ce que lit un
        # francophone. Sans cette ligne, un catalogue vide passerait.
        self.assertNotIn('Agenda, financial statements, draft by-law. They accompany t', aide_fr)


    def test_un_message_du_code_se_lit_dans_les_deux_langues(self):
        # Lu dans le FICHIER du catalogue (traductions de code) : un fr_CA.po vidé le fait tomber.
        code_translations.python_translations.pop(('bf_membership_assembly', "fr_CA"), None)
        traductions = code_translations.get_python_translations('bf_membership_assembly', "fr_CA")
        self.assertEqual(traductions.get('A ballot can only be taken back during the meeting.'), "Un bulletin se reprend pendant l'assemblée seulement.")
        self.assertEqual(self.env["res.partner"].with_context(lang="en_US").env._('A ballot can only be taken back during the meeting.'), 'A ballot can only be taken back during the meeting.')

    def test_le_corps_du_courriel_se_lit_dans_les_deux_langues(self):
        gabarit = self.env.ref('bf_membership_assembly.mail_template_assembly_notice')
        # Le fr_CA posé par la montée est effacé, puis rechargé du catalogue livré.
        self.env.cr.execute("UPDATE mail_template SET body_html = body_html - 'fr_CA' WHERE id = %s",
                            (gabarit.id,))
        self.env.invalidate_all()
        self.env["ir.module.module"]._load_module_terms(['bf_membership_assembly'], ["fr_CA"], overwrite=True)
        self.env.invalidate_all()
        self.assertIn('<p>Hello,', gabarit.with_context(lang="en_US").body_html)
        self.assertIn('<p>Bonjour,', gabarit.with_context(lang="fr_CA").body_html)
