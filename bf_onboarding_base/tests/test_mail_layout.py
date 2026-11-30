"""Une seule mise en page pour tous les courriels maison.

Chaque module pointe ses gabarits vers `bf_onboarding_base.bf_mail_layout`. Quand
`bluefox_branding` est installé, il en remplace le contenu par sa propre mise en
page, qui fait foi ; sans lui, c'est la copie de secours livrée ici qui s'applique.

Les tests passent par `mail.template.send_mail`, la voie réelle : c'est elle qui
applique `email_layout_xmlid` et fournit au rendu son contexte minimal (pas de
`has_button_access`, pas de `tracking_values`). Un rendu direct par `ir.qweb`
fournirait d'autres valeurs et ne prouverait rien sur l'envoi.
"""

from odoo.tools import is_html_empty
from odoo.tests import TransactionCase, tagged

LAYOUT = "bf_onboarding_base.bf_mail_layout"
MARQUEUR = "CORPS-26238-MARQUEUR"


@tagged('post_install', '-at_install')
class TestMailLayout(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"report_brand_primary": "#123456", "report_brand_dark": "#654321"})
        cls.partner = cls.env["res.partner"].create({
            "name": "Destinataire essai", "email": "destinataire@example.com",
        })
        cls.template = cls.env["mail.template"].create({
            "name": "Essai mise en page commune",
            "model_id": cls.env.ref("base.model_res_partner").id,
            "subject": "Essai",
            "email_to": "{{ object.email }}",
            "body_html": f"<p>{MARQUEUR}</p>",
            "email_layout_xmlid": LAYOUT,
        })

    def _envoyer(self, layout=None):
        mail = self.env["mail.mail"].browse(
            self.template.send_mail(self.partner.id, email_layout_xmlid=layout or False)
        )
        return mail.body_html

    def test_le_gabarit_passe_par_la_mise_en_page(self):
        corps = self._envoyer()
        self.assertIn(MARQUEUR, corps)
        # La marque vient de res.company, pas du gabarit.
        self.assertIn("#123456", corps)
        self.assertIn(self.company.name, corps)
        # Fond foncé : le logo de marque s'il existe, sinon le logo ordinaire.
        self.assertIn(f"/brand/logo/{self.company.id}/brand", corps)

    def test_bluefox_branding_fait_foi_quand_il_est_installe(self):
        if not self.env.ref("bluefox_branding.bf_mail_layout", raise_if_not_found=False):
            self.skipTest("bluefox_branding absent : la copie de secours s'applique")
        # Installé, le relais remplace la copie : même rendu octet pour octet que sa
        # propre mise en page.
        self.assertEqual(self._envoyer(), self._envoyer("bluefox_branding.bf_mail_layout"))

    def test_la_copie_de_secours_rend_seule(self):
        relais = self.env.ref("bluefox_branding.bf_mail_layout_relais", raise_if_not_found=False)
        if relais:
            # Le relais coupé, c'est la copie qui rend, comme chez un locataire sans
            # bluefox_branding.
            relais.active = False
            self.env.registry.clear_cache("templates")
            self.addCleanup(self.env.registry.clear_cache, "templates")
        corps = self._envoyer()
        self.assertIn(MARQUEUR, corps)
        self.assertIn("#123456", corps)
        self.assertIn("#654321", corps)
        # Fond foncé : le logo de marque s'il existe, sinon le logo ordinaire.
        self.assertIn(f"/brand/logo/{self.company.id}/brand", corps)

    def test_la_copie_de_secours_parle_la_langue_du_destinataire(self):
        """Ses deux textes atteignables étaient écrits en dur en français.

        « None » (valeur suivie absente) et « Unfollow » sont les seuls libellés
        de cette copie qu'un locataire voit : les liens légaux lisent
        `brand_privacy_url`, un champ que `bluefox_branding` définit, donc chez
        le seul locataire qui rend cette copie le champ n'existe pas.

        Rendu par `ir.qweb` et non par un envoi : `mail.template.send_mail` ne
        fournit ni `tracking_values` ni `email_notification_force_footer`, donc
        ni la liste des valeurs suivies ni la ligne d'arrêt de suivi ne
        rendraient, et l'essai ne mesurerait rien.
        """
        actives = dict(self.env["res.lang"].get_installed())
        if "fr_CA" not in actives or not any(c.startswith("en") for c in actives):
            self.skipTest("une langue française et une anglaise doivent être actives")
        anglaise = next(c for c in actives if c.startswith("en"))
        relais = self.env.ref("bluefox_branding.bf_mail_layout_relais", raise_if_not_found=False)
        if relais:
            relais.active = False
            self.env.registry.clear_cache("templates")
            self.addCleanup(self.env.registry.clear_cache, "templates")
        message = self.env["mail.message"].new({"body": "<p>Avis</p>"})
        valeurs = {
            "message": message, "company": self.company,
            "is_html_empty": is_html_empty,
            "tracking_values": [("Étape", False, False)],
            "email_notification_force_footer": True,
        }
        for langue, attendus, absents in (
                (anglaise, (">None</em>", ">Unfollow</a>"), (">Aucun</em>", ">Ne plus suivre</a>")),
                ("fr_CA", (">Aucun</em>", ">Ne plus suivre</a>"), (">None<", ">Unfollow<"))):
            with self.subTest(langue=langue):
                corps = self.env["ir.qweb"]._render(
                    LAYOUT, valeurs, minimal_qcontext=True,
                    raise_if_not_found=False, lang=langue)
                self.assertIn('<span id="mail_unfollow">', corps)
                for attendu in attendus:
                    self.assertIn(attendu, corps)
                for absent in absents:
                    self.assertNotIn(absent, corps)
