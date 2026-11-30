"""Deux habillages pour les quatre courriels du transfert.

Règle : une marque blanche (`powered_by` faux, vendue à un
client) garde SA coquille, à son logo, son nom, ses couleurs et son pied ; une marque
« Propulsé par » sort à la mise en page commune des courriels maison
(`bf_onboarding_base.bf_mail_layout`). Le code d'envoi choisit
(`secure.transfer._mise_en_page_commune`) ; sans la vue de la mise en page commune, la
coquille reste : un courriel ne part jamais nu.

Chaque courriel est produit par son vrai chemin (finalisation, message seul, avis de
téléchargement), `mail.mail.send` neutralisé, et on lit le `mail.mail`.
"""
import importlib.util
import json
import os
import re
from unittest.mock import patch

from odoo.api import Environment
from odoo.tests import TransactionCase, tagged

S3_MOD = "odoo.addons.bf_securetransfer.models.s3"
MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MISE_EN_PAGE = "bf_onboarding_base.bf_mail_layout"
CLE = "bf_mise_en_page_commune"
GABARITS = (
    "bf_securetransfer.mail_template_transfer_link",
    "bf_securetransfer.mail_template_secure_message",
    "bf_securetransfer.mail_template_transfer_receipt",
    "bf_securetransfer.mail_template_download_notice",
)
# L'en-tête de la coquille de la marque : coins du haut de la carte, et le logo.
COINS = "border-radius:10px 10px 0 0"


