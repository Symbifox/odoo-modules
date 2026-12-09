"""Le cadre du panneau latéral, permis aux seules origines d'extension déclarées.

Chaque essai porte la valeur qui ferait passer une version fautive : une origine
web plantée par la relève, par « Mes appareils » ou en sudo, un saut de ligne
final qui passe la validation, un appareil révoqué qui garde son cadre,
l'interrupteur coupé qui laisse le cadre ouvert, une page hors du client web
élargie, une politique plus riche réécrite, un chargement ordinaire qui reçoit la
liste des origines, et le client web élargi quand personne n'a rien déclaré.
"""
import json
from datetime import timedelta
from urllib.parse import urlencode

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.http import Response
from odoo.tests import HttpCase, tagged

from ..models import bf_email_cadre_navigateur as cadre
from ..models.bf_email_mobile_device import TOKEN_IDLE_DAYS

BASE = "/bf_email_management/mobile/v1"
BRAVE = "chrome-extension://oecbphkcijlmkdkakfdgcdablfkeecon"
FIREFOX = "moz-extension://2b9d7c1e-28a3-4f30-9c51-7e0d1f4a8330"
AUTRE_FIREFOX = "moz-extension://0f9d7c1e-28a3-4f30-9c51-7e0d1f4a8331"
CADRE = {"Sec-Fetch-Dest": "iframe"}


