"""L'extension propose les agendas et contacts de l'instance, et le
poste apparié reçoit sa clé ``dav`` sans mot de passe retapé.

Chaque essai porte la valeur qui ferait passer une version fautive : une clé
qui ouvrirait l'API, une seconde clé émise par un double clic, une clé qui
survit à CHAQUE chemin de révocation (logout, expiration, cascade, suppression),
l'id d'une clé d'autrui planté sur son propre appareil, une clé retirée à la
main que le poste croirait encore vivante.
"""
import json

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged

BASE = "/bf_email_management/mobile/v1"


@tagged("post_install", "-at_install")
class TestExtensionDav(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "bf.dav.service" not in cls.env:
            return
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.owner = Users.create({
            "name": "Porteur essai", "login": "ext.essai@test.invalid",
            "password": "ext.essai@test.invalid", "email": "ext.essai@test.invalid",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.autre = Users.create({
            "name": "Autre essai", "login": "autre.essai@test.invalid",
            "password": "autre.essai@test.invalid", "email": "autre.essai@test.invalid",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.Device = cls.env["bf.email.mobile.device"]
        cls.device = cls.Device._issue(cls.owner.id, name="Thunderbird (linux)")
        cls.env.cr.flush()

    def setUp(self):
        super().setUp()
        if "bf.dav.service" not in self.env:
            self.skipTest("bf_dav_server absent")
        from odoo.addons.bf_dav_server.models.res_users import clear_auth_cache
        self.clear_auth_cache = clear_auth_cache

    # ------------------------------------------------------------ outils
    def _auth(self, device=None):
        return {"Authorization": "Bearer %s" % (device or self.device).device_token}

    def _get(self, chemin, device=None):
        return self.url_open(BASE + chemin, headers=self._auth(device), timeout=30)

    def _poster(self, chemin, charge, device=None):
        return self.url_open(
            BASE + chemin, data=json.dumps(charge).encode(),
            headers=dict(self._auth(device), **{"Content-Type": "application/json"}), timeout=30)

    def _accepte(self, login, cle):
        """Le serveur DAV accepte-t-il ce couple, cache d'authentification vidé ?"""
        self.clear_auth_cache()
        return self.env["res.users"].sudo()._bf_dav_authenticate(login, cle, "127.0.0.9")

    def _emettre(self, device=None, **charge):
        r = self._poster("/extension/dav/key", charge, device)
        self.assertEqual(r.status_code, 200, r.text)
        # La réponse porte un secret : aucun cache ne doit la garder.
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        return r.json()

    def _cles_dav(self, user):
        return self.env["res.users.apikeys"].sudo().search(
            [("user_id", "=", user.id), ("scope", "=", "dav")])

    # ------------------------------------------------------------ lecture
    def test_config_annonce_dav(self):
        config = self.env["bf.email"].with_user(self.owner)._extension_config()
        self.assertIs(config["dav"], True)

    def test_etat_sans_cle(self):
        r = self._get("/extension/dav")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["login"], self.owner.login)
        self.assertTrue(data["caldav"].endswith("/dav/calendars/%d/" % self.owner.id))
        self.assertTrue(data["carddav"].endswith("/dav/addressbooks/%d/" % self.owner.id))
        self.assertTrue(data["server"].startswith("http"))
        self.assertNotIn("/dav", data["server"])
        # Ce que le serveur DAV servira : l'agenda personnel (créé au besoin)
        # et le carnet de la société.
        self.assertTrue(data["calendars"])
        societe = self.env["bf.dav.addressbook"].sudo().search([("kind", "=", "company")], limit=1)
        if societe:
            self.assertIn(societe.name, data["addressbooks"])
        self.assertEqual(data["key"], {"exists": False, "created": False})

    def test_sans_jeton_401(self):
        r = self.url_open(BASE + "/extension/dav", timeout=30)
        self.assertEqual(r.status_code, 401)
        r = self.url_open(BASE + "/extension/dav/key", data=b"{}", timeout=30,
                          headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 401)

    # ------------------------------------------------------------ émission
    def test_emission_cle_dav_seulement(self):
        data = self._emettre()
        cle = data["key"]
        self.assertEqual(data["login"], self.owner.login)
        self.assertEqual(self._accepte(self.owner.login, cle), self.owner.id)
        # ⛔ Jamais l'API : une clé sans portée ouvrirait tout XML-RPC.
        Keys = self.env["res.users.apikeys"].sudo()
        self.assertFalse(Keys._check_credentials(scope="rpc", key=cle))
        self.device.invalidate_recordset()
        ligne = Keys.browse(self.device.dav_key_id).exists()
        self.assertEqual(ligne.scope, "dav")
        self.assertEqual(ligne.user_id, self.owner)
        self.assertIn("Thunderbird (linux)", ligne.name)
        # L'état le dit ensuite, sans jamais rendre la clé.
        etat = self._get("/extension/dav").json()
        self.assertIs(etat["key"]["exists"], True)
        self.assertNotIn(cle, json.dumps(etat))

    def test_deuxieme_emission_refusee_sans_remplacer(self):
        premiere = self._emettre()["key"]
        r = self._poster("/extension/dav/key", {})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"], "key_exists")
        # `replace` doit être VRAI, pas seulement présent.
        r = self._poster("/extension/dav/key", {"replace": "yes"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self._accepte(self.owner.login, premiere), self.owner.id)
        self.assertEqual(len(self._cles_dav(self.owner)), 1)

    def test_remplacer_revoque_l_ancienne(self):
        premiere = self._emettre()["key"]
        seconde = self._emettre(replace=True)["key"]
        self.assertNotEqual(premiere, seconde)
        self.assertFalse(self._accepte(self.owner.login, premiere))
        self.assertEqual(self._accepte(self.owner.login, seconde), self.owner.id)
        self.assertEqual(len(self._cles_dav(self.owner)), 1)

    def test_cle_retiree_a_la_main(self):
        self._emettre()
        self.device.invalidate_recordset()
        self.env["res.users.apikeys"].sudo().browse(self.device.dav_key_id)._remove()
        etat = self._get("/extension/dav").json()
        self.assertIs(etat["key"]["exists"], False)
        # Pas de 409 : il n'y a plus rien à remplacer.
        self.assertTrue(self._emettre()["key"])

    def test_cle_d_une_autre_personne_jamais_touchee(self):
        """Une clé `dav` d'autrui dont l'id serait resté sur l'appareil."""
        sienne = self.env["res.users.apikeys"].with_user(self.autre).sudo()._generate(
            "dav", "Sienne", None)
        ligne = self._cles_dav(self.autre)
        self.device.sudo().write({"dav_key_id": ligne.id})
        self.assertFalse(self.device._bf_dav_cle())
        self.device.sudo().write({"active": False})
        self.assertTrue(ligne.exists())
        self.assertEqual(self._accepte(self.autre.login, sienne), self.autre.id)

    def test_dav_key_id_protege(self):
        device = self.Device._issue(self.owner.id, name="Poste protégé")
        with self.assertRaises(AccessError):
            device.with_user(self.owner).write({"dav_key_id": 1})

    # ------------------------------------------------------------ révocations
    def _poste_avec_cle(self, nom):
        device = self.Device._issue(self.owner.id, name=nom)
        self.env.cr.flush()
        cle = self._emettre(device)["key"]
        device.invalidate_recordset()
        self.assertTrue(device.dav_key_id)
        return device, cle

    def _morte(self, device, cle):
        device.invalidate_recordset()
        self.assertFalse(self._accepte(self.owner.login, cle))
        self.assertFalse(device.dav_key_id)

    def test_logout_revoque_la_cle(self):
        device, cle = self._poste_avec_cle("Poste logout")
        r = self._poster("/logout", {}, device)
        self.assertEqual(r.status_code, 200, r.text)
        self._morte(device, cle)

    def _vieillir(self, device, jours=100):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_email_mobile_device SET last_seen = now() at time zone 'utc'"
            " - %s * interval '1 day' WHERE id = %s", [jours, device.id])
        device.invalidate_recordset()

    def test_expiration_revoque_la_cle(self):
        """Par le VRAI chemin : le jeton d'un appareil inactif se présente,
        `_resolve` le révoque, et la clé part avec lui."""
        device, cle = self._poste_avec_cle("Poste expiré")
        self._vieillir(device)
        r = self._get("/extension/dav", device)
        self.assertEqual(r.status_code, 401)
        self._morte(device, cle)
        self.assertFalse(device.active)

    def test_balayage_des_appareils_oublies(self):
        """🔴 Un poste qui ne présente plus jamais son jeton (dissocié hors
        ligne, extension retirée) : le cron le révoque, clé comprise."""
        device, cle = self._poste_avec_cle("Poste oublié")
        sans_cle = self.Device._issue(self.owner.id, name="Poste oublié sans clé")
        frais, cle_fraiche = self._poste_avec_cle("Poste vivant")
        self._vieillir(device)
        self._vieillir(sans_cle)
        self.Device._gc_pending()
        self._morte(device, cle)
        self.assertFalse(device.active)
        # Sans clé, rien à reprendre : il expirera à son prochain appel.
        sans_cle.invalidate_recordset()
        self.assertTrue(sans_cle.active)
        self.assertEqual(self._accepte(self.owner.login, cle_fraiche), self.owner.id)
        frais.invalidate_recordset()
        self.assertTrue(frais.active)

    def test_active_zero_revoque_aussi(self):
        device, cle = self._poste_avec_cle("Poste à zéro")
        device.sudo().write({"active": 0})
        self._morte(device, cle)

    def test_cle_rpc_de_la_personne_jamais_touchee(self):
        """Une clé SANS portée (elle ouvre l'API) de la même personne, dont
        l'id serait resté sur l'appareil : ni rendue pour la sienne, ni effacée."""
        self.env["res.users.apikeys"].with_user(self.owner).sudo()._generate(
            None, "RPC essai", None)
        rpc = self.env["res.users.apikeys"].sudo().search(
            [("user_id", "=", self.owner.id), ("name", "=", "RPC essai")])
        device = self.Device._issue(self.owner.id, name="Poste à clé RPC")
        device.sudo().write({"dav_key_id": rpc.id})
        self.assertFalse(device._bf_dav_cle())
        device.sudo().write({"active": False})
        self.assertTrue(rpc.exists())

    def test_emettre_leve_le_blocage_du_login(self):
        """L'ancienne clé échouait en boucle : le login était bloqué cinq
        minutes, nouvelle clé comprise. L'émission lève le blocage."""
        import time
        from odoo.addons.bf_dav_server.models import res_users as dav
        cle_bloc = "10.9.9.9|%s" % self.owner.login
        autre = "10.9.9.9|%s" % self.autre.login
        with dav._AUTH_LOCK:
            dav._FAILS[cle_bloc] = (10, time.monotonic() + 300)
            dav._FAILS[autre] = (10, time.monotonic() + 300)
        try:
            self.Device.browse(self.device.id)._bf_dav_emettre()
            self.assertNotIn(cle_bloc, dav._FAILS)
            self.assertIn(autre, dav._FAILS, "le blocage d'une AUTRE personne reste")
        finally:
            with dav._AUTH_LOCK:
                dav._FAILS.pop(cle_bloc, None)
                dav._FAILS.pop(autre, None)

    def test_cascade_revoque_la_cle_de_l_approuve(self):
        parent, _cle_parent = self._poste_avec_cle("Poste approbateur")
        enfant, cle_enfant = self._poste_avec_cle("Poste approuvé")
        enfant.sudo().write({"approved_by_device_id": parent.id})
        parent.sudo().write({"active": False})
        self._morte(enfant, cle_enfant)

    def test_suppression_revoque_la_cle(self):
        device, cle = self._poste_avec_cle("Poste supprimé")
        device.sudo().unlink()
        self.assertFalse(self._accepte(self.owner.login, cle))
