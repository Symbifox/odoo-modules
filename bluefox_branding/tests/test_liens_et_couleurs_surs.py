"""La mise en page filtre liens et couleurs.

`bf_mail_layout`, `bf_mail_layout_with_signature`, `bf_mail_card` et la mise en page
légère surchargée mettaient `company.website`, `brand_privacy_url` et `brand_terms_url`
bruts dans un `href`, et `report_brand_primary` / `report_brand_dark` bruts dans des
`style`. Échapper ne suffit pas dans un attribut : `javascript:` reste un lien actif,
et `;` ouvre une autre déclaration de style. Les valeurs sont écrites ici en SQL, pour
contourner les nettoyages de l'ORM : c'est la mise en page qui doit tenir.
"""
from markupsafe import Markup

from odoo.tests import TransactionCase, tagged
from odoo.tools import is_html_empty

PIEGES = {
    'website': 'JavaScript:alert(1)',
    'brand_privacy_url': 'java\tscript:alert(2)',
    'brand_terms_url': '//ailleurs.test/conditions',
    'report_brand_primary': 'red;background:url(https://exemple.test/p)',
    'report_brand_dark': '#123;background:url(https://exemple.test/d)',
}


@tagged('post_install', '-at_install')
class TestLiensEtCouleursSurs(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.email = 'bonjour@societe.test'

    def _poser(self, valeurs):
        # Le site vit sur le contact de la société ; le reste sur la société.
        self.env.cr.execute('UPDATE res_partner SET website = %s WHERE id = %s',
                            [valeurs.get('website'), self.company.partner_id.id])
        champs = [c for c in valeurs if c != 'website']
        self.env.cr.execute(
            'UPDATE res_company SET %s WHERE id = %%s' % ', '.join('%s = %%s' % c for c in champs),
            [valeurs[c] for c in champs] + [self.company.id])
        self.env.invalidate_all()

    def _rendus(self):
        """La mise en page commune, sa variante à signature et la légère."""
        message = self.env['mail.message'].sudo().new({'body': Markup('<p>CORPS</p>')})
        valeurs = {'message': message, 'company': self.company, 'is_html_empty': is_html_empty,
                   'email_add_signature': False, 'signature': '', 'subtitles': False,
                   'model_description': 'Essai', 'record_name': False}
        sortie = {}
        for vue in ('bluefox_branding.bf_mail_layout', 'bluefox_branding.bf_mail_layout_with_signature',
                    'mail.mail_notification_light'):
            sortie[vue] = str(self.env['ir.qweb']._render(vue, dict(valeurs), minimal_qcontext=True))
        return sortie

    def test_le_filtre(self):
        Societe = self.env['res.company']
        for sur in ('https://exemple.test', 'http://exemple.test/a', 'mailto:a@b.test', 'tel:+15145550100',
                    '/r/politique'):
            self.assertEqual(Societe._bf_url_sure(sur), sur)
        for piege in ('JavaScript:alert(1)', 'java\tscript:x', ' javascript:x', '//ailleurs.test',
                      'data:text/html,x', 'https:sans-hote', 'vbscript:x', False):
            self.assertEqual(Societe._bf_url_sure(piege), '', repr(piege))
        self.assertEqual(Societe._bf_couleur_sure('#29abe2', '#000'), '#29abe2')
        self.assertEqual(Societe._bf_couleur_sure('#FFF', '#000'), '#FFF')
        for piege in ('red', '#29abe2;x', '#1234', 'rgb(1,2,3)', False):
            self.assertEqual(Societe._bf_couleur_sure(piege, '#000'), '#000', repr(piege))

    def test_valeurs_piegees_ecartees(self):
        self._poser(PIEGES)
        for vue, html in self._rendus().items():
            with self.subTest(vue=vue):
                self.assertIn('CORPS', html)
                self.assertNotIn('javascript:', html.lower())
                self.assertNotIn('java\tscript', html)
                self.assertNotIn('//ailleurs.test', html)
                self.assertNotIn('background:url', html)
                self.assertIn('#714B67', html)

    def test_valeurs_valides_gardees(self):
        self._poser({'website': 'https://exemple.test/accueil', 'brand_privacy_url': '/r/vie-privee',
                     'brand_terms_url': 'https://exemple.test/conditions',
                     'report_brand_primary': '#1186c0', 'report_brand_dark': '#2E3132'})
        for vue, html in self._rendus().items():
            with self.subTest(vue=vue):
                self.assertIn('href="https://exemple.test/accueil"', html)
                self.assertIn('href="https://exemple.test/conditions"', html)
                self.assertIn('#1186c0', html)
                self.assertIn('#2E3132', html)

    def test_bouton_des_avis(self):
        self._poser({'report_brand_primary': 'red;background:url(https://exemple.test/p)'})
        self.assertEqual(self.company._brand_email_button_color(), '#875A7B')
