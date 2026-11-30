"""Six surcharges passent par la mise en page de la marque, sans coquille.

Les quatre relances d'om_account_followup, l'avis de mise à jour du calendrier et
l'invitation au sondage dessinaient leur propre carte (logo, pied, double filet) et
sortaient à l'ancien habillage. Le corps ne porte plus que le contenu.

Chaque courriel part par son vrai chemin, `mail.mail.send` neutralisé :
- relances : `res.partner.do_partner_mail` → `send_mail` (la mise en page du gabarit) ;
- mise à jour du calendrier : le composeur du fil, en mode commentaire ;
- invitation au sondage : l'assistant du sondage, qui impose le gabarit light.
On lit le `mail.mail` : un seul `<body`, une seule carte (un seul logo de marque, un
seul double filet), le titre en <h2>, le français chez un destinataire francophone.
"""
import importlib.util
import json
import os

from odoo.tests import TransactionCase, tagged

from odoo.addons.bluefox_branding.hooks import post_init_hook

MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MISE_EN_PAGE = 'bluefox_branding.bf_mail_layout'
TITRES = {
    'om_account_followup.email_template_om_account_followup_level0': 'Rappel de paiement',
    'om_account_followup.email_template_om_account_followup_level1': 'Deuxième rappel',
    'om_account_followup.email_template_om_account_followup_level2': 'Dernier avis',
    'om_account_followup.email_template_om_account_followup_default': 'Rappel de paiement',
    'calendar.calendar_template_meeting_update': 'Mise à jour',
    'survey.mail_template_user_input_invite': 'Invitation questionnaire',
}


