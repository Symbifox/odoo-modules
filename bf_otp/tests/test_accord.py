"""La page d'accord à l'appariement du coffre de tokens.

Ce qui se joue : jusqu'à la 18.0.12.3.2, `/auth/start` émettait le code d'appariement
sur un simple GET authentifié et repartait aussitôt vers le schéma de l'application.
Une application tierce du téléphone qui déclare ce schéma ouvrait l'URL dans le
navigateur où la personne est connectée, avec SON défi PKCE, et obtenait un jeton
porteur sur le coffre sans que personne ne voie rien. PKCE ne protège pas contre
l'initiateur. Patron repris de `bf_sms_archive` (test_mobile_consent.py).

Chaque essai porte la valeur qui ferait passer l'ancienne route : un GET qui rend un
code, un POST sans jeton CSRF, un refus qui émettrait quand même, des champs cachés
qu'on ne revérifierait pas.
"""
import base64
import hashlib
import json
import re
import secrets

from odoo.tests import HttpCase, new_test_user, tagged

from ._accord import CONSENT, champs_de_la_page

BASE = "/bf_otp/mobile/v1"
SCHEMA = "com.bluefoxconsultant.otp://auth"


def _pkce():
    verificateur = secrets.token_urlsafe(32)
    defi = base64.urlsafe_b64encode(
        hashlib.sha256(verificateur.encode("utf-8")).digest()).decode().rstrip("=")
    return verificateur, defi


