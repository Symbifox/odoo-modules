"""Poser et retirer l'étoile (\\Flagged) depuis le téléphone.

Le geste passe par `_bf_poser_suivi`, celui du bureau : la recopie au
serveur IMAP et ses règles sont éprouvées là-bas. Ici, ce que la route
ajoute : un seul message visé, le booléen exigé, la ligne d'un autre refusée,
et la route elle-même (authentification, corps JSON ou form-encodé, 400).
"""
import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged

from .common import MobileApiCase
from .test_mobile_compositeur_http import MobileHttpMixin

RACINE = "<racine-1@test.invalid>"


@tagged("post_install", "-at_install")
class TestMobileEtoileGeste(MobileApiCase):

    def test_poser_puis_retirer_sur_le_seul_message_vise(self):
        rendu = self.as_owner().mobile_set_flagged([self.inbound.id], True)
        self.assertEqual(rendu, {str(self.inbound.id): True})
        self.assertTrue(self.inbound.is_flagged)
        self.assertTrue(self.inbound.imap_flag_pending,
                        "l'étoile doit partir vers le serveur IMAP")
        self.assertFalse(self.outbound.is_flagged, "le fil n'est pas visé, seulement ce message")

        rendu = self.as_owner().mobile_set_flagged([self.inbound.id], False)
        self.assertEqual(rendu, {str(self.inbound.id): False})
        self.assertFalse(self.inbound.is_flagged)

    def test_la_liste_montre_l_etoile_posee_au_telephone(self):
        self.as_owner().mobile_set_flagged([self.inbound.id], True)
        result = self.as_owner().get_mobile_threads(filter_name="all", limit=50)
        fil = next(t for t in result["threads"] if t["thread_key"] == RACINE)
        self.assertIs(fil["thread_flagged"], True)

    def test_flagged_exige_un_booleen(self):
        # 🔴 Un client qui oublie le paramètre ne doit pas RETIRER l'étoile.
        self.inbound.is_flagged = True
        for valeur in (None, "false", 0, 1, "oui"):
            with self.subTest(valeur=valeur):
                with self.assertRaises(UserError):
                    self.as_owner().mobile_set_flagged([self.inbound.id], valeur)
                self.assertTrue(self.inbound.is_flagged)

    def test_la_ligne_d_un_autre_est_refusee_meme_a_l_administrateur(self):
        # L'administrateur des courriels VOIT les lignes des autres : c'est
        # `_mobile_browse` qui refuse, pas la règle de lecture.
        self.owner.groups_id = [(4, self.env.ref("bf_email_management.group_email_admin").id)]
        with self.assertRaises(AccessError):
            self.as_owner().mobile_set_flagged([self.foreign.id], True)
        self.assertFalse(self.foreign.sudo().is_flagged)

    def test_une_ligne_confiee_garde_son_etoile_dans_odoo(self):
        # Le compte de la ligne est la boîte d'un autre.
        # L'étoile se pose dans Odoo, rien ne part vers cette boîte-là.
        compte_autre = self.env["bf.email.account"].sudo().create({
            "name": "Boîte de l'autre", "user_id": self.stranger.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "stranger@test.invalid", "password": "x",
            "state": "connected",
        })
        confiee = self.env["bf.email"].sudo().create(self._vals(
            subject="Confiée", sender="client@acme.test", direction="in",
            status="new", root=False, body="Pour toi.", uid="109"))
        confiee.write({"account_id": compte_autre.id})
        self.as_owner().mobile_set_flagged([confiee.id], True)
        self.assertTrue(confiee.is_flagged)
        self.assertFalse(confiee.imap_flag_pending,
                         "rien ne doit partir vers la boîte d'un autre")

    def test_la_configuration_annonce_le_geste(self):
        self.assertEqual(self.as_owner().get_mobile_config()["flag_api"], 1)


@tagged("post_install", "-at_install")
class TestMobileEtoileGesteHttp(MobileHttpMixin, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Porteur Étoile essai",
            "login": "mobile.etoile-essai@test.invalid",
            "email": "etoile-essai@test.invalid",
            "tz": "America/Montreal",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].create({
            "name": "Boîte étoile essai", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "etoile-essai@test.invalid", "password": "x",
            "state": "connected",
        })
        cls.email = cls.env["bf.email"].with_user(cls.owner).create({
            "subject": "Sujet étoile", "email_from": "Tiers <tiers@test.invalid>",
            "email_to": "etoile-essai@test.invalid",
            "direction": "in", "status": "new",
            "source": "imap", "account_id": cls.account.id,
            "user_id": cls.owner.id, "imap_in_inbox": True,
            "imap_folder": "INBOX", "imap_uid": "7",
            "message_id_header": "<etoile-essai-1@test.invalid>",
            "date": "2026-12-29 12:00:00",
        })
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Appareil étoile essai")
        cls.env.cr.flush()

    def _etoile(self):
        self.email.invalidate_recordset(["is_flagged"])
        return self.email.is_flagged

    def test_poser_en_json(self):
        r = self._post("/flag", {"email_ids": [self.email.id], "flagged": True},
                       headers=self._auth())
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(r.json(), {"ok": True, "flagged": {str(self.email.id): True}})
        self.assertTrue(self._etoile())

    def test_retirer_en_form_encode(self):
        # 🔴 `bool("false")` vaut True : form-encodé, retirer reposerait l'étoile.
        self.email.sudo().is_flagged = True
        r = self.url_open("/bf_email_management/mobile/v1/flag",
                          data={"email_ids": str(self.email.id), "flagged": "false"},
                          headers=self._auth(), timeout=30)
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertFalse(self._etoile())

    def test_sans_flagged_400_et_rien_ne_bouge(self):
        self.email.sudo().is_flagged = True
        for corps in ({"email_ids": [self.email.id]},
                      {"email_ids": [self.email.id], "flagged": None}):
            with self.subTest(corps=json.dumps(corps)):
                r = self._post("/flag", corps, headers=self._auth())
                self.assertEqual(r.status_code, 400, r.text[:300])
                self.assertTrue(self._etoile())

    def test_anonyme_401(self):
        r = self._post("/flag", {"email_ids": [self.email.id], "flagged": True})
        self.assertEqual(r.status_code, 401)
        self.assertFalse(self._etoile())