def _migration():
    chemin = os.path.join(MODULE, 'migrations', '18.0.3.34.1', 'end-migrate.py')
    spec = importlib.util.spec_from_file_location('_bluefox_branding_mig_18_0_3_34_1', chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestSurchargesSansCoquille(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('fr_CA')
        cls.company = cls.env.company
        post_init_hook(cls.env, only=set(TITRES))
        cls.client = cls.env['res.partner'].create({
            'name': 'Client Surcharges', 'email': 'client@surcharges.invalid', 'lang': 'fr_CA'})

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['mail.mail']), 'send', lambda self, *a, **k: True)
        self.avant = self.env['mail.mail'].search([]).ids

    def _courriels(self):
        # Les relances écrivent l'adresse dans `email_to` ({{ object.email }}), le
        # composeur et l'assistant du sondage nomment le contact (`recipient_ids`).
        return self.env['mail.mail'].search(
            [('id', 'not in', self.avant), '|', ('recipient_ids', 'in', self.client.ids),
             ('email_to', 'ilike', self.client.email)])

    def _verifier(self, courriel, titre, phrase):
        html = courriel.body_html or ''
        self.assertEqual(html.count('<body'), 1, 'une seule mise en page attendue')
        # Une seule carte : la coquille du gabarit apportait son propre logo et son
        # propre double filet, en plus de ceux de la mise en page.
        self.assertEqual(html.count('/brand/logo/%d/brand' % self.company.id), 1)
        self.assertEqual(html.count('margin:12px auto 0'), 1)
        self.assertIn('>%s</h2>' % titre, html)
        self.assertIn(phrase, html)
        return html

    # -- Les corps ---------------------------------------------------------------

    def test_corps_sans_coquille_dans_chaque_langue(self):
        for xmlid in TITRES:
            gabarit = self.env.ref(xmlid)
            self.assertEqual(gabarit.email_layout_xmlid, MISE_EN_PAGE, xmlid)
            self.env.cr.execute('SELECT body_html FROM mail_template WHERE id = %s', [gabarit.id])
            for lang, corps in (self.env.cr.fetchone()[0] or {}).items():
                with self.subTest(gabarit=xmlid, lang=lang):
                    self.assertNotIn('/brand/logo/', corps)
                    self.assertNotIn('width="600"', corps)
                    self.assertNotIn('background-color:{{ brand_dark }}', corps)
                    self.assertIn('<h2 ', corps)

    # -- Les relances : do_partner_mail → send_mail ---------------------------------

    def test_relance_par_defaut(self):
        self.client.do_partner_mail()
        courriel = self._courriels()
        self.assertEqual(len(courriel), 1)
        self._verifier(courriel, 'Rappel de paiement', 'Bonjour')

    def test_relances_par_niveau(self):
        """`do_partner_mail` envoie le gabarit du niveau par `send_mail(partner.id)`."""
        for xmlid in [x for x in TITRES if 'followup' in x]:
            with self.subTest(gabarit=xmlid):
                self.avant = self.env['mail.mail'].search([]).ids
                self.env.ref(xmlid).with_context(followup=True).send_mail(self.client.id)
                courriel = self._courriels()
                self.assertEqual(len(courriel), 1)
                self._verifier(courriel, TITRES[xmlid], 'Bonjour')

    # -- La mise à jour du calendrier : le composeur ---------------------------------

    def test_mise_a_jour_du_calendrier_par_le_composeur(self):
        evenement = self.env['calendar.event'].create({
            'name': 'ESSAI-MISE-A-JOUR', 'start': '2030-01-15 14:00:00', 'stop': '2030-01-15 15:00:00',
            'partner_ids': [(6, 0, self.client.ids)]})
        # L'invitation que le cœur envoie à la création n'est pas l'envoi mesuré.
        self.avant = self.env['mail.mail'].search([]).ids
        # Le gabarit du cœur se rend dans la langue de l'ORGANISATEUR
        # (`{{ object.partner_id.lang }}`), pas du destinataire : sur une base neuve,
        # l'administrateur est en en_US.
        evenement.partner_id.lang = 'fr_CA'
        composeur = self.env['mail.compose.message'].with_context(lang='fr_CA').create({
            'composition_mode': 'comment',
            'model': 'calendar.event',
            'res_ids': repr(evenement.ids),
            'template_id': self.env.ref('calendar.calendar_template_meeting_update').id,
            'partner_ids': [(6, 0, self.client.ids)],
        })
        self.assertEqual(composeur.email_layout_xmlid, MISE_EN_PAGE)
        composeur._action_send_mail()
        courriel = self._courriels()
        self.assertEqual(len(courriel), 1)
        html = self._verifier(courriel, 'Mise à jour', 'ESSAI-MISE-A-JOUR')
        # Le pied propre au gabarit reste, en fin de corps.
        self.assertEqual(html.count('Mise à jour envoyée depuis le calendrier de'), 1)
        # Pastilles de date en texte blanc : sur l'accent assombri, jamais l'accent brut.
        self.assertIn('background-color:%s' % self.company._brand_primary_on_white(), html)

    # -- L'invitation au sondage : l'assistant du sondage (gabarit light) ------------
    # Jusqu'à la 18.0.3.33.1, ce module retirait le light du contexte de l'assistant
    # (le corps portait sa coquille) : le corps découpé serait parti sans mise en page.

    def test_invitation_au_sondage_par_l_assistant(self):
        sondage = self.env['survey.survey'].create({
            'title': 'ESSAI-SONDAGE', 'access_mode': 'token',
            'question_and_page_ids': [(0, 0, {'title': 'Q1', 'question_type': 'text_box'})],
        })
        action = sondage.action_send_survey()
        self.assertEqual(action['context'].get('default_email_layout_xmlid'),
                         'mail.mail_notification_light')
        assistant = self.env['survey.invite'].with_context(action['context']).create({
            'partner_ids': [(6, 0, self.client.ids)]})
        assistant.action_invite()
        courriel = self._courriels()
        self.assertEqual(len(courriel), 1)
        html = courriel.body_html
        self.assertEqual(html.count('<body'), 1)
        # Le light de la marque porte UNE carte ; la coquille du gabarit en ajoutait une.
        self.assertEqual(html.count('/brand/logo/%d/brand' % self.company.id), 1)
        self.assertIn('>Invitation questionnaire</h2>', html)
        self.assertIn('Accéder au questionnaire', html)
        self.assertIn('background-color:%s; color:#ffffff' % self.company._brand_primary_on_white(), html)

    # -- La migration ------------------------------------------------------------

    def test_migration_decoupe_le_corps_publie_jusqu_ici(self):
        """La coquille publiée jusqu'à la 18.0.3.33.1, rendue par la migration au corps
        que le fichier de surcharge porte désormais (même texte, mêmes attributs)."""
        mig = _migration()
        xmlid = 'om_account_followup.email_template_om_account_followup_level0'
        gabarit = self.env.ref(xmlid)
        texte = (
            '<t t-set="company" t-value="object.company_id"></t>\n'
            '<table role="presentation" width="100%" style="background-color:#F8FAFC;"><tbody><tr>'
            '<td align="center"><table role="presentation" width="600" style="width:600px;"><tbody>'
            '<tr><td t-attf-style="background-color:{{ brand_dark }};"><table><tbody><tr>'
            '<td align="left"><img t-attf-src="/brand/logo/{{ company.id }}/brand"></td>'
            '<td align="right">Rappel de paiement</td></tr></tbody></table></td></tr>'
            '<tr><td t-attf-style="height:4px;">&amp;nbsp;</td></tr>'
            '<tr><td style="padding:32px;">\n                <p>RETOUCHE-DU-LOCATAIRE</p>\n              </td></tr>'
            '<tr><td style="padding:0 32px;"><table><tbody><tr><td style="height:1px;">&amp;nbsp;</td>'
            '</tr></tbody></table></td></tr>'
            '<tr><td><table><tbody><tr><td><strong>Société</strong></td></tr></tbody></table></td></tr>'
            '</tbody></table></td></tr></tbody></table>'
        )
        self.env.cr.execute(
            'UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = NULL WHERE id = %s',
            [json.dumps({'en_US': texte, 'fr_CA': texte}), gabarit.id])
        verdict, langues = mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[xmlid])
        self.assertEqual((verdict, langues), ('decoupe', ['en_US', 'fr_CA']))
        self.env.cr.execute('SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s',
                            [gabarit.id])
        valeurs, mise_en_page = self.env.cr.fetchone()
        self.assertEqual(mise_en_page, MISE_EN_PAGE)
        for corps in valeurs.values():
            self.assertNotIn('/brand/logo/', corps)
            self.assertNotIn('Société', corps)
            self.assertIn('RETOUCHE-DU-LOCATAIRE', corps)
            self.assertIn('>Rappel de paiement</h2>', corps)
        self.assertEqual(mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[xmlid])[0], 'rien')

    def test_migration_garde_un_corps_refait_sans_coquille(self):
        mig = _migration()
        xmlid = 'survey.mail_template_user_input_invite'
        gabarit = self.env.ref(xmlid)
        avant = {'en_US': '<p>REFAIT</p>', 'fr_CA': '<p>REFAIT-FR</p>'}
        self.env.cr.execute(
            'UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = NULL WHERE id = %s',
            [json.dumps(avant), gabarit.id])
        self.assertEqual(mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[xmlid])[0], 'rien')
        self.env.cr.execute('SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s',
                            [gabarit.id])
        self.assertEqual(self.env.cr.fetchone(), (avant, None))
