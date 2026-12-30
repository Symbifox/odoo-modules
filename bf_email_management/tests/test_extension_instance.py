"""Extension Thunderbird 0.8 : icône de la société, recherche de
fiches comme l'assistant web, classement dans toute fiche à chatter.

Chaque essai porte la valeur qui ferait passer une version fautive : le
favicon d'ORIGINE d'Odoo (resté sur un site), un logo en largeur,
une image qui n'en est pas une, un modèle sans chatter, une fiche que la
personne ne peut pas écrire, et la fiche d'un modèle hors de l'ancienne liste.
"""
import base64
import io
import json

from PIL import Image

from odoo.tests import HttpCase, tagged
from odoo.tools.misc import file_open

BASE = "/bf_email_management/mobile/v1"


def _png(largeur, hauteur, couleur=(200, 30, 30, 255)):
    tampon = io.BytesIO()
    Image.new("RGBA", (largeur, hauteur), couleur).save(tampon, "PNG")
    return base64.b64encode(tampon.getvalue())


def _ico(couleur=(20, 120, 200, 255)):
    tampon = io.BytesIO()
    Image.new("RGBA", (64, 64), couleur).save(tampon, "ICO", sizes=[(16, 16), (32, 32), (64, 64)])
    return base64.b64encode(tampon.getvalue())


