"""Les courriels de la banque d'heures passent par la mise en page commune.

Le gabarit « Hour bank: report » et l'enveloppe des trois envois réels (rapport
planifié, assistant d'envoi, alerte de palier) dessinaient leur propre coquille :
carte de 600 px, en-tête au logo, pied de marque et liens légaux. Ils sortaient à
l'ancien habillage, à côté de tous les autres courriels de la maison. Le corps ne
porte plus que le contenu ; `bf_onboarding_base.bf_mail_layout` l'habille.

Chaque envoi est fait par son vrai chemin, `mail.mail.send` neutralisé, et on lit le
`mail.mail` produit : UNE seule mise en page (un seul `<body`), le pied propre au
courriel présent une fois, et le français chez le lecteur francophone.
"""
import importlib.util
import json
import os
import re
from datetime import date, timedelta

from odoo.tests import TransactionCase, tagged

MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XMLID = 'bf_hour_bank.email_template_hour_bank_report'
MISE_EN_PAGE = 'bf_onboarding_base.bf_mail_layout'
# Ce que l'ancienne coquille portait et qu'aucune mise en page commune ne porte.
# (Le titre de l'ancienne coquille était en 22 px, graisse 800 ; aucune mise en page n'en a.)
ANCIENNE_ENVELOPPE = ('/web/image/res.company/', 'font-weight:800', 'font-weight: 800')