@tagged("post_install", "-at_install")
class TestCadreNavigateur(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupe = cls.env.ref("base.group_user")
        cls.owner = Users.create({
            "name": "Porteur Cadre", "login": "cadre.owner@test.invalid",
            "password": "cadre.owner@test.invalid", "email": "cadre.owner@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        cls.collegue = Users.create({
            "name": "Collègue Cadre", "login": "cadre.collegue@test.invalid",
            "password": "cadre.collegue@test.invalid", "email": "cadre.collegue@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        Device = cls.env["bf.email.mobile.device"]
        cls.device = Device._issue(cls.owner.id, name="Brave", platform="navigateur")
        cls.jeton = cls.device.device_token
        cls.device_collegue = Device._issue(cls.collegue.id, name="Firefox", platform="navigateur")
        cls.jeton_collegue = cls.device_collegue.device_token
        # Aucune origine d'avant l'essai (une base d'essai peut en porter).
        Device.sudo().search([]).write({"extension_origin": False})
        cls.env["ir.config_parameter"].sudo().set_param(cadre.PARAM_INTERRUPTEUR, "1")

    def _arrivees(self, ext=None, jeton=None):
        q = f"?{urlencode({'ext': ext})}" if ext is not None else ""
        r = self.url_open(f"{BASE}/extension/arrivals{q}",
                          headers={"Authorization": f"Bearer {jeton or self.jeton}"}, timeout=30)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return json.loads(r.text)

    def _politique(self, chemin, cadre_=True):
        r = self.url_open(chemin, allow_redirects=False, timeout=60,
                          headers=CADRE if cadre_ else None)
        return r.headers.get("Content-Security-Policy"), r.headers.get("X-Frame-Options")

    # ── Déclarer ─────────────────────────────────────────────────────────────
    def test_une_origine_d_extension_ouvre_le_cadre_de_la_connexion(self):
        self.assertIs(self._arrivees(BRAVE)["frame"], True)
        self.device.invalidate_recordset(["extension_origin"])
        self.assertEqual(self.device.extension_origin, BRAVE)
        csp, xfo = self._politique("/web/login")
        self.assertEqual(csp, f"frame-ancestors 'self' {BRAVE}")
        self.assertEqual(xfo, "SAMEORIGIN", "X-Frame-Options reste pour les vieux navigateurs")

    def test_la_connexion_ordinaire_ne_sert_pas_la_liste(self):
        self._arrivees(BRAVE)
        self.assertEqual(self._politique("/web/login", cadre_=False),
                         ("frame-ancestors 'self'", "SAMEORIGIN"),
                         "la liste des origines n'est servie qu'à un chargement de cadre")

    def test_le_client_web_sans_sec_fetch_dest_comme_par_le_travailleur_de_service(self):
        # Le travailleur de service d'Odoo refait la navigation du cadre : la
        # requête arrive SANS `Sec-Fetch-Dest: iframe`, et le cadre doit passer.
        self._arrivees(BRAVE)
        self.authenticate("cadre.owner@test.invalid", "cadre.owner@test.invalid")
        r = self.url_open("/odoo", allow_redirects=False, timeout=60)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Content-Security-Policy"), f"frame-ancestors {BRAVE}")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")

    def test_le_vrai_client_web_en_cadre_sans_self_et_pour_la_personne(self):
        self._arrivees(BRAVE)
        self._arrivees(FIREFOX, jeton=self.jeton_collegue)
        self.authenticate("cadre.owner@test.invalid", "cadre.owner@test.invalid")
        r = self.url_open("/odoo", allow_redirects=False, timeout=60, headers=CADRE)
        self.assertEqual(r.status_code, 200, "la page du client web, pas une redirection")
        self.assertEqual(r.headers.get("Content-Security-Policy"), f"frame-ancestors {BRAVE}",
                         "ni 'self' (Odoo l'interdisait), ni l'origine d'une collègue")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        # La connexion, elle, sert tout le monde : on ne sait pas encore qui.
        csp, _ = self._politique("/web/login")
        self.assertIn(BRAVE, csp)
        self.assertIn(FIREFOX, csp)

    def test_sans_session_le_client_web_ne_sert_pas_la_liste(self):
        # Il redirige vers la connexion : c'est elle qui porte la politique.
        self._arrivees(FIREFOX)
        for chemin in ("/odoo", "/odoo/action-bf_email_management.action_bf_email_inbox_owl", "/web"):
            r = self.url_open(chemin, allow_redirects=False, timeout=60, headers=CADRE)
            self.assertIn(r.status_code, (301, 302, 303), chemin)
            self.assertNotIn(FIREFOX, r.headers.get("Content-Security-Policy") or "", chemin)

    def test_une_origine_qui_n_est_pas_une_extension_ne_s_enregistre_pas(self):
        for mauvaise in ("https://evil.example", "chrome-extension:", "moz-extension:",
                         "chrome-extension://oecbphkcijlmkdkakfdgcdablfkeeco",  # 31
                         "chrome-extension://" + "a" * 33,
                         "chrome-extension://" + "a" * 5000,
                         "chrome-extension://oecbphkcijlmkdkakfdgcdablfkeeconz",
                         "chrome-extension://OECBPHKCIJLMKDKAKFDGCDABLFKEECON",
                         "moz-extension://2b9d7c1e-28a3-4f30-9c51-7e0d1f4a833",
                         "moz-extension://aa-2b9d7c1e-28a3-4f30-9c51-7e0d1f4a8330",
                         BRAVE + "\n", FIREFOX + "\n", BRAVE + "\r\n", "\n" + BRAVE,
                         BRAVE + "/", BRAVE + " https://evil.example", "*", "'self'", ""):
            self.assertIs(self._arrivees(mauvaise)["frame"], False, repr(mauvaise))
        self.device.invalidate_recordset(["extension_origin"])
        self.assertFalse(self.device.extension_origin)
        self.assertEqual(self._politique("/web/login")[0], "frame-ancestors 'self'")
        for mauvaise in (BRAVE + "\n", "chrome-extension://" + "a" * 33):
            self.assertFalse(cadre.origine_valide(mauvaise), repr(mauvaise))

    def test_sans_declaration_rien_ne_change(self):
        self.assertIs(self._arrivees()["frame"], False)
        csp, xfo = self._politique("/odoo")
        self.assertIsNone(csp, "le client web sans politique quand personne n'a rien déclaré")
        self.assertIn(xfo, ("DENY", None))
        self.assertEqual(self._politique("/web/login"), ("frame-ancestors 'self'", "SAMEORIGIN"))

    def test_une_nouvelle_installation_remplace_l_ancienne_origine(self):
        self._arrivees(FIREFOX)
        self._arrivees(AUTRE_FIREFOX)
        self.assertEqual(self._politique("/web/login")[0], f"frame-ancestors 'self' {AUTRE_FIREFOX}")

    # ── Qui peut l'écrire ────────────────────────────────────────────────────
    def test_ni_la_personne_ni_le_sudo_ne_plantent_une_origine(self):
        moi = self.device.with_user(self.owner).sudo(False)
        with self.assertRaises(AccessError):
            moi.write({"extension_origin": BRAVE})
        with self.assertRaises(ValidationError):
            self.device.sudo().write({"extension_origin": "https://evil.example"})
            self.device.sudo().flush_recordset()

    def test_meme_avec_le_droit_de_creer_la_personne_ne_pose_pas_d_origine(self):
        # Les internes n'ont pas le droit de créer un appareil : on le leur donne
        # ici, sinon l'ACL refuserait avant la garde et l'essai ne mesurerait rien.
        self.env["ir.model.access"].sudo().create({
            "name": "essai : création d'appareil",
            "model_id": self.env["ir.model"]._get_id("bf.email.mobile.device"),
            "group_id": self.env.ref("base.group_user").id,
            "perm_read": True, "perm_create": True,
        })
        Device = self.env["bf.email.mobile.device"].with_user(self.owner)
        Device.create({"user_id": self.owner.id, "name": "sans origine"})  # le droit joue
        with self.assertRaises(AccessError):
            Device.create({"user_id": self.owner.id, "extension_origin": BRAVE})

    def test_une_ligne_ecrite_en_sql_est_revalidee(self):
        self.env.cr.execute("UPDATE bf_email_mobile_device SET extension_origin = %s WHERE id = %s",
                            ["https://evil.example", self.device.id])
        self.env.invalidate_all()
        self.assertEqual(self.env["bf.email.mobile.device"]._navigateur_origines_cadre(), [])

    # ── Qui garde son cadre ──────────────────────────────────────────────────
    def test_un_appareil_revoque_ferme_le_cadre(self):
        self._arrivees(BRAVE)
        self.device.sudo().write({"active": False})
        self.assertEqual(self._politique("/web/login")[0], "frame-ancestors 'self'")

    def test_une_origine_partagee_reste_tant_qu_un_appareil_la_declare(self):
        # L'identifiant Chromium est le même pour toutes les installations.
        self._arrivees(BRAVE)
        self._arrivees(BRAVE, jeton=self.jeton_collegue)
        self.device.sudo().write({"active": False})
        self.assertEqual(self._politique("/web/login")[0], f"frame-ancestors 'self' {BRAVE}")
        Device = self.env["bf.email.mobile.device"]
        self.assertEqual(Device._navigateur_origines_cadre(self.owner.id), [])
        self.assertEqual(Device._navigateur_origines_cadre(self.collegue.id), [BRAVE])

    def test_un_appareil_inactif_trop_longtemps_ferme_le_cadre(self):
        self._arrivees(BRAVE)
        self.env.cr.execute(
            "UPDATE bf_email_mobile_device SET last_seen = %s WHERE id = %s",
            [fields.Datetime.now() - timedelta(days=TOKEN_IDLE_DAYS, hours=1), self.device.id])
        self.env.invalidate_all()
        self.assertEqual(self.env["bf.email.mobile.device"]._navigateur_origines_cadre(), [])

    def test_un_usager_archive_ferme_le_cadre(self):
        self._arrivees(BRAVE)
        self.owner.sudo().write({"active": False})
        self.assertEqual(self.env["bf.email.mobile.device"]._navigateur_origines_cadre(), [])

    def test_l_interrupteur_coupe_tout(self):
        self._arrivees(BRAVE)
        self.env["ir.config_parameter"].sudo().set_param(cadre.PARAM_INTERRUPTEUR, "0")
        self.assertIs(self._arrivees(BRAVE)["frame"], False)
        self.assertEqual(self._politique("/web/login")[0], "frame-ancestors 'self'")

    def test_au_plus_vingt_origines_et_frame_dit_vrai(self):
        self.assertEqual(cadre.ORIGINES_MAX, 20)
        Device = self.env["bf.email.mobile.device"].sudo()
        anciens = fields.Datetime.now() - timedelta(days=1)
        for i in range(cadre.ORIGINES_MAX + 5):
            d = Device._issue(self.owner.id, name=f"P{i}", platform="navigateur")
            d.write({"extension_origin": f"moz-extension://{i:08x}-0000-4000-8000-000000000000",
                     "last_seen": anciens})
        self.assertEqual(len(Device._navigateur_origines_cadre()), cadre.ORIGINES_MAX)
        csp, _ = self._politique("/web/login")
        self.assertLess(len(csp), 1500, "l'en-tête reste loin des 4 Ko de tampon d'un mandataire inverse")
        # La plus récente entre ; écartée de la liste, `frame` le dirait.
        self.assertIs(self._arrivees(BRAVE)["frame"], True)
        self.env.cr.execute("UPDATE bf_email_mobile_device SET last_seen = %s WHERE id = %s",
                            [anciens - timedelta(days=1), self.device.id])
        self.env.cr.execute(
            "UPDATE bf_email_mobile_device SET last_seen = %s WHERE id != %s AND extension_origin IS NOT NULL",
            [fields.Datetime.now(), self.device.id])
        self.env.invalidate_all()
        self.assertIs(self.device._navigateur_declarer_origine(BRAVE), False,
                      "hors des vingt : le cadre ne lui est pas permis, et la réponse le dit")

    # ── Où ───────────────────────────────────────────────────────────────────
    def test_seules_les_pages_du_client_sont_elargies(self):
        self._arrivees(BRAVE)
        for chemin in ("/web/signup", "/web/reset_password", "/my", "/odoox", "/weblogin",
                       "/web/login_successful"):
            csp, _ = self._politique(chemin)
            self.assertNotIn(BRAVE, csp or "", chemin)
        for chemin in ("/web/login", "/fr/web/login", "/fr_CA/web/login", "/en/web/login",
                       "/odoo", "/odoo/", "/web"):
            self.assertTrue(cadre.chemin_du_client(chemin), chemin)
        for chemin in ("/odoox", "/web/loginx", "/web/login/totp", "/my", "/web/content/1",
                       "/evil/x/web/login", "/fr/web/login/x", "/web/login\n"):
            self.assertFalse(cadre.chemin_du_client(chemin), repr(chemin))

    def test_session_ouverte_hors_du_client_et_sans_declaration(self):
        self.authenticate("cadre.owner@test.invalid", "cadre.owner@test.invalid")
        # Rien de déclaré : le client web garde exactement ses en-têtes.
        r = self.url_open("/odoo", allow_redirects=False, timeout=60, headers=CADRE)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.headers.get("Content-Security-Policy"))
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        # Déclaré : une page hors du client, même session ouverte, n'est pas élargie.
        self._arrivees(BRAVE)
        r = self.url_open("/web/manifest.webmanifest", allow_redirects=False, timeout=60, headers=CADRE)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(BRAVE, r.headers.get("Content-Security-Policy") or "")

    def test_une_politique_plus_riche_n_est_jamais_reecrite(self):
        self._arrivees(BRAVE)
        riche = "frame-ancestors 'none'; default-src 'none'"
        r = Response("x", headers={"Content-Security-Policy": riche})
        env = self.env

        class Requete:
            class httprequest:
                path = "/web/login"
                headers = CADRE

            class session:
                uid = None  # la connexion : personne encore

        Requete.env = env
        ancien = cadre.request
        try:
            cadre.request = Requete
            self.env["ir.http"]._navigateur_ouvrir_cadre(r)
            self.assertEqual(r.headers["Content-Security-Policy"], riche)
            # Témoin : la même requête sur la politique d'Odoo, elle, est élargie.
            r2 = Response("x", headers={"Content-Security-Policy": cadre.POLITIQUE_ODOO})
            self.env["ir.http"]._navigateur_ouvrir_cadre(r2)
            self.assertEqual(r2.headers["Content-Security-Policy"], f"frame-ancestors 'self' {BRAVE}")
        finally:
            cadre.request = ancien