@tagged("post_install", "-at_install")
class TestExtensionInstance(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.owner = Users.create({
            "name": "Porteur essai", "login": "ext.essai@test.invalid",
            "password": "ext.essai@test.invalid", "email": "ext.essai@test.invalid",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("project.group_project_user").id])],
        })
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Thunderbird (linux)")
        cls.company = cls.owner.company_id
        cls.account = cls.env["bf.email.account"].sudo().create({
            "name": "Boîte essai", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "ext.essai@test.invalid", "password": "x", "state": "connected",
        })
        cls.email = cls.env["bf.email"].with_user(cls.owner).create({
            "subject": "Courriel essai", "email_from": "client@test.invalid",
            "email_to": "ext.essai@test.invalid",
            "direction": "in", "status": "new", "source": "imap",
            "account_id": cls.account.id, "user_id": cls.owner.id, "imap_in_inbox": True,
            "message_id_header": "<t-essai@test.invalid>", "date": "2026-12-25 20:00:00",
            "body_html": "<p>Bonjour essai</p>",
        })
        cls.env.cr.flush()

    # ------------------------------------------------------------ outils
    def _auth(self):
        return {"Authorization": "Bearer %s" % self.device.device_token}

    def _get(self, chemin):
        return self.url_open(BASE + chemin, headers=self._auth(), timeout=30)

    def _poster(self, chemin, charge):
        return self.url_open(
            BASE + chemin, data=json.dumps(charge).encode(),
            headers=dict(self._auth(), **{"Content-Type": "application/json"}), timeout=30)

    def _site(self):
        if "website" not in self.env:
            self.skipTest("website absent")
        site = self.env["website"].sudo().search(
            [("company_id", "=", self.company.id)], order="sequence, id", limit=1)
        return site or self.env["website"].sudo().create(
            {"name": "Site essai", "company_id": self.company.id})

    def _icone(self):
        reponse = self._get("/extension/icon")
        if reponse.status_code == 404:
            return None
        self.assertEqual(reponse.status_code, 200, reponse.text)
        data = reponse.json()
        image = Image.open(io.BytesIO(base64.b64decode(data["png"])))
        return data["source"], image

    # ------------------------------------------------------------ icône
    def test_la_boite_repond_a_l_adresse_que_l_extension_ouvre(self):
        """`/odoo/bf-email` (WEB_SESSION_NEXT_DEFAULT de l'extension) doit nommer
        la boîte. Sans ce chemin, Odoo 18 affichait « Action manquante »."""
        # La même recherche que `/web/action/load` (web/controllers/action.py).
        action = self.env["ir.actions.actions"].sudo().search([("path", "=", "bf-email")], limit=1)
        self.assertEqual(action.id, self.env.ref("bf_email_management.action_bf_email_inbox_owl").id)

    def test_favicon_maison_carre_en_png(self):
        self._site().favicon = _ico()
        source, image = self._icone()
        self.assertEqual(source, "favicon")
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size[0], image.size[1], "une icône carrée")
        # La plus grande taille de l'ICO, pas la première (16 px, floue).
        self.assertGreaterEqual(image.size[0], 64)
        self.assertEqual(image.getpixel((image.size[0] // 2, image.size[1] // 2))[:3], (20, 120, 200))

    def test_favicon_d_origine_odoo_passe_au_logo(self):
        """Un site qui a gardé le favicon d'Odoo."""
        with file_open("web/static/img/favicon.ico", "rb") as f:
            brut = f.read()
        site = self._site()
        # 🔴 Sur un locataire qui monte SON favicon par-dessus le fichier
        # d'origine, le fichier lu ici n'est pas celui d'Odoo : on pose
        # alors l'empreinte connue, sans quoi l'essai ne mesurerait rien.
        from odoo.addons.bf_email_management.models.bf_email_extension import ICONES_ODOO
        import hashlib
        if hashlib.sha1(brut).hexdigest() not in ICONES_ODOO:
            self.skipTest("favicon d'origine remplacé sur cette base")
        site.favicon = base64.b64encode(brut)
        self.company.sudo().logo = _png(400, 100, (10, 200, 10, 255))
        source, image = self._icone()
        self.assertEqual(source, "logo")
        self.assertEqual(image.size[0], image.size[1])
        # Le logo en largeur est CENTRÉ : bandes transparentes en haut et en bas.
        self.assertEqual(image.getpixel((image.size[0] // 2, 2))[3], 0)
        self.assertEqual(image.getpixel((image.size[0] // 2, image.size[1] // 2))[:3], (10, 200, 10))

    def test_rien_a_soi_rend_404(self):
        with file_open("base/static/img/res_company_logo.png", "rb") as f:
            logo_odoo = base64.b64encode(f.read())
        if "website" in self.env:
            # ⚠️ Odoo refuse d'ENREGISTRER un favicon illisible (`website.write`
            # le repasse par `image_process`) : le favicon d'origine, ici.
            with file_open("web/static/img/favicon.ico", "rb") as f:
                brut = f.read()
            from odoo.addons.bf_email_management.models.bf_email_extension import ICONES_ODOO
            import hashlib
            if hashlib.sha1(brut).hexdigest() not in ICONES_ODOO:
                self.skipTest("favicon d'origine remplacé sur cette base")
            self._site().favicon = base64.b64encode(brut)
        self.company.sudo().logo = logo_odoo
        self.assertIsNone(self._icone(), "le logo d'origine d'Odoo n'est pas celui de la société")

    def test_image_illisible_ou_svg_rend_rien(self):
        from odoo.addons.bf_email_management.models.bf_email_extension import _icone_carree
        self.assertIsNone(_icone_carree(b"pas une image"))
        self.assertIsNone(_icone_carree(b'<svg xmlns="http://www.w3.org/2000/svg"/>'))
        self.assertIsNone(_icone_carree(b""))

    def test_icone_exige_le_jeton(self):
        reponse = self.url_open(BASE + "/extension/icon", timeout=30)
        self.assertEqual(reponse.status_code, 401)

    # ------------------------------------------------------------ recherche
    def test_config_annonce_la_recherche_transversale(self):
        reponse = self._get("/extension/open?header=t-essai@test.invalid")
        self.assertEqual(reponse.status_code, 200, reponse.text)
        config = reponse.json()["config"]
        self.assertIs(config["target_search"], True)
        modeles = [m["model"] for m in config["target_models"]]
        self.assertIn("project.task", modeles)
        # L'ancienne liste reste, pour Symbifox Mobile et les vieux paquets.
        self.assertTrue(config["routable_models"])

    def test_raccourci_et_url_comme_le_web(self):
        projet = self.env["project.project"].sudo().create({"name": "Projet essai"})
        tache = self.env["project.task"].sudo().create(
            {"name": "Tâche essai", "project_id": projet.id, "user_ids": [(4, self.owner.id)]})
        for saisie in ("task:%d" % tache.id, "project.task,%d" % tache.id,
                       "https://bf.example/odoo/project.task/%d" % tache.id):
            reponse = self._get("/extension/targets?q=%s" % saisie)
            self.assertEqual(reponse.status_code, 200, reponse.text)
            groupes = reponse.json()
            self.assertEqual((groupes[0]["model"], groupes[0]["results"][0]["id"]),
                             ("project.task", tache.id), saisie)

    def test_filtre_par_modele_rare(self):
        if "calendar.event" not in self.env:
            self.skipTest("calendar absent")
        rdv = self.env["calendar.event"].with_user(self.owner).create(
            {"name": "Rencontre Zorglub essai", "partner_ids": [(4, self.owner.partner_id.id)]})
        reponse = self._get("/extension/targets?q=Zorglub&model=calendar.event")
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual([r["id"] for r in reponse.json()[0]["results"]], [rdv.id])

    def test_modele_sans_chatter_refuse(self):
        reponse = self._get("/extension/targets?q=abc&model=res.currency")
        self.assertEqual(reponse.status_code, 400, reponse.text)
        self.assertEqual(reponse.json()["error"], "model_not_allowed")

    # ------------------------------------------------------------ classer
    def test_classer_dans_un_modele_hors_de_l_ancienne_liste(self):
        if "calendar.event" not in self.env:
            self.skipTest("calendar absent")
        rdv = self.env["calendar.event"].with_user(self.owner).create(
            {"name": "RDV essai", "partner_ids": [(4, self.owner.partner_id.id)]})
        reponse = self._poster("/route", {"email_id": self.email.id,
                                         "res_model": "calendar.event", "res_id": rdv.id})
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(reponse.json()["record"]["model"], "calendar.event")
        self.assertTrue(rdv.message_ids.filtered(lambda m: m.subject == "Courriel essai"))

    def test_classer_suit_la_liste_restreinte_du_web(self):
        """`bf_chatter_target.models` restreint l'assistant web : `/route` suit
        le MÊME ensemble. Un modèle à chatter que la liste écarte est refusé."""
        if "calendar.event" not in self.env:
            self.skipTest("calendar absent")
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_chatter_target.models", "res.partner")
        rdv = self.env["calendar.event"].with_user(self.owner).create(
            {"name": "RDV restreint essai", "partner_ids": [(4, self.owner.partner_id.id)]})
        self.assertTrue(rdv.with_user(self.owner).has_access("write"))
        reponse = self._poster("/route", {"email_id": self.email.id,
                                         "res_model": "calendar.event", "res_id": rdv.id})
        self.assertNotEqual(reponse.status_code, 200, reponse.text)
        self.assertFalse(rdv.message_ids.filtered(lambda m: m.subject == "Courriel essai"))

    def test_classer_refuse_un_modele_sans_chatter(self):
        reponse = self._poster("/route", {"email_id": self.email.id,
                                         "res_model": "res.currency", "res_id": 1})
        self.assertNotEqual(reponse.status_code, 200)

    def test_classer_exige_l_ecriture_meme_quand_mail_ne_l_exige_pas(self):
        """`blog.post` porte `_mail_post_access = 'read'` : la couche mail laisse
        poster qui sait LIRE. Seule la garde d'écriture de `mobile_route` refuse
        ici ; un mutant qui la retire doit faire échouer cet essai."""
        if "blog.post" not in self.env:
            self.skipTest("website_blog absent")
        blogue = self.env["blog.blog"].sudo().create({"name": "Blogue essai"})
        billet = self.env["blog.post"].sudo().create(
            {"name": "Billet essai", "blog_id": blogue.id, "is_published": True})
        lu = billet.with_user(self.owner)
        # Préconditions : lisible, pas inscriptible, et mail laisserait poster.
        self.assertTrue(lu.has_access("read"))
        self.assertFalse(lu.has_access("write"))
        self.assertEqual(type(billet)._mail_post_access, "read")
        reponse = self._poster("/route", {"email_id": self.email.id,
                                         "res_model": "blog.post", "res_id": billet.id})
        self.assertNotEqual(reponse.status_code, 200, reponse.text)
        self.assertFalse(billet.message_ids.filtered(lambda m: m.subject == "Courriel essai"))

    def test_classer_refuse_une_fiche_non_inscriptible(self):
        """Élargir les modèles n'élargit pas les droits : `_import_into_chatter`
        écrit en droits élevés, la garde d'écriture reste celle de la personne."""
        autre = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Autre essai", "login": "autre.essai@test.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        if "calendar.event" not in self.env:
            self.skipTest("calendar absent")
        prive = self.env["calendar.event"].with_user(autre).create(
            {"name": "Privé essai", "privacy": "private",
             "partner_ids": [(6, 0, [autre.partner_id.id])]})
        reponse = self._poster("/route", {"email_id": self.email.id,
                                         "res_model": "calendar.event", "res_id": prive.id})
        self.assertNotEqual(reponse.status_code, 200, reponse.text)
        self.assertFalse(prive.sudo().message_ids.filtered(lambda m: m.subject == "Courriel essai"))