def _migration():
    chemin = os.path.join(MODULE, 'migrations', '18.0.1.18.1', 'end-migrate.py')
    spec = importlib.util.spec_from_file_location('_bf_hour_bank_mig_18_0_1_18_1', chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Une coquille du modèle d'origine, réduite à ses repères : fond, carte de 600 px,
# en-tête foncé au logo et au titre, filet, contenu, séparateur, pied à deux cellules.
COQUILLE = (
    '<t t-set="company" t-value="object.company_id"></t>\n'
    '<table role="presentation" width="100%%" style="background-color:#F8FAFC;"><tbody><tr><td>'
    '<table role="presentation" width="600" style="width:600px;"><tbody>'
    '<tr><td t-attf-style="background-color:{{ brand_dark }};"><table><tbody><tr>'
    '<td align="left"><img t-attf-src="/brand/logo/{{ company.id }}"></td>'
    '<td align="right">%(titre)s</td></tr></tbody></table></td></tr>'
    '<tr><td t-attf-style="height:4px;">&amp;nbsp;</td></tr>'
    '<tr><td style="padding:24px;">\n                <p>%(contenu)s</p>\n            </td></tr>'
    '<tr><td style="height:1px;">&amp;nbsp;</td></tr>'
    '<tr><td><table><tbody><tr><td>%(pied)s</td>'
    '<td align="right"><a href="https://exemple.test/vie-privee">Privacy policy</a></td>'
    '</tr></tbody></table></td></tr>'
    '</tbody></table></td></tr></tbody></table>'
)


@tagged('post_install', '-at_install', 'bf_hour_bank')
class TestMiseEnPageCommune(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ('en_US', 'fr_CA'):
            cls.env['res.lang']._activate_lang(code)
        cls.env['ir.module.module']._load_module_terms(['bf_hour_bank'], ['fr_CA'], overwrite=True)
        cls.client = cls.env['res.partner'].create({
            'name': 'Client Habillage', 'is_company': True, 'lang': 'fr_CA',
            'email': 'client@habillage.invalid',
        })
        cls.lecteur_fr = cls.env['res.partner'].create({
            'name': 'Lectrice Habillage', 'email': 'fr@habillage.invalid', 'lang': 'fr_CA'})
        cls.lecteur_en = cls.env['res.partner'].create({
            'name': 'Reader Layout', 'email': 'en@habillage.invalid', 'lang': 'en_US'})
        cls.projet = cls.env['project.project'].create({
            'name': 'Projet Habillage', 'allow_timesheets': True, 'partner_id': cls.client.id})
        cls.employe = cls.env.ref('hr.employee_admin', raise_if_not_found=False) \
            or cls.env['hr.employee'].create({'name': 'Emp Habillage'})
        cls.banque = cls.env['hour.bank.client'].create({
            'partner_id': cls.client.id,
            'project_ids': [(6, 0, [cls.projet.id])],
            'recipient_ids': [(6, 0, [cls.lecteur_fr.id, cls.lecteur_en.id])],
            'notify_internal_followers': False,
        })
        cls.env['account.analytic.line'].create({
            'name': 'FDT habillage', 'date': date.today() - timedelta(days=3),
            'unit_amount': 5.0, 'project_id': cls.projet.id, 'employee_id': cls.employe.id,
        })

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['mail.mail']), 'send', lambda self, *a, **k: True)
        self.avant = self.env['mail.mail'].search([]).ids

    def _nouveaux(self, partenaire):
        return self.env['mail.mail'].search(
            [('id', 'not in', self.avant), ('recipient_ids', 'in', partenaire.ids)])

    def _une_seule_mise_en_page(self, courriel, pied):
        # L'apostrophe sort échappée du code Python (Markup), telle quelle du gabarit.
        html = (courriel.body_html or '').replace('&#39;', "'")
        self.assertEqual(html.count('<body'), 1, 'une seule mise en page attendue')
        for trace in ANCIENNE_ENVELOPPE:
            self.assertNotIn(trace, html, 'reste de l\'ancienne coquille : %s' % trace)
        self.assertEqual(html.count(pied), 1, 'pied propre au courriel : %s' % pied)
        return html

    # -- Le gabarit ------------------------------------------------------------

    def test_gabarit_sans_coquille_dans_chaque_langue(self):
        gabarit = self.env.ref(XMLID)
        self.assertEqual(gabarit.email_layout_xmlid, MISE_EN_PAGE)
        self.env.cr.execute('SELECT body_html FROM mail_template WHERE id = %s', [gabarit.id])
        for lang, corps in (self.env.cr.fetchone()[0] or {}).items():
            with self.subTest(lang=lang):
                self.assertNotIn('/brand/logo/', corps)
                self.assertNotIn('width="600"', corps)
                self.assertIn('<h2 ', corps)

    def test_gabarit_par_le_composeur_en_francais(self):
        """Le gabarit n'est appelé par aucun code : il sert depuis le fil (composeur)."""
        composeur = self.env['mail.compose.message'].with_context(lang='fr_CA').create({
            'composition_mode': 'comment',
            'model': 'hour.bank.client',
            'res_ids': repr(self.banque.ids),
            'template_id': self.env.ref(XMLID).id,
            'partner_ids': [(6, 0, self.lecteur_fr.ids)],
        })
        self.assertEqual(composeur.email_layout_xmlid, MISE_EN_PAGE)
        composeur._action_send_mail()
        courriel = self._nouveaux(self.lecteur_fr)
        self.assertEqual(len(courriel), 1)
        html = self._une_seule_mise_en_page(courriel, "Banque d'heures par")
        self.assertIn('Veuillez trouver ci-joint', html)
        self.assertIn('Suivi automatique des heures', html)

    def test_gabarit_par_send_mail_dans_les_deux_langues(self):
        gabarit = self.env.ref(XMLID)
        for lang, pied, phrase in (('fr_CA', "Banque d'heures par", 'Veuillez trouver ci-joint'),
                                   ('en_US', 'Hour bank by', 'Please find attached')):
            with self.subTest(lang=lang):
                mail_id = gabarit.with_context(lang=lang).send_mail(
                    self.banque.id, email_values={'recipient_ids': [(4, self.lecteur_fr.id)]})
                html = self._une_seule_mise_en_page(self.env['mail.mail'].browse(mail_id), pied)
                self.assertIn(phrase, html)

    # -- Les trois envois réels -----------------------------------------------------

    def test_rapport_planifie(self):
        self.banque._send_report_to_recipients()
        fr = self._nouveaux(self.lecteur_fr)
        en = self._nouveaux(self.lecteur_en)
        self.assertEqual((len(fr), len(en)), (1, 1))
        html_fr = self._une_seule_mise_en_page(fr, "Banque d'heures par")
        self.assertIn('Veuillez trouver ci-joint', html_fr)
        self.assertIn('Pour toute question', html_fr)
        html_en = self._une_seule_mise_en_page(en, 'Hour bank by')
        self.assertNotIn('Banque d', html_en)

    def test_assistant_d_envoi(self):
        self.client.lang = 'fr_CA'
        # Sans destinataires à la création : l'assistant se pré-remplit (objet, corps).
        assistant = self.env['hour.bank.send.wizard'].create({'hour_bank_id': self.banque.id})
        assistant.recipient_ids = self.lecteur_fr
        assistant.action_send()
        courriel = self._nouveaux(self.lecteur_fr)
        self.assertEqual(len(courriel), 1)
        html = self._une_seule_mise_en_page(courriel, "Banque d'heures par")
        self.assertIn('Veuillez trouver ci-joint', html)

    def test_alerte_de_palier(self):
        self.banque.write({'threshold_mode': 'unbilled'})
        self.env['hour.bank.threshold.line'].create({'bank_id': self.banque.id, 'value': 1.0})
        self.env['account.analytic.line'].create({
            'name': 'FDT palier habillage', 'date': date.today(), 'unit_amount': 4.0,
            'project_id': self.projet.id, 'employee_id': self.employe.id,
        })
        self.assertEqual(self.banque._check_thresholds(), 1)
        html = self._une_seule_mise_en_page(self._nouveaux(self.lecteur_fr), "Banque d'heures par")
        self.assertIn('Mesure actuelle', html)

    def test_la_source_n_a_plus_de_coquille(self):
        """Ce qu'une installation neuve reçoit : le fichier de données lui-même."""
        texte = open(os.path.join(MODULE, 'data', 'hour_bank_mail_template.xml'), encoding='utf-8').read()
        self.assertIn('<field name="email_layout_xmlid">%s</field>' % MISE_EN_PAGE, texte)
        for trace in ('/brand/logo/', 'width="600"', 'background-color:#F8FAFC', 'Privacy policy'):
            self.assertNotIn(trace, texte)

    # -- Le catalogue ----------------------------------------------------------------

    def test_le_catalogue_ne_reinjecte_pas_la_coquille(self):
        """Une entrée `model:mail.template,body_html` est le corps ENTIER : avec l'ancienne
        coquille, une base installée en français la recevrait, habillée deux fois."""
        for nom in os.listdir(os.path.join(MODULE, 'i18n')):
            texte = open(os.path.join(MODULE, 'i18n', nom), encoding='utf-8').read()
            for bloc in re.split(r'\n\n+', texte):
                if 'model:mail.template,body_html' in bloc:
                    with self.subTest(fichier=nom):
                        self.assertNotIn('/brand/logo/', bloc)
                        self.assertNotIn('width=\\"600\\"', bloc)

    # -- La migration ------------------------------------------------------------

    def _poser(self, valeurs):
        gabarit = self.env.ref(XMLID)
        self.env.cr.execute(
            'UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = NULL WHERE id = %s',
            [json.dumps(valeurs), gabarit.id])
        gabarit.invalidate_recordset(['body_html', 'email_layout_xmlid'])
        return gabarit

    def _lire(self, gabarit):
        self.env.cr.execute('SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s',
                            [gabarit.id])
        return self.env.cr.fetchone()

    def test_migration_decoupe_chaque_langue_et_garde_le_texte(self):
        mig = _migration()
        fr = COQUILLE % {'titre': "Banque d'heures", 'contenu': 'TEXTE-RETOUCHE-FR',
                         'pied': "Banque d'heures par X"}
        en = COQUILLE % {'titre': 'Hour bank', 'contenu': 'TEXTE-EN', 'pied': 'Hour bank by X'}
        gabarit = self._poser({'en_US': en, 'fr_CA': fr, 'en_CA': en})
        verdict, langues = mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[XMLID])
        self.assertEqual((verdict, langues), ('decoupe', ['en_CA', 'en_US', 'fr_CA']))
        valeurs, mise_en_page = self._lire(gabarit)
        self.assertEqual(mise_en_page, MISE_EN_PAGE)
        for lang, corps in valeurs.items():
            with self.subTest(lang=lang):
                self.assertNotIn('/brand/logo/', corps)
                self.assertNotIn('width="600"', corps)
                self.assertNotIn('Privacy policy', corps)
        self.assertIn('TEXTE-RETOUCHE-FR', valeurs['fr_CA'])
        self.assertIn("<h2 style=\"font-size:22px;font-weight:400;margin:0 0 16px 0;\">Banque d'heures</h2>",
                      valeurs['fr_CA'])
        self.assertIn("Banque d'heures par X", valeurs['fr_CA'])
        # Rejouée : plus rien à découper, rien ne bouge.
        self.assertEqual(mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[XMLID])[0], 'rien')
        self.assertEqual(self._lire(gabarit)[0], valeurs)

    def test_migration_tolere_une_langue_deja_decoupee(self):
        mig = _migration()
        deja = '<h2>Hour bank</h2><p>DEJA-DECOUPE</p>'
        fr = COQUILLE % {'titre': "Banque d'heures", 'contenu': 'FR', 'pied': 'P'}
        gabarit = self._poser({'en_US': deja, 'fr_CA': fr})
        self.assertEqual(mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[XMLID])[0], 'decoupe')
        valeurs, mise_en_page = self._lire(gabarit)
        self.assertEqual(valeurs['en_US'], deja)
        self.assertNotIn('/brand/logo/', valeurs['fr_CA'])
        self.assertEqual(mise_en_page, MISE_EN_PAGE)

    def test_migration_tout_ou_rien(self):
        """Une langue dont la coquille a perdu ses repères laisse le gabarit entier tel quel."""
        mig = _migration()
        bonne = COQUILLE % {'titre': 'Hour bank', 'contenu': 'EN', 'pied': 'P'}
        abimee = bonne.replace('align="right"', 'align="center"')
        avant = {'en_US': bonne, 'fr_CA': abimee}
        gabarit = self._poser(avant)
        verdict, langues = mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[XMLID])
        self.assertEqual((verdict, langues), ('refuse', ['fr_CA']))
        self.assertEqual(self._lire(gabarit), (avant, None))

    def test_migration_garde_un_corps_refait_sans_coquille(self):
        mig = _migration()
        avant = {'en_US': '<p>REFAIT-A-LA-MAIN</p>', 'fr_CA': '<p>REFAIT</p>'}
        gabarit = self._poser(avant)
        self.assertEqual(mig.decouper_gabarit(self.env.cr, gabarit.id, mig.GABARITS[XMLID])[0], 'rien')
        self.assertEqual(self._lire(gabarit), (avant, None))
