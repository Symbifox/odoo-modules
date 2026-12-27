# -*- coding: utf-8 -*-
"""Le compte ntfy de chaque appareil.

L'intermédiaire est remplacé par un faux en mémoire, posé sur ``_appel``,
seule porte de sortie du module. L'adresse configurée est en ``.invalid`` :
un appel qui échapperait au faux ne trouverait aucun hôte.
"""
from unittest.mock import patch

import requests

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.bf_mobile_ntfy.models import mobile_device as md

BASE = "/bf_sms_archive/mobile/v1"
URL = "http://provisioner.invalid"


class FauxIntermediaire:
    """Ce que fait push-ntfy-provisioner, sans réseau."""

    def __init__(self):
        self.comptes = {}
        self.appels = []
        self.n = 0
        self.panne = None

    def __call__(self, method, url, key, payload=None):
        self.appels.append((method, url, key, payload))
        if self.panne:
            raise self.panne
        assert url.startswith(URL + "/v1/devices"), url
        if method == "POST" and url.endswith("/v1/devices"):
            self.n += 1
            u, t = f"sfx_bf_{self.n:016x}", f"upsfx{self.n:032x}"
            self.comptes[u] = t
            return 201, {"server": "https://ntfy.example", "topic": t, "username": u,
                         "password": f"mdp-{self.n}", "endpoint": f"https://ntfy.example/{t}?up=1"}
        if method == "DELETE":
            self.comptes.pop(url.rsplit("/", 1)[1], None)
            return 200, {"ok": True}
        if url.endswith("/reconcile"):
            partis = [u for u in self.comptes if u not in payload["keep"]]
            for u in partis:
                del self.comptes[u]
            return 200, {"ok": True, "removed": partis, "failed": []}
        return 404, {"error": "not_found"}


