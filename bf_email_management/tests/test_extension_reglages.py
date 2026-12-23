"""Extension Thunderbird 0.7 : organisation et répondre-à des
identités, réglages de l'extension par personne, session web par le jeton.

Chaque essai porte la valeur qui ferait passer une version fautive : une
adresse de réponse double, un jeton glissé dans les réglages, le ticket rejoué
ou périmé, un renvoi vers un autre site, et la session d'une autre personne
qu'un ticket remplacerait.
"""
import json
import urllib.parse
from datetime import timedelta

from odoo import fields, http
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, tagged

BASE = "/bf_email_management/mobile/v1"
PAGE = "/bf_email_management/web_session"
EXTENSION = "moz-extension://8c1d5e0a-0000-4000-8000-000000000001"


@tagged("post_install", "-at_install")
class TestExtensionReglages(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupe = cls.env.ref("base.group_user")
        cls.owner = Users.create({
            "name": "Porteur essai", "login": "ext.essai@test.invalid",
            "password": "ext.essai@test.invalid",
            "email": "ext.essai@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        cls.voisin = Users.create({
            "name": "Voisine essai", "login": "voisine.essai@test.invalid",
            "password": "voisine.essai@test.invalid",
            "email": "voisine.essai@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        cls.identite = cls.env["bf.email.identity"].sudo().create({
            "user_id": cls.owner.id, "name": "Porteur essai",
            "email": "ventes.essai@test.invalid", "verified": True,
            "organization": "Atelier Essai inc.",
            "reply_to": "facturation.essai@test.invalid",
        })
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Thunderbird (linux)")
        cls.device_voisin = cls.env["bf.email.mobile.device"]._issue(
            cls.voisin.id, name="Thunderbird (win)")
        cls.env.cr.flush()

    # ------------------------------------------------------------ outils
    def _auth(self, device=None):
        return {"Authorization": "Bearer %s" % (device or self.device).device_token}

    def _poster(self, chemin, charge, device=None):
        return self.url_open(
            BASE + chemin, data=json.dumps(charge).encode(),
            headers=dict(self._auth(device), **{"Content-Type": "application/json"}),
            timeout=30)

    def _allumer(self, valeur="1"):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.extension_web_session", valeur)

    def _ticket(self, device=None):
        reponse = self._poster("/extension/web_session", {}, device)
        self.assertEqual(reponse.status_code, 200, reponse.text)
        return reponse.json()["ticket"]

    def _echanger(self, ticket, suite=None, origine=EXTENSION):
        donnees = {"ticket": ticket}
        if suite is not None:
            donnees["next"] = suite
        entetes = {"Origin": origine} if origine is not None else {}
        return self.url_open(PAGE, data=donnees, headers=entetes,
                             allow_redirects=False, timeout=30)

    def _uid_de_la_session(self):
        # Le DERNIER témoin posé : `authenticate` et la page d'échange en
        # posent chacun un, et `cookies.get` lève devant deux homonymes.
        sids = [c.value for c in self.opener.cookies if c.name == "session_id"]
        if not sids:
            return None
        return http.root.session_store.get(sids[-1]).uid

    def _lieu(self, reponse):
        """Le chemin de la redirection, requête comprise, sans l'hôte.
        🔴 Pas `endswith` : « /web/login?redirect=/odoo/bf-email » finit
        aussi par la boîte, et un refus passait pour une réussite."""
        lieu = urllib.parse.urlsplit(reponse.headers["Location"])
        return lieu.path + (("?" + lieu.query) if lieu.query else "")

    # ------------------------------------------------------- identités
    def test_identites_portent_organisation_et_repondre_a(self):
        reponse = self.url_open(BASE + "/extension/identities",
                                headers=self._auth(), timeout=30)
        self.assertEqual(reponse.status_code, 200)
        par_adresse = {i["email"]: i for i in reponse.json()["identities"]}
        ventes = par_adresse["ventes.essai@test.invalid"]
        self.assertEqual(ventes["organization"], "Atelier Essai inc.")
        self.assertEqual(ventes["reply_to"], "facturation.essai@test.invalid")
        # Une identité sans les deux rend des chaînes vides, jamais False :
        # le poste lit « vide » comme « ne touche à rien ».
        nues = [i for i in par_adresse.values()
                if i["email"] != "ventes.essai@test.invalid"]
        for identite in nues:
            self.assertEqual(identite["organization"], "")
            self.assertEqual(identite["reply_to"], "")

    def test_repondre_a_refuse_deux_adresses_et_une_adresse_fautive(self):
        for valeur in ("a@test.invalid, b@test.invalid",
                       "a@test.invalid; b@test.invalid",
                       "pas une adresse"):
            with self.subTest(valeur=valeur), self.assertRaises(ValidationError):
                with self.env.cr.savepoint():
                    self.identite.write({"reply_to": valeur})
        self.identite.write({"reply_to": "Facturation <facture@test.invalid>"})
        self.identite.write({"reply_to": False})

    def test_repondre_a_ne_touche_pas_un_envoi_d_odoo(self):
        """Le champ sert au poste. Un composeur qui choisit l'identité garde
        le « Répondre à » d'Odoo (la fiche), pas celui de l'identité."""
        tache = self.env["res.partner"].create({"name": "Fiche essai"})
        composeur = self.env["mail.compose.message"].with_user(self.owner).with_context(
            default_model="res.partner", default_res_ids=[tache.id],
            default_composition_mode="comment").create({
                "body": "<p>Bonjour</p>", "bf_identity_id": self.identite.id})
        valeurs = composeur._prepare_mail_values([tache.id])[tache.id]
        self.assertNotEqual(valeurs.get("reply_to"), "facturation.essai@test.invalid")

    # ------------------------------------------------------- réglages
    def test_reglages_vides_puis_deposes_puis_relus(self):
        vide = self.url_open(BASE + "/extension/settings",
                             headers=self._auth(), timeout=30).json()
        self.assertEqual(vide, {"settings": None, "updated_at": None})
        depot = self._poster("/extension/settings", {"settings": {
            "sig_auto": True, "sig_alias": False, "langue": "fr"}})
        self.assertEqual(depot.status_code, 200, depot.text)
        self.assertTrue(depot.json()["updated_at"])
        relu = self.url_open(BASE + "/extension/settings",
                             headers=self._auth(), timeout=30).json()
        self.assertEqual(relu["settings"],
                         {"sig_auto": True, "sig_alias": False, "langue": "fr"})
        # La voisine ne lit pas ceux du porteur.
        chez_elle = self.url_open(BASE + "/extension/settings",
                                  headers=self._auth(self.device_voisin), timeout=30)
        self.assertEqual(chez_elle.json()["settings"], None)

    def test_reglages_refusent_ce_qui_ferait_un_coffre(self):
        cas = {
            "secret_key": {"jeton_bf": "abc"},
            "bad_value": {"instances": [{"origine": "x"}]},
            "bad_key": {"Majuscule": True},
            "value_too_long": {"note": "x" * 501},
            "not_an_object": ["sig_auto"],
            "too_large": {"c%02d" % i: "y" * 400 for i in range(25)},
        }
        for code, charge in cas.items():
            with self.subTest(code=code):
                reponse = self._poster("/extension/settings", {"settings": charge})
                self.assertEqual(reponse.status_code, 400, reponse.text)
                self.assertEqual(reponse.json()["error"], code)
        # NaN passe `json.loads` ; il ne doit pas passer le dépôt.
        brut = b'{"settings": {"sig_auto": NaN}}'
        reponse = self.url_open(
            BASE + "/extension/settings", data=brut,
            headers=dict(self._auth(), **{"Content-Type": "application/json"}), timeout=30)
        self.assertEqual(reponse.status_code, 400, reponse.text)
        self.assertEqual(reponse.json()["error"], "bad_value")
        self.assertFalse(self.owner.sudo().bf_email_extension_settings)

    def test_reglages_illisibles_par_un_autre_interne(self):
        self.owner.sudo().bf_email_extension_settings = '{"sig_auto": true}'
        lu = self.owner.with_user(self.voisin).read(["name"])
        self.assertNotIn("bf_email_extension_settings", lu[0])
        with self.assertRaises(Exception):
            self.owner.with_user(self.voisin).read(["bf_email_extension_settings"])

    # --------------------------------------------------- session web
    def test_eteint_par_defaut(self):
        self.assertFalse(self.env["bf.email.mobile.device"]._web_session_enabled())
        reponse = self._poster("/extension/web_session", {})
        self.assertEqual(reponse.status_code, 403)
        self.assertEqual(reponse.json()["error"], "disabled")

    def test_ticket_ouvre_la_session_une_seule_fois(self):
        self._allumer()
        ticket = self._ticket()
        # Haché en base, jamais en clair.
        self.device.invalidate_recordset()
        self.assertNotIn(ticket, json.dumps(self.device.sudo().read()[0], default=str))
        reponse = self._echanger(ticket)
        self.assertIn(reponse.status_code, (302, 303))
        self.assertEqual(self._lieu(reponse), "/odoo/bf-email")
        self.assertEqual(self._uid_de_la_session(), self.owner.id)
        self.device.invalidate_recordset()
        self.assertEqual(self.device.web_session_count, 1)
        self.assertTrue(self.device.web_session_last)
        # Rejoué dans un navigateur vierge : la page de connexion.
        self.opener.cookies.clear()
        rejoue = self._echanger(ticket)
        self.assertIn("/web/login?", rejoue.headers["Location"])
        self.assertIsNone(self._uid_de_la_session())

    def test_ticket_perime_poste_revoque_reglage_eteint(self):
        self._allumer()
        perime = self._ticket()
        self.device.sudo().web_ticket_expiry = fields.Datetime.now() - timedelta(seconds=1)
        self.assertIn("/web/login?", self._echanger(perime).headers["Location"])

        revoque = self._ticket()
        self.device.sudo().active = False
        self.assertIn("/web/login?", self._echanger(revoque).headers["Location"])
        self.device.sudo().active = True

        eteint = self._ticket()
        self._allumer("0")
        self.assertIn("/web/login?", self._echanger(eteint).headers["Location"])
        self.assertIsNone(self._uid_de_la_session())

    def test_usager_archive_ou_portail_n_ouvre_rien(self):
        self._allumer()
        ticket = self._ticket()
        self.owner.sudo().active = False
        self.assertIn("/web/login?", self._echanger(ticket).headers["Location"])
        self.assertIsNone(self._uid_de_la_session())

    def test_renvoi_jamais_hors_de_symbifox(self):
        self._allumer()
        for suite in ("//evil.test/odoo", "https://evil.test", "/odoo//evil.test",
                      "/odoo\\evil.test", "/web/login", "/odoox",
                      "/odoo/../web/database/manager", "/odoo/.%2e/web",
                      "/odoo/%2F%2Fevil.test", "/odoo/x\tz"):
            with self.subTest(suite=suite):
                self.opener.cookies.clear()
                reponse = self._echanger(self._ticket(), suite)
                self.assertEqual(self._lieu(reponse), "/odoo/bf-email")
                self.assertEqual(self._uid_de_la_session(), self.owner.id)
        self.opener.cookies.clear()
        bon = self._echanger(self._ticket(), "/odoo/action-12/5?debug=")
        self.assertEqual(self._lieu(bon), "/odoo/action-12/5?debug=")

    def test_session_d_une_autre_personne_n_est_pas_remplacee(self):
        """Le ticket de la voisine posté dans le navigateur du porteur, déjà
        connecté : il reste le porteur, et le ticket est brûlé."""
        self._allumer()
        self.authenticate(self.owner.login, self.owner.login)
        ticket = self._ticket(self.device_voisin)
        reponse = self._echanger(ticket)
        self.assertEqual(self._lieu(reponse), "/odoo/bf-email")
        self.assertEqual(self._uid_de_la_session(), self.owner.id)
        self.device_voisin.invalidate_recordset()
        self.assertEqual(self.device_voisin.web_session_count, 0)
        self.assertFalse(self.device_voisin.sudo().web_ticket_hash)

    def test_ticket_d_un_poste_ne_sert_pas_a_un_autre(self):
        """Le nouveau ticket remplace l'ancien : un ticket oublié dans un
        onglet ne s'ajoute pas à celui de la minute suivante."""
        self._allumer()
        premier = self._ticket()
        second = self._ticket()
        self.assertIn("/web/login?", self._echanger(premier).headers["Location"])
        self.opener.cookies.clear()
        self.assertEqual(self._lieu(self._echanger(second)), "/odoo/bf-email")
        self.assertEqual(self._uid_de_la_session(), self.owner.id)

    # ------------------------------------------- origine du ticket
    def test_seule_une_page_d_extension_peut_poster_le_ticket(self):
        """Chrome n'envoie pas le témoin de session sur un POST venu d'un
        autre site : sans cette garde, un site qui postait le ticket d'un
        collègue connectait la victime dans le compte de ce collègue."""
        self._allumer()
        for origine in (None, "null", "https://evil.test", "http://localhost:8069"):
            with self.subTest(origine=origine):
                self.opener.cookies.clear()
                reponse = self._echanger(self._ticket(), origine=origine)
                self.assertIn("/web/login?", reponse.headers["Location"])
                self.assertIsNone(self._uid_de_la_session())
        self.device.invalidate_recordset()
        self.assertEqual(self.device.web_session_count, 0)

    def test_le_ticket_est_brule_en_base_avant_la_session(self):
        """Effacé par SQL, pas en cache : une lecture brute le voit déjà."""
        self._allumer()
        ticket = self._ticket()
        Device = self.env["bf.email.mobile.device"]
        self.env.flush_all()
        self.assertEqual(Device._redeem_web_ticket(ticket), self.device)
        self.env.cr.execute(
            "SELECT web_ticket_hash FROM bf_email_mobile_device WHERE id = %s",
            [self.device.id])
        self.assertIsNone(self.env.cr.fetchone()[0])
        self.assertFalse(Device._redeem_web_ticket(ticket))

    def test_revoquer_le_poste_ferme_sa_session_web(self):
        self._allumer()
        self.assertEqual(self._lieu(self._echanger(self._ticket())), "/odoo/bf-email")
        self.assertEqual(self._uid_de_la_session(), self.owner.id)
        # Encore valable tant que le poste vit.
        self.url_open("/web/session/get_session_info", data=json.dumps({}).encode(),
                      headers={"Content-Type": "application/json"}, timeout=30)
        self.assertEqual(self._uid_de_la_session(), self.owner.id)
        self.device.sudo().active = False
        self.env.flush_all()
        self.url_open("/web/session/get_session_info", data=json.dumps({}).encode(),
                      headers={"Content-Type": "application/json"}, timeout=30)
        self.assertIsNone(self._uid_de_la_session())
        # Et elle ne revient pas si l'appareil revit.
        self.device.sudo().active = True
        self.env.flush_all()
        self.url_open("/web/session/get_session_info", data=json.dumps({}).encode(),
                      headers={"Content-Type": "application/json"}, timeout=30)
        self.assertIsNone(self._uid_de_la_session())

    def test_une_session_par_mot_de_passe_ne_depend_d_aucun_poste(self):
        self.authenticate(self.owner.login, self.owner.login)
        self.device.sudo().active = False
        self.env.flush_all()
        self.url_open("/web/session/get_session_info", data=json.dumps({}).encode(),
                      headers={"Content-Type": "application/json"}, timeout=30)
        self.assertEqual(self._uid_de_la_session(), self.owner.id)

    def test_l_admin_courriel_ne_detourne_pas_les_reponses(self):
        admin_courriel = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Admin courriel essai", "login": "admin.c.essai@test.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("bf_email_management.group_email_admin").id])],
        })
        identite = self.identite.with_user(admin_courriel)
        for champ, valeur in (("reply_to", "admin.c.essai@test.invalid"),
                              ("organization", "Autre")):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                with self.env.cr.savepoint():
                    identite.write({champ: valeur})
        # Notre garde, et pas la règle d'accès qui refuse aussi la création
        # pour autrui : sans elle, une règle assouplie demain laisserait passer.
        with self.assertRaisesRegex(AccessError, "Only the person themselves"), self.env.cr.savepoint():
            self.env["bf.email.identity"].with_user(admin_courriel).create({
                "user_id": self.owner.id, "name": "X", "email": "x.essai@test.invalid",
                "reply_to": "admin.c.essai@test.invalid"})
        # Le reste de l'identité, il le règle toujours.
        identite.write({"name": "Porteur renommé"})
        # La personne elle-même, oui.
        self.identite.with_user(self.owner).write({"reply_to": "moi.essai@test.invalid"})
