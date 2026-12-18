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

from odoo.addons.bf_membership_portal.controllers.portal import PORTAL_MESSAGES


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
                   " WHERE model = %s AND name = %s", ('bf.membership', 'public_partner_id'))
        cr.execute("UPDATE ir_model_fields SET help = help - 'fr_CA'"
                   " WHERE model = %s AND name = %s", ('bf.membership', 'to_reconcile'))
        cr.execute("UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
                   " FROM ir_model_fields f WHERE s.field_id = f.id AND f.model = %s AND f.name = %s",
                   ('res.company', 'membership_directory'))
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms(
            ['bf_membership_portal'], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.membership'), ("name", "=", 'public_partner_id')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, 'Contact created by the form')
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, 'Contact créé par le formulaire')

    def test_une_valeur_de_liste_se_lit_dans_les_deux_langues(self):
        modele = self.env['res.company']
        for langue, attendu in (("en_US", 'Signed-in members'), ("fr_CA", 'Membres connectés')):
            vue = modele.with_context(lang=langue)
            libelles = dict(vue._fields['membership_directory']._description_selection(vue.env))
            self.assertEqual(libelles['members'], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", 'bf.membership'), ("name", "=", 'to_reconcile')], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn('Un contact avait déjà ce courriel quand la demande est arriv', aide_fr)
        self.assertIn('A contact already had this email when the application arrive', aide_en)
        # Le témoin qui compte : la source anglaise ne doit PAS être ce que lit un
        # francophone. Sans cette ligne, un catalogue vide passerait.
        self.assertNotIn('A contact already had this email when the application arrive', aide_fr)

    def test_un_message_du_portail_se_lit_dans_la_langue_du_membre(self):
        """Les messages affichés après un geste étaient des chaînes nues, hors de tout
        catalogue : un membre anglophone les lisait en français, et l'inverse après la
        bascule. Ils sont paresseux, et traduits à l'affichage."""
        code_translations.python_translations.pop(('bf_membership_portal', "fr_CA"), None)
        message = PORTAL_MESSAGES["consent"]
        self.assertEqual(self.env["res.partner"].with_context(lang="fr_CA").env._(message),
                         "Vos choix sont enregistrés.")
        self.assertEqual(self.env["res.partner"].with_context(lang="en_US").env._(message),
                         "Your choices have been saved.")

    def test_le_corps_du_courriel_se_lit_dans_les_deux_langues(self):
        gabarit = self.env.ref('bf_membership_portal.mail_template_signup_ack')
        # Le fr_CA posé par la montée est effacé, puis rechargé du catalogue livré.
        self.env.cr.execute("UPDATE mail_template SET body_html = body_html - 'fr_CA',"
                            " subject = subject - 'fr_CA' WHERE id = %s", (gabarit.id,))
        self.env.invalidate_all()
        self.env["ir.module.module"]._load_module_terms(['bf_membership_portal'], ["fr_CA"], overwrite=True)
        self.env.invalidate_all()
        self.assertIn('<p>Hello', gabarit.with_context(lang="en_US").body_html)
        self.assertIn('<p>Bonjour', gabarit.with_context(lang="fr_CA").body_html)
        self.assertEqual(gabarit.with_context(lang="fr_CA").subject, "Votre demande d'adhésion est reçue")