class Commun:
    def _configurer(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param(md.URL_PARAM, URL)
        icp.set_param(md.KEY_PARAM, "cle-de-banc-" + "x" * 30)

    def _postcommit(self):
        """Ce que la validation déclencherait."""
        self.env.cr.postcommit.run()


@tagged("bf_mobile_ntfy", "post_install", "-at_install")
class TestModele(Commun, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="ntfy_user_28485",
                                 groups="base.group_user,bf_sms_archive.group_sms_user")
        cls.autre = new_test_user(cls.env, login="ntfy_autre_28485",
                                  groups="base.group_user,bf_sms_archive.group_sms_user")
        cls.manager = new_test_user(cls.env, login="ntfy_mgr_28485",
                                    groups="base.group_user,bf_sms_archive.group_sms_manager")
        cls.Device = cls.env["sms.archive.mobile.device"]

    def setUp(self):
        super().setUp()
        self._configurer()
        self.faux = FauxIntermediaire()
        p = patch.object(md, "_appel", self.faux)
        p.start()
        self.addCleanup(p.stop)
        self.dev = self.Device._issue(self.user.id, name="Banc ntfy")

    def test_sans_configuration_rien_ne_part(self):
        # Un appareil qui PORTE un compte : sans configuration, son retrait
        # n'appelle rien non plus (et pas seulement faute de compte).
        self.dev._bf_ntfy_provision()
        self.assertTrue(self.dev.sudo().ntfy_username)
        self.faux.appels.clear()
        self.env["ir.config_parameter"].sudo().set_param(md.URL_PARAM, False)
        self.assertIsNone(self.dev._bf_ntfy_provision())
        self.dev.write({"active": False})
        self._postcommit()
        self.Device._bf_ntfy_cron_reconcile()
        self.assertEqual(self.faux.appels, [])

    def test_creation_garde_usager_et_sujet_jamais_le_mot_de_passe(self):
        compte = self.dev._bf_ntfy_provision()
        self.assertEqual(compte["password"], "mdp-1")
        self.assertEqual(self.dev.ntfy_username, compte["username"])
        self.assertEqual(self.dev.ntfy_topic, compte["topic"])
        champs = self.dev.sudo().read()[0]
        self.assertNotIn("mdp-1", [v for v in champs.values() if isinstance(v, str)])
        # La clé du locataire part en en-tête, vers l'intermédiaire seulement.
        self.assertEqual(self.faux.appels[0][:2], ("POST", URL + "/v1/devices"))

    def test_redemande_retire_l_ancien_apres_validation(self):
        premier = self.dev._bf_ntfy_provision()["username"]
        second = self.dev._bf_ntfy_provision()["username"]
        self.assertNotEqual(premier, second)
        self.assertIn(premier, self.faux.comptes, "Retiré avant la validation.")
        self._postcommit()
        self.assertNotIn(premier, self.faux.comptes)
        self.assertIn(second, self.faux.comptes)

    def test_deconnexion_retire_le_compte(self):
        u = self.dev._bf_ntfy_provision()["username"]
        self.dev.sudo().write({"active": False, "push_endpoint": False})
        self.assertFalse(self.dev.sudo().ntfy_username)
        self.assertFalse(self.dev.sudo().ntfy_topic)
        self._postcommit()
        self.assertNotIn(u, self.faux.comptes)

    def test_suppression_retire_le_compte(self):
        u = self.dev._bf_ntfy_provision()["username"]
        self.dev.sudo().unlink()
        self._postcommit()
        self.assertNotIn(u, self.faux.comptes)

    def test_desactiver_garde_les_droits_de_qui_le_fait(self):
        """🔴 Un usager SMS ne désactive pas l'appareil d'un autre par ce biais."""
        self.dev._bf_ntfy_provision()
        u = self.dev.sudo().ntfy_username
        with self.assertRaises(AccessError):
            self.dev.with_user(self.autre).write({"active": False})
        self.assertTrue(self.dev.active)
        self.assertEqual(self.dev.sudo().ntfy_username, u)

    def test_personne_ne_pose_un_compte_a_la_main(self):
        for champ in md.NTFY_FIELDS:
            with self.assertRaises(AccessError, msg=champ):
                self.dev.with_user(self.manager).write({champ: False})

    def test_refus_ou_panne_de_l_intermediaire(self):
        self.faux.panne = requests.ConnectionError("hors ligne")
        with self.assertRaises(md.ProvisionerError):
            self.dev._bf_ntfy_provision()
        self.assertFalse(self.dev.sudo().ntfy_username)
        self.faux.panne = None
        with patch.object(md, "_appel", lambda *a, **k: (429, {"error": "rate_limited"})):
            with self.assertRaises(md.ProvisionerError):
                self.dev._bf_ntfy_provision()
        # Seul un 201 crée : un corps complet sous un autre code (un mandataire
        # qui rejoue une réponse, un 409) ne pose rien.
        complet = {"server": "https://n", "topic": "upsfx1", "username": "u",
                   "password": "p", "endpoint": "https://n/upsfx1?up=1"}
        for code in (200, 409):
            with patch.object(md, "_appel", lambda *a, c=code, **k: (c, complet)):
                with self.assertRaises(md.ProvisionerError, msg=str(code)):
                    self.dev._bf_ntfy_provision()
        with patch.object(md, "_appel", lambda *a, **k: (201, {"username": "x"})):
            with self.assertRaises(md.ProvisionerError, msg="réponse incomplète"):
                self.dev._bf_ntfy_provision()
        self.assertFalse(self.dev.sudo().ntfy_username)

    def test_un_retrait_rate_ne_casse_pas_la_validation(self):
        self.dev._bf_ntfy_provision()
        self.faux.panne = requests.Timeout()
        self.dev.sudo().write({"active": False})
        self._postcommit()  # ne lève pas

    def test_reconciliation_garde_les_comptes_portes(self):
        garde = self.dev._bf_ntfy_provision()["username"]
        self.faux.comptes["sfx_bf_orphelin00000000"] = "upsfxorphelin"
        self.Device._bf_ntfy_cron_reconcile()
        envoye = self.faux.appels[-1]
        self.assertEqual(envoye[:2], ("POST", URL + "/v1/devices/reconcile"))
        self.assertIn(garde, envoye[3]["keep"])
        self.assertNotIn("sfx_bf_orphelin00000000", self.faux.comptes)
        self.assertIn(garde, self.faux.comptes)

    def test_usager_archive_perd_son_compte(self):
        u = self.dev._bf_ntfy_provision()["username"]
        self.user.sudo().write({"active": False})
        self.assertTrue(self.dev.active, "L'appareil lui-même ne bouge pas.")
        self.assertFalse(self.dev.sudo().ntfy_username)
        self.assertIn(u, self.faux.comptes, "Retiré avant la validation.")
        self._postcommit()
        self.assertNotIn(u, self.faux.comptes)

    def test_reconciliation_ecarte_l_usager_archive_par_ailleurs(self):
        """Archivé sans passer par write (SQL, import) : la nuit le rattrape."""
        u = self.dev._bf_ntfy_provision()["username"]
        garde = self.Device._issue(self.autre.id, name="Banc autre")._bf_ntfy_provision()["username"]
        self.env.cr.execute("UPDATE res_users SET active = false WHERE id = %s", (self.user.id,))
        self.user.invalidate_recordset(["active"])
        self.Device._bf_ntfy_cron_reconcile()
        keep = self.faux.appels[-1][3]["keep"]
        self.assertNotIn(u, keep)
        self.assertIn(garde, keep)
        self.assertFalse(self.dev.sudo().ntfy_username)
        self.assertNotIn(u, self.faux.comptes)

    def test_reconciliation_sans_compte_n_envoie_rien(self):
        self.Device.sudo().with_context(active_test=False).search(
            [("ntfy_username", "!=", False)]).write({"active": False})
        self._postcommit()
        self.faux.appels.clear()
        self.Device._bf_ntfy_cron_reconcile()
        self.assertEqual(self.faux.appels, [])

    def test_le_cron_existe_et_appelle_la_reconciliation(self):
        cron = self.env.ref("bf_mobile_ntfy.cron_ntfy_reconcile")
        self.assertIn("_bf_ntfy_cron_reconcile", cron.code)


@tagged("bf_mobile_ntfy", "post_install", "-at_install")
class TestRoute(Commun, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        user = new_test_user(cls.env, login="ntfy_route_28485",
                             groups="base.group_user,bf_sms_archive.group_sms_user")
        cls.dev = cls.env["sms.archive.mobile.device"]._issue(user.id, name="Banc route")
        cls.jeton = cls.dev.device_token

    def setUp(self):
        super().setUp()
        self._configurer()
        self.faux = FauxIntermediaire()
        p = patch.object(md, "_appel", self.faux)
        p.start()
        self.addCleanup(p.stop)

    def _post(self, jeton=None):
        return self.url_open(f"{BASE}/ntfy_account", data=b"{}",
                             headers={"Authorization": "Bearer %s" % (jeton or self.jeton),
                                      "Content-Type": "application/json"})

    def test_sans_jeton_refuse(self):
        self.assertEqual(self._post("faux-jeton").status_code, 401)
        self.assertEqual(self.faux.appels, [])

    def test_rend_le_compte_sans_cache(self):
        r = self._post()
        self.assertEqual(r.status_code, 200, r.text)
        corps = r.json()
        self.assertEqual(set(corps), {"server", "topic", "username", "password", "endpoint"})
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual(self.dev.sudo().ntfy_username, corps["username"])

    def test_redemande_trop_tot(self):
        self.assertEqual(self._post().status_code, 200)
        self.assertEqual(self._post().status_code, 429)
        self.assertEqual(len([a for a in self.faux.appels if a[0] == "POST"]), 1)

    def test_non_configure_et_panne(self):
        self.env["ir.config_parameter"].sudo().set_param(md.KEY_PARAM, False)
        r = self._post()
        self.assertEqual((r.status_code, r.json()), (503, {"error": "not_configured"}))
        self._configurer()
        self.faux.panne = requests.ConnectionError()
        r = self._post()
        self.assertEqual((r.status_code, r.json()), (502, {"error": "provisioner_unavailable"}))