def _migration():
    chemin = os.path.join(MODULE, "migrations", "18.0.1.27.0", "end-migrate.py")
    spec = importlib.util.spec_from_file_location("_bf_securetransfer_mig_18_0_1_27_0", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Une coquille du modèle d'origine, réduite à ses repères.
COQUILLE = (
    '<t t-set="visuals" t-value="object.brand_id._visuals()"></t>\n'
    '                <t t-set="primary" t-value="visuals[\'primary\']"></t>\n'
    '                <t t-set="dark" t-value="visuals[\'dark\']"></t>\n'
    '                <t t-set="logo_src" t-value="visuals[\'logo_url\'] or False"></t>\n'
    '                <div style="font-family:Lexend; max-width:600px; margin:0 auto;">\n'
    '                    <div t-attf-style="background:#{dark}; padding:18px 24px;">'
    '<table><tbody><tr><td align="left"><img t-if="logo_src" t-att-src="logo_src"></td>'
    '<td align="right" style="color:#ffffff;">%(titre)s</td></tr></tbody></table></div>\n'
    '                    <div t-attf-style="height:4px; background:#{primary};"></div>\n'
    '                    <div style="background:#ffffff; padding:24px;">\n'
    '                        <p>%(contenu)s</p>\n'
    '                        <a t-attf-style="background:#{primary}; color:#ffffff; padding:12px;">B</a>\n'
    '                    </div>\n'
    '                    <div style="text-align:center; color:#9aa4ad;">\n'
    '                        <div t-if="visuals[\'tagline\']" t-out="visuals[\'tagline\']"></div>\n'
    '                        <t t-if="visuals[\'powered_by\']">%(pied)s <t t-out="visuals[\'powered_by_name\']"></t></t>\n'
    '                        <div t-if="visuals[\'footer_html\']" t-out="visuals[\'footer_html\']"></div>\n'
    '                    </div>\n'
    '                </div>'
)


@tagged("post_install", "-at_install")
class TestMiseEnPageCommune(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_securetransfer"], ["fr_CA"], overwrite=True)
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_bytes_per_ip_mb", "1000000")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        icp.set_param("bf_securetransfer.require_sender_otp", "0")
        icp.set_param("bf_securetransfer.default_sender_allowlist", "")
        icp.set_param("bf_securetransfer.default_recipient_allowlist", "")

    def setUp(self):
        super().setUp()
        self.patch(type(self.env["mail.mail"]), "send", lambda self, *a, **k: True)
        self.avant = self.env["mail.mail"].sudo().search([]).ids
        self.marque(propulse=True)

    def marque(self, propulse):
        """La marque du transfert, « Propulsé par » ou blanche, et ses visuels."""
        self.brand.sudo().powered_by = propulse
        visuels = {
            "name": "Marque Essai", "primary": "#29ABE2", "dark": "#123456",
            "logo_url": "/web/image/essai-logo", "logo_host": "", "favicon_url": "",
            "powered_by": propulse, "powered_by_name": "Opérateur Essai",
            "tagline": "SLOGAN-MARQUE", "footer_html": "PIED-MARQUE",
        }
        p = patch.object(type(self.brand), "_visuals", lambda s: visuels)
        p.start()
        self.addCleanup(p.stop)

    def _creer(self, **valeurs):
        vals = {"sender_name": "Expéditrice Essai", "sender_email": "exp@habillage.invalid",
                "recipient_emails": "dest@habillage.invalid", "message": "Bonjour",
                "retention_days": 7}
        vals.update(valeurs)
        return self.env["secure.transfer"].api_create(
            self.brand, vals, "203.0.113.10", "test-suite/1.0", "fr_CA")

    def _finaliser_avec_fichier(self, transfert):
        transfert._register_file("rapport.pdf", 4096)
        tailles = {f.s3_key: int(f.size) for f in transfert.file_ids}

        def _head(env, cle):
            return {"size": tailles[cle], "etag": "etag-" + cle[-8:]} if cle in tailles else None
        with patch(S3_MOD + ".head_object", side_effect=_head):
            transfert.action_finalize()

    def _quatre(self):
        """Les quatre courriels, par leur vrai chemin : {gabarit: html}."""
        Mail = self.env["mail.mail"].sudo()

        def un(adresse):
            courriels = Mail.search([("id", "not in", self.avant), ("email_to", "=", adresse)])
            self.assertEqual(len(courriels), 1, "un courriel attendu pour %s" % adresse)
            self.avant += courriels.ids
            return courriels.body_html or ""
        sortie = {}
        transfert = self._creer()
        self._finaliser_avec_fichier(transfert)
        sortie["lien"] = un("dest@habillage.invalid")
        sortie["accuse"] = un("exp@habillage.invalid")
        transfert._notify_download()
        sortie["avis"] = un("exp@habillage.invalid")
        self._creer(message="Le mot de passe est ailleurs").action_finalize()
        sortie["message"] = un("dest@habillage.invalid")
        un("exp@habillage.invalid")  # l'accusé du message seul
        return sortie

    TITRES = {"lien": "Fichiers partagés", "accuse": "Transfert envoyé",
              "avis": "Téléchargement", "message": "Message sécurisé"}

    # -- Les gabarits ------------------------------------------------------------

    def test_gabarits_aux_deux_habillages_sans_mise_en_page(self):
        for xmlid in GABARITS:
            gabarit = self.env.ref(xmlid)
            # Une mise en page sur le gabarit habillerait aussi la marque blanche.
            self.assertFalse(gabarit.email_layout_xmlid, xmlid)
            self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [gabarit.id])
            for lang, corps in (self.env.cr.fetchone()[0] or {}).items():
                with self.subTest(gabarit=xmlid, lang=lang):
                    self.assertIn(CLE, corps)
                    self.assertIn("<h2 ", corps)
                    self.assertIn(COINS, corps)

    def test_la_source_porte_les_deux_habillages(self):
        texte = open(os.path.join(MODULE, "data", "secure_transfer_mail_template.xml"), encoding="utf-8").read()
        self.assertNotIn('<field name="email_layout_xmlid"', texte)
        for xmlid in GABARITS:
            debut = texte.index('<record id="%s"' % xmlid.split(".", 1)[1])
            record = texte[debut:texte.index("</record>", debut)]
            with self.subTest(gabarit=xmlid):
                self.assertIn("ctx.get('%s')" % CLE, record)
                self.assertIn('<t t-else="">', record)

    def test_le_catalogue_suit_la_source(self):
        """Une entrée `model:mail.template,body_html` est le corps ENTIER, en français :
        sans les deux habillages, une base installée en français ne les aurait pas."""
        for nom in os.listdir(os.path.join(MODULE, "i18n")):
            texte = open(os.path.join(MODULE, "i18n", nom), encoding="utf-8").read()
            for bloc in re.split(r"\n\n+", texte):
                if "model:mail.template,body_html" in bloc:
                    with self.subTest(fichier=nom):
                        self.assertIn(CLE, bloc)

    # -- Les quatre envois, par leur vrai chemin -------------------------------------

    def test_marque_propulse_par_a_la_mise_en_page_commune(self):
        for cle, html in self._quatre().items():
            with self.subTest(courriel=cle):
                self.assertEqual(html.count("<body"), 1, "une seule mise en page attendue")
                self.assertNotIn(COINS, html)
                self.assertNotIn("essai-logo", html)
                self.assertNotIn("SLOGAN-MARQUE", html)
                self.assertEqual(html.count("Propulsé par"), 1)
                self.assertIn(">%s</h2>" % self.TITRES[cle], html)
        html = self._quatre()["lien"]
        self.assertIn("background-color:#123456; color:#ffffff", html)
        self.assertIn("Télécharger les fichiers", html)

    def test_marque_blanche_garde_sa_coquille(self):
        self.marque(propulse=False)
        for cle, html in self._quatre().items():
            with self.subTest(courriel=cle):
                self.assertEqual(html.count("<body"), 0, "aucune mise en page commune")
                self.assertEqual(html.count(COINS), 1)
                self.assertIn("essai-logo", html)
                self.assertIn("SLOGAN-MARQUE", html)
                self.assertIn("PIED-MARQUE", html)
                self.assertNotIn("Propulsé par", html)
                self.assertNotIn("<h2", html)
        html = self._quatre()["lien"]
        self.assertIn("background-color:#29ABE2; color:#ffffff", html)
        self.assertIn("Télécharger les fichiers", html)

    def test_sans_mise_en_page_commune_rien_ne_part_nu(self):
        """Sans bf_onboarding_base, `send_mail` enverrait le corps nu : la coquille reste."""
        vrai = Environment.ref

        def ref(env, xml_id, raise_if_not_found=True):
            if xml_id == MISE_EN_PAGE:
                if raise_if_not_found:
                    raise ValueError(xml_id)
                return False
            return vrai(env, xml_id, raise_if_not_found=raise_if_not_found)
        with patch.object(Environment, "ref", ref):
            courriels = self._quatre()
        for cle, html in courriels.items():
            with self.subTest(courriel=cle):
                self.assertEqual(html.count(COINS), 1, "la coquille de la marque reste")
                self.assertIn("essai-logo", html)
                self.assertNotIn("<h2", html)

    def test_corps_non_converti_garde_sa_coquille(self):
        """Migration interrompue ou refusée : l'ancien corps ignore la clé, donc pas de mise
        en page commune autour (deux cadres sinon)."""
        transfert = self._creer()
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_link")
        self.assertEqual(transfert._mise_en_page_commune(gabarit)[1], MISE_EN_PAGE)
        self._poser(gabarit, {"en_US": '<table width="600"><tr><td>ANCIEN-CORPS</td></tr></table>'})
        self.assertEqual(transfert._mise_en_page_commune(gabarit), ({}, False))

    # -- La migration ------------------------------------------------------------

    def _poser(self, gabarit, valeurs, mise_en_page=None):
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = %s WHERE id = %s",
            [json.dumps(valeurs), mise_en_page, gabarit.id])
        gabarit.invalidate_recordset(["body_html", "email_layout_xmlid"])

    def _lire(self, gabarit):
        self.env.cr.execute("SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s",
                            [gabarit.id])
        return self.env.cr.fetchone()

    def test_migration_convertit_chaque_langue_et_garde_la_retouche(self):
        mig = _migration()
        gabarit = self.env.ref("bf_securetransfer.mail_template_download_notice")
        fr = COQUILLE % {"titre": "Téléchargement", "contenu": "RETOUCHE-FR", "pied": "Propulsé par"}
        en = COQUILLE % {"titre": "Download notice", "contenu": "EN", "pied": "Powered by"}
        # Une mise en page posée par une version d'essai est retirée.
        self._poser(gabarit, {"en_US": en, "fr_CA": fr, "en_CA": en}, MISE_EN_PAGE)
        self.assertEqual(mig.convertir_gabarit(self.env.cr, gabarit.id),
                         ("converti", ["en_CA", "en_US", "fr_CA"]))
        valeurs, mise_en_page = self._lire(gabarit)
        self.assertIsNone(mise_en_page)
        for lang, corps in valeurs.items():
            with self.subTest(lang=lang):
                self.assertIn(CLE, corps)
                self.assertIn("background-color:#{bouton}; color:#ffffff", corps)
                # La coquille d'origine, reprise telle quelle, porte le contenu.
                self.assertIn('<div t-attf-style="background:#{dark}; padding:18px 24px;">', corps)
                self.assertEqual(corps.count('<t t-out="contenu"></t>'), 2)
        self.assertEqual(valeurs["fr_CA"].count("RETOUCHE-FR"), 1)
        self.assertIn(">Téléchargement</h2>", valeurs["fr_CA"])
        # Rejouée : rien ne bouge.
        self.assertEqual(mig.convertir_gabarit(self.env.cr, gabarit.id), ("rien", []))
        self.assertEqual(self._lire(gabarit), (valeurs, None))

    def test_migration_tout_ou_rien(self):
        mig = _migration()
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_link")
        bonne = COQUILLE % {"titre": "Shared files", "contenu": "EN", "pied": "Powered by"}
        abimee = bonne.replace("text-align:center", "text-align:left")
        avant = {"en_US": bonne, "fr_CA": abimee}
        self._poser(gabarit, avant)
        self.assertEqual(mig.convertir_gabarit(self.env.cr, gabarit.id), ("refuse", ["fr_CA"]))
        self.assertEqual(self._lire(gabarit), (avant, None))

    def test_migration_garde_un_corps_refait_sans_coquille(self):
        mig = _migration()
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_receipt")
        avant = {"en_US": "<p>REFAIT</p>", "fr_CA": "<p>REFAIT-FR</p>"}
        self._poser(gabarit, avant)
        self.assertEqual(mig.convertir_gabarit(self.env.cr, gabarit.id), ("rien", []))
        self.assertEqual(self._lire(gabarit), (avant, None))