@tagged("post_install", "-at_install", "audit_securite")
class TestAccord(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("en_US", "fr_CA"):
            cls.env["res.lang"]._activate_lang(code)
        g = "base.group_user,bf_otp.group_otp_user"
        cls.user = new_test_user(cls.env, login="otp_accord_user",
                                 name="Usagère Accord", lang="en_US", groups=g)
        cls.francophone = new_test_user(cls.env, login="otp_accord_fr",
                                        name="Usager Francophone", lang="fr_CA", groups=g)
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_otp.mobile_redirect_schemes", "com.bluefoxconsultant.otp://")
        cls.Device = cls.env["bf.otp.device"]

    def _en_attente(self):
        return self.Device.sudo().search_count([("pending_code", "!=", False)])

    def _ouvrir(self, defi, login="otp_accord_user", **extra):
        self.authenticate(login, login)
        params = {"redirect": SCHEMA, "state": "etat-42", "code_challenge": defi,
                  "code_challenge_method": "S256", **extra}
        query = "&".join("%s=%s" % (k, v) for k, v in params.items())
        return self.url_open(BASE + "/auth/start?" + query, timeout=30,
                             allow_redirects=False)

    def _repondre(self, champs, decision):
        return self.url_open(CONSENT, data=dict(champs, decision=decision),
                             timeout=30, allow_redirects=False)

    # ── GET ──────────────────────────────────────────────────────────────────
    def test_le_get_rend_la_page_et_aucun_code(self):
        _v, defi = _pkce()
        avant = self._en_attente()
        reponse = self._ouvrir(defi, device_name="Pixel%207")
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(reponse.headers.get("Location"), "Le GET redirige encore.")
        self.assertEqual(self._en_attente(), avant,
                         "Un code d'appariement a été émis sans accord.")
        page = reponse.text
        self.assertNotIn("code=", page)
        self.assertIn("Usagère Accord", page)
        self.assertIn("otp_accord_user", page)
        self.assertIn("Pixel 7", page)
        champs = champs_de_la_page(page)
        self.assertTrue(champs.get("csrf_token"))
        self.assertEqual(champs["state"], "etat-42")
        self.assertIn('action="%s/auth/consent"' % BASE, page)

    def test_la_page_ne_s_encadre_pas_et_ne_se_garde_pas(self):
        _v, defi = _pkce()
        reponse = self._ouvrir(defi)
        self.assertEqual(reponse.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'",
                      reponse.headers.get("Content-Security-Policy", ""))
        self.assertIn("no-store", reponse.headers.get("Cache-Control", ""))

    def test_le_nom_d_appareil_est_echappe(self):
        _v, defi = _pkce()
        reponse = self._ouvrir(defi, device_name="%3Cscript%3Ealert(1)%3C/script%3E%22%3E")
        self.assertNotIn("<script>", reponse.text)
        self.assertIn("&lt;script&gt;", reponse.text)

    def test_la_page_parle_la_langue_de_l_usager(self):
        _v, defi = _pkce()
        anglais = self._ouvrir(defi).text
        self.assertIn(">Allow<", anglais)
        self.assertIn(">Deny<", anglais)
        francais = self._ouvrir(defi, login="otp_accord_fr", device_name="Pixel").text
        self.assertIn(">Compte<", francais)
        self.assertIn(">Appareil<", francais)
        self.assertIn(">Autoriser<", francais)
        self.assertIn(">Refuser<", francais)
        self.assertIn("coffre de tokens", francais)

    def test_les_erreurs_de_validation_reviennent_par_le_lien_profond(self):
        reponse = self._ouvrir("")
        self.assertEqual(reponse.status_code, 302)
        self.assertIn("error=pkce_required", reponse.headers["Location"])

    def test_sans_le_groupe_le_get_rebondit_no_access(self):
        new_test_user(self.env, login="otp_accord_sans_groupe", groups="base.group_user")
        _v, defi = _pkce()
        reponse = self._ouvrir(defi, login="otp_accord_sans_groupe")
        self.assertEqual(reponse.status_code, 302)
        self.assertIn("error=no_access", reponse.headers["Location"])

    # ── POST ─────────────────────────────────────────────────────────────────
    def test_un_post_sans_jeton_csrf_est_refuse(self):
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        champs.pop("csrf_token")
        avant = self._en_attente()
        reponse = self._repondre(champs, "allow")
        self.assertEqual(reponse.status_code, 400)
        self.assertNotIn("code=", reponse.headers.get("Location", ""))
        self.assertEqual(self._en_attente(), avant)

    def test_refuser_rend_access_denied_par_le_lien_profond(self):
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        avant = self._en_attente()
        reponse = self._repondre(champs, "deny")
        self.assertEqual(reponse.status_code, 303)
        emplacement = reponse.headers["Location"]
        self.assertTrue(emplacement.startswith(SCHEMA))
        self.assertIn("error=access_denied", emplacement)
        self.assertIn("state=etat-42", emplacement)
        self.assertNotIn("code=", emplacement)
        self.assertEqual(self._en_attente(), avant)

    def test_une_decision_inconnue_vaut_un_refus(self):
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        self.assertIn("error=access_denied",
                      self._repondre(champs, "peut-etre").headers["Location"])

    def test_autoriser_rend_un_code_qui_s_echange_avec_le_verificateur(self):
        verificateur, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi, device_name="Pixel").text)
        reponse = self._repondre(champs, "allow")
        self.assertEqual(reponse.status_code, 303)
        emplacement = reponse.headers["Location"]
        self.assertTrue(emplacement.startswith(SCHEMA))
        self.assertIn("state=etat-42", emplacement)
        code = re.search(r"[?&]code=([^&]+)", emplacement).group(1)
        echange = self.url_open(
            BASE + "/auth/exchange",
            data=json.dumps({"code": code, "code_verifier": verificateur}).encode(),
            headers={"Content-Type": "application/json"}, timeout=30)
        self.assertEqual(echange.status_code, 200, echange.text)
        corps = echange.json()
        self.assertEqual(corps["user_id"], self.user.id)
        self.assertEqual(self.Device._resolve(corps["token"]).name, "Pixel")

    def test_le_post_revalide_la_redirection(self):
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        champs["redirect"] = "https://malveillant.test/vol"
        avant = self._en_attente()
        reponse = self._repondre(champs, "allow")
        self.assertEqual(reponse.status_code, 400)
        self.assertNotIn("code=", reponse.headers.get("Location", ""))
        self.assertEqual(self._en_attente(), avant)

    def test_le_post_revalide_pkce(self):
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        champs["code_challenge_method"] = "plain"
        avant = self._en_attente()
        self.assertIn("error=pkce_required",
                      self._repondre(champs, "allow").headers["Location"])
        self.assertEqual(self._en_attente(), avant)

    def test_le_post_revalide_le_groupe(self):
        """L'usager vient de la session : un compte sans le groupe qui rejoue le
        formulaire d'un autre n'obtient rien."""
        _v, defi = _pkce()
        champs = champs_de_la_page(self._ouvrir(defi).text)
        new_test_user(self.env, login="otp_accord_rejoue", groups="base.group_user")
        self.authenticate("otp_accord_rejoue", "otp_accord_rejoue")
        page = self.url_open("/web", timeout=30)
        jeton = re.search(r'csrf_token: "([^"]+)"', page.text)
        self.assertTrue(jeton, "L'essai n'a pas trouvé le jeton CSRF de /web.")
        champs["csrf_token"] = jeton.group(1)
        avant = self._en_attente()
        reponse = self._repondre(champs, "allow")
        self.assertIn("error=no_access", reponse.headers.get("Location", ""))
        self.assertNotIn("code=", reponse.headers.get("Location", ""))
        self.assertEqual(self._en_attente(), avant)
