"""Les routes elles-mêmes : authentification, codes de retour, redirections.

Les autres fichiers éprouvent la couche modèle. Ici on passe par HTTP, parce
que c'est là que vivent le décorateur d'authentification, la traduction des
erreurs en codes, et la garde anti-redirection ouverte — dont aucune n'est
visible depuis l'ORM.
"""
import base64
import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

from psycopg2 import errors as pg_errors

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import build_rfc822

BASE = "/bf_email_management/mobile/v1"


class ConflitSimule(pg_errors.SerializationFailure):
    """Ce que PostgreSQL lève sous REPEATABLE READ quand deux transactions
    écrivent la même ligne. Le code SQLSTATE est en lecture seule sur
    l'exception réelle ; la sous-classe le porte pour que
    ``service.model.retrying`` le reconnaisse."""
    pgcode = "40001"

# Un défi PKCE valide : celui du vérificateur ci-dessous. La route ne vérifie
# que sa présence et sa méthode ; c'est le modèle qui le confronte à l'échange.
VERIFICATEUR = "verificateur-de-banc-assez-long-pour-passer"
DEFI = base64.urlsafe_b64encode(
    hashlib.sha256(VERIFICATEUR.encode("utf-8")).digest()).decode().rstrip("=")


@tagged("post_install", "-at_install")
class TestMobileHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Porteur HTTP",
            "login": "mobile.http@test.invalid",
            "email": "http@test.invalid",
            "tz": "America/Montreal",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].create({
            "name": "Boîte HTTP", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "http@test.invalid", "password": "x", "state": "connected",
        })
        cls.email = cls.env["bf.email"].with_user(cls.owner).create({
            "subject": "Sujet HTTP", "email_from": "tiers@test.invalid",
            "email_to": "http@test.invalid", "direction": "in", "status": "new",
            "source": "imap", "account_id": cls.account.id,
            "user_id": cls.owner.id, "imap_in_inbox": True,
            "message_id_header": "<http-1@test.invalid>",
            "date": "2026-08-14 12:00:00",
            "raw_rfc822": build_rfc822("Sujet HTTP", "tiers@test.invalid",
                                       "http@test.invalid", "Corps."),
        })
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Appareil HTTP")
        cls.env.cr.flush()

    def _auth(self):
        return {"Authorization": "Bearer %s" % self.device.device_token}

    def _get(self, path, headers=None):
        return self.url_open(BASE + path, headers=headers or {}, timeout=30)

    def _post(self, path, payload, headers=None):
        merged = {"Content-Type": "application/json", **(headers or {})}
        return self.url_open(BASE + path, data=json.dumps(payload).encode(),
                             headers=merged, timeout=30)

    # ------------------------------------------------------------ découverte

    def test_le_telephone_recoit_les_textes_dans_la_langue_de_l_usager(self):
        """La route est `auth="public"` et l'app n'envoie pas de langue : sans la
        langue de l'usager posée sur l'env, tout `_()` renvoyé au téléphone
        sortait dans la source anglaise pour un francophone."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.owner.lang = "fr_CA"
        self.env.cr.flush()
        res = self._get("/config", headers=self._auth())
        self.assertEqual(res.status_code, 200)
        libelles = [p["label"] for p in res.json()["snooze_presets"]]
        self.assertIn("Ce soir (18 h)", libelles, libelles)
    def test_ping_is_public_and_names_the_module(self):
        response = self._get("/ping")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["module"], "bf_email_management")

    # --------------------------------------------------- authentification
    def test_every_data_route_refuses_an_anonymous_caller(self):
        for path in ("/config", "/threads?filter=inbox",
                     "/conversation?thread_key=id:1", "/message?id=1",
                     "/attachment?email_id=1&idx=0", "/records?model=res.partner&q=ab",
                     "/drafts", "/draft?id=1"):
            with self.subTest(path=path):
                self.assertEqual(self._get(path).status_code, 401)
        for path in ("/mark_read", "/handle", "/snooze", "/reply", "/compose",
                     "/route", "/spawn", "/register_push", "/attachment/upload",
                     "/draft/save", "/draft/send", "/draft/delete"):
            with self.subTest(path=path):
                self.assertEqual(self._post(path, {}).status_code, 401)

    def test_a_bogus_token_is_refused(self):
        response = self._get("/config", {"Authorization": "Bearer pas-un-jeton"})
        self.assertEqual(response.status_code, 401)

    def test_a_malformed_authorization_header_is_refused(self):
        for header in ("", "Basic abc", "Bearer", "bearer x", "Token abc"):
            with self.subTest(header=header):
                self.assertEqual(
                    self._get("/config", {"Authorization": header}).status_code, 401)

    def test_an_authenticated_call_serves_that_users_mailbox(self):
        response = self._get("/config", self._auth())
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["user_name"], "Porteur HTTP")
        self.assertTrue(body["accounts"])

    def test_config_carries_the_organisation_time_zone(self):
        """L'horloge de l'organisation dans Symbifox Mobile."""
        param = self.env["ir.config_parameter"].sudo()
        param.set_param("bf_timezone.default_tz", "Pacific/Auckland")
        self.assertEqual(self._get("/config", self._auth()).json()["org_tz"], "Pacific/Auckland")
        # Sans paramètre, la fiche de la société prend le relais.
        param.set_param("bf_timezone.default_tz", False)
        self.env.company.partner_id.tz = "Europe/Paris"
        self.assertEqual(self._get("/config", self._auth()).json()["org_tz"], "Europe/Paris")
        # Un nom illisible rend "" : l'app n'affiche rien plutôt qu'une heure fausse.
        param.set_param("bf_timezone.default_tz", "Mars/Olympus")
        self.assertEqual(self._get("/config", self._auth()).json()["org_tz"], "")

    # ------------------------------------------------------------- erreurs
    def test_a_bad_parameter_is_a_400_not_a_500(self):
        """Un 500 dirait à l'app de réessayer indéfiniment une requête fautive."""
        self.assertEqual(
            self._get("/threads?filter=inexistant", self._auth()).status_code, 400)
        self.assertEqual(
            self._post("/mark_read", {"email_ids": "abc"}, self._auth()).status_code,
            400)
        self.assertEqual(
            self._post("/reply", {}, self._auth()).status_code, 400)

    def test_a_missing_record_is_a_404(self):
        self.assertEqual(
            self._post("/reply", {"email_id": 99999999, "mode": "reply",
                                  "body": "x"}, self._auth()).status_code, 404)

    def test_form_encoded_body_still_understood(self):
        """L'app envoie du JSON ; un mauvais Content-Type ne doit pas devenir
        un silence trompeur ("aucun courriel visé") mais fonctionner."""
        response = self.url_open(
            BASE + "/mark_read",
            data={"email_ids": str(self.email.id)},
            headers=self._auth(), timeout=30,
        )
        self.assertEqual(response.status_code, 200)

    # ------------------------------------------- garde anti-redirection ouverte
    def test_auth_start_refuses_a_foreign_redirect(self):
        """Sans cette garde, la route remet un code d'échange vivant à l'URL
        de son choix."""
        self.authenticate("mobile.http@test.invalid", "mobile.http@test.invalid")
        response = self.url_open(
            BASE + "/auth/start?redirect=https://malveillant.test/vol&state=x",
            timeout=30, allow_redirects=False)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("code=", response.text)

    def test_auth_start_with_an_allowed_scheme_shows_consent(self):
        """⚠️ Since S-M1 (audit 2026-09-08) the GET no longer bounces with a
        code: it renders the consent page, and only « Allow » issues one. See
        ``test_mobile_consent``."""
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email_management.mobile_redirect_schemes", "odooinbox://")
        self.authenticate("mobile.http@test.invalid", "mobile.http@test.invalid")
        response = self.url_open(
            BASE + "/auth/start?redirect=odooinbox://auth&state=abc"
                   "&code_challenge=" + DEFI + "&code_challenge_method=S256",
            timeout=30, allow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.headers.get("Location"))
        self.assertNotIn("code=", response.text)

    # ------------------------------------------------------------- PKCE
    def test_auth_start_refuses_a_pairing_without_a_challenge(self):
        """Le refus revient par le lien profond, pas par une page.

        L'application enchaîne les deux modules dans une seule session de
        navigateur : une page d'erreur sans issue sur la première étape
        arrêterait toute la connexion au lieu de désactiver un onglet.
        """
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email_management.mobile_redirect_schemes", "odooinbox://")
        self.authenticate("mobile.http@test.invalid", "mobile.http@test.invalid")
        response = self.url_open(
            BASE + "/auth/start?redirect=odooinbox://auth&state=abc",
            timeout=30, allow_redirects=False)
        self.assertEqual(response.status_code, 302)
        location = response.headers.get("Location", "")
        self.assertIn("error=pkce_required", location)
        self.assertNotIn("code=", location)

    def test_auth_start_refuses_the_plain_method(self):
        """« plain » laisserait passer un défi égal à son vérificateur."""
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email_management.mobile_redirect_schemes", "odooinbox://")
        self.authenticate("mobile.http@test.invalid", "mobile.http@test.invalid")
        response = self.url_open(
            BASE + "/auth/start?redirect=odooinbox://auth&state=abc"
                   "&code_challenge=" + DEFI + "&code_challenge_method=plain",
            timeout=30, allow_redirects=False)
        self.assertIn("error=pkce_required",
                      response.headers.get("Location", ""))

    # -------------------------------------------------------- push endpoint
    def test_private_push_endpoints_are_refused(self):
        """Le serveur POSTe vers cette URL depuis un cron : une adresse interne
        en ferait un relais SSRF aveugle."""
        for endpoint in ("http://127.0.0.1:8080/up",
                         "http://169.254.169.254/latest/meta-data",
                         "http://192.168.1.1/up",
                         "ftp://exemple.test/up",
                         "pas-une-url"):
            with self.subTest(endpoint=endpoint):
                response = self._post("/register_push", {"endpoint": endpoint},
                                      self._auth())
                self.assertEqual(response.status_code, 400)

    # ------------------------------------------------------------- upload
    def test_upload_requires_a_file(self):
        self.assertEqual(
            self._post("/attachment/upload", {}, self._auth()).status_code, 400)

    # ------------------------------------------ conflits d'écriture
    def test_a_write_conflict_is_replayed_not_reported(self):
        """Un conflit d'écriture ne sort jamais en 500 : Odoo rejoue.

        C'est le défaut de la tâche BF : deux archivages rapprochés
        depuis le téléphone, le second refusé par PostgreSQL au ``flush``,
        attrapé par le décorateur en « unexpected error », rendu en 500 — et
        l'app remettait le courriel en boîte. L'exception doit remonter à
        ``service.model.retrying``, qui rejoue la requête entière.
        """
        Email = type(self.env["bf.email"])
        original = Email._mobile_counts
        calls = []

        def flaky(model, *args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise ConflitSimule(
                    "could not serialize access due to concurrent update")
            return original(model, *args, **kwargs)

        with patch.object(Email, "_mobile_counts", flaky):
            response = self._get("/counts", headers=self._auth())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(calls), 2, "la requête devait être rejouée une fois")

    def test_an_ordinary_failure_is_still_a_500(self):
        """Le rejeu ne vaut que pour les conflits : une vraie erreur reste un
        500 — sinon l'app réessaierait sans fin un appel qui ne peut réussir."""
        Email = type(self.env["bf.email"])

        def broken(model, *args, **kwargs):
            raise RuntimeError("banc : panne ordinaire")

        with patch.object(Email, "_mobile_counts", broken), \
                self.assertLogs("odoo.addons.bf_email_management.controllers.mobile_api",
                                level="ERROR"):
            response = self._get("/counts", headers=self._auth())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"], "server_error")

    # ---------------------------------------------------- battement
    def test_heartbeat_is_one_write_a_minute(self):
        """« Vu la dernière fois » s'écrit au premier appel, puis au plus une
        fois la minute, hors de la transaction de la requête.

        ⚠️ Éprouvé par HTTP et non depuis un ``TransactionCase`` : le
        battement ouvre son propre curseur, et hors d'une requête de banc ce
        curseur est une vraie connexion, qui ne voit pas la ligne d'appareil
        encore non validée du test. Sous ``HttpCase`` la requête tourne sur
        le curseur de test, et le battement avec elle.
        """
        device = self.device.sudo()
        now = fields.Datetime.now()

        # Jamais vu : le premier appel écrit.
        device.write({"last_seen": False})
        self.env.cr.flush()
        self.assertEqual(self._get("/counts", headers=self._auth()).status_code, 200)
        device.invalidate_recordset(["last_seen"])
        self.assertTrue(device.last_seen)
        self.assertLess(now - device.last_seen, timedelta(seconds=10))

        # Vu il y a trente secondes : rien à réécrire, donc rien qu'un appel
        # simultané pourrait nous disputer.
        recent = now - timedelta(seconds=30)
        device.write({"last_seen": recent})
        self.env.cr.flush()
        self.assertEqual(self._get("/counts", headers=self._auth()).status_code, 200)
        device.invalidate_recordset(["last_seen"])
        self.assertEqual(device.last_seen, recent)

        # Vu il y a cinq minutes : on réécrit.
        device.write({"last_seen": now - timedelta(minutes=5)})
        self.env.cr.flush()
        self.assertEqual(self._get("/counts", headers=self._auth()).status_code, 200)
        device.invalidate_recordset(["last_seen"])
        self.assertLess(fields.Datetime.now() - device.last_seen, timedelta(seconds=10))

    # ------------------------------------- battement après la route
    def test_heartbeat_comes_after_the_route(self):
        """Le battement valide sur son propre curseur : écrit AVANT la route,
        il modifiait la ligne d'appareil sous l'instantané de la requête, et
        la route qui la réécrivait (quota, /logout, /register_push) tombait
        en 40001 — un rejeu complet, mesuré à l'essai sur chaque premier
        envoi après une minute de silence. Il vient donc après."""
        Device = type(self.env["bf.email.mobile.device"])
        Email = type(self.env["bf.email"])
        ordre = []
        vrai_battement = Device._touch_last_seen
        vrais_compteurs = Email._mobile_counts

        def battement(device):
            ordre.append("battement")
            return vrai_battement(device)

        def compteurs(model, *args, **kwargs):
            ordre.append("route")
            return vrais_compteurs(model, *args, **kwargs)

        self.device.sudo().write({"last_seen": fields.Datetime.now() - timedelta(minutes=5)})
        self.env.cr.flush()
        with patch.object(Device, "_touch_last_seen", battement), \
                patch.object(Email, "_mobile_counts", compteurs):
            self.assertEqual(self._get("/counts", headers=self._auth()).status_code, 200)
        self.assertEqual(ordre, ["route", "battement"])

    def test_heartbeat_sees_the_route_writes_flushed(self):
        """Avant le battement, les écritures de la route sont vidées (ici
        celle de /logout sur la ligne d'appareil). C'est ce que l'essai
        mesure, et rien de plus : lu en SQL brut au moment du battement,
        ``cr.execute`` ne vide rien, donc ne voit que ce qui l'a été.

        ⚠️ Sous ``HttpCase`` le battement partage la connexion de la requête :
        il ne bute sur aucun verrou et écrit. Le saut sur une ligne
        verrouillée (SKIP LOCKED) se joue sur une vraie connexion séparée et
        se garde dans ``test_battement_verrou``."""
        Device = type(self.env["bf.email.mobile.device"])
        vrai_battement = Device._touch_last_seen
        vu = []

        def battement(device):
            device.env.cr.execute(
                "SELECT active FROM bf_email_mobile_device WHERE id = %s",
                (device.id,))
            vu.append(device.env.cr.fetchone()[0])
            return vrai_battement(device)

        self.device.sudo().write({"last_seen": fields.Datetime.now() - timedelta(minutes=5)})
        self.env.cr.flush()
        with patch.object(Device, "_touch_last_seen", battement):
            response = self._post("/logout", {}, self._auth())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(vu, [False], "le battement passe avant le vidage de /logout")

    def test_a_failing_heartbeat_keeps_the_route_answer(self):
        """Le battement est fait au mieux, après les effets externes de la
        route : s'il lève (un pool de connexions épuisé, par exemple), la
        route rend quand même sa réponse, et la panne est notée au journal
        sans donnée personnelle."""
        Device = type(self.env["bf.email.mobile.device"])

        def battement(device):
            raise RuntimeError("battement en panne")

        self.device.sudo().write({"last_seen": fields.Datetime.now() - timedelta(minutes=5)})
        self.env.cr.flush()
        with patch.object(Device, "_touch_last_seen", battement), \
                self.assertLogs("odoo.addons.bf_email_management.controllers.mobile_api",
                                level="WARNING") as journal:
            response = self._get("/counts", headers=self._auth())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("RuntimeError", "\n".join(journal.output))
        self.assertNotIn(self.owner.login, "\n".join(journal.output))

    # ------------------------------------------------- brouillons du poste
    # ⚠️ Ce qui ne se voit QUE par HTTP : l'écriture partielle repose sur
    # l'appartenance d'une clé au corps JSON (`"subject" in data`), pas sur sa
    # valeur. Un test de modèle appelle la méthode avec des arguments nommés et
    # ne peut donc pas distinguer « efface l'objet » de « je n'en parle pas ».

    def _brouillon(self, subject="Objet HTTP", body="<p>Texte d'origine.</p>"):
        draft = self.env["mail.scheduled.message"].with_user(self.owner).create({
            "model": "bf.email",
            "res_id": self.email.id,
            "subject": subject,
            "body": body,
            "author_id": self.owner.partner_id.id,
            "scheduled_date": "2031-01-01 12:00:00",
            "bf_is_draft": True,
        })
        self.env.cr.flush()
        return draft

    def test_la_liste_des_brouillons_repond_en_json(self):
        draft = self._brouillon()
        response = self._get("/drafts", self._auth())
        self.assertEqual(response.status_code, 200)
        self.assertIn(draft.id, [d["id"] for d in response.json()["drafts"]])

    def test_une_cle_absente_ne_touche_pas_le_champ(self):
        """Le cœur de l'écriture partielle, et il n'est visible qu'ici."""
        draft = self._brouillon()
        response = self._post("/draft/save",
                              {"id": draft.id, "subject": "Corrigé au téléphone"},
                              self._auth())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        draft.invalidate_recordset()
        self.assertEqual(draft.subject, "Corrigé au téléphone")
        # Le corps n'était pas dans la charge utile : il n'a pas bougé.
        self.assertEqual(draft.body, "<p>Texte d'origine.</p>")

    def test_une_cle_vide_efface_bel_et_bien(self):
        """L'autre moitié du même contrat : envoyer « » veut dire effacer."""
        draft = self._brouillon()
        self._post("/draft/save", {"id": draft.id, "subject": ""}, self._auth())
        draft.invalidate_recordset()
        self.assertEqual(draft.subject, "")

    def test_un_conflit_revient_en_200_avec_la_version_du_serveur(self):
        """200 et non 409 : `ApiClient` ne remonte d'un statut d'erreur que la
        clé `error`, et l'app perdrait la version qu'on prend soin de rendre."""
        draft = self._brouillon()
        response = self._post(
            "/draft/save",
            {"id": draft.id, "version": "2020-01-01 00:00:00",
             "subject": "Écrasement"},
            self._auth())
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["conflict"])
        self.assertEqual(body["draft"]["subject"], "Objet HTTP")
        draft.invalidate_recordset()
        self.assertEqual(draft.subject, "Objet HTTP")

    def test_un_brouillon_inconnu_est_un_400_pas_un_500(self):
        response = self._post("/draft/save", {"id": 999999}, self._auth())
        self.assertEqual(response.status_code, 400)

    def test_jeter_par_http(self):
        draft = self._brouillon()
        response = self._post("/draft/delete", {"id": draft.id}, self._auth())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(draft.exists())
