"""Le lien complet ne sort pas par RPC.

``action_finalize`` et ``confirm_sender_otp`` rendent le lien d'un transfert
actif (charge utile de l'API publique). Les usagers internes lisent tous les
transferts : appelées par RPC, elles donnaient le lien à n'importe lequel, sans
trace au journal. Elles sont privées (``@api.private``) : la voie RPC réelle
(``/web/dataset/call_kw``, ``/web/dataset/call_button``, ``execute_kw`` en
XML-RPC) les refuse, pour un usager qui n'a rien à voir avec le transfert comme
pour celui qui l'a préparé. Les appels Python côté serveur passent toujours :
l'essai active son transfert par ``action_finalize``.

S3 est simulé ; rien ne sort.
"""
import xmlrpc.client
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import BaseNeuve

S3_MOD = "odoo.addons.bf_securetransfer.models.s3"
METHODES = (("action_finalize", []), ("confirm_sender_otp", ["000000"]))


@tagged("post_install", "-at_install")
class TestRpcPrive(BaseNeuve, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_bytes_per_ip_mb", "1000000")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        icp.set_param("bf_securetransfer.require_sender_otp", "0")
        groupes = [cls.env.ref("base.group_user").id,
                   cls.env.ref("bf_securetransfer.group_securetransfer_user").id]
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.lecteur = Users.create({
            "name": "Lecteur RPC", "login": "st-rpc-lecteur",
            "password": "st-rpc-lecteur", "email": "lecteur-rpc@example.com",
            "groups_id": [(6, 0, groupes)]})
        cls.expediteur = Users.create({
            "name": "Expéditeur RPC", "login": "st-rpc-expediteur",
            "password": "st-rpc-expediteur", "email": "expediteur-rpc@example.com",
            "groups_id": [(6, 0, groupes)]})

    def _actif(self):
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Expéditeur RPC",
                         "sender_email": self.expediteur.email,
                         "recipient_emails": "dest-rpc@example.com",
                         "message": "Bonjour", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        t.sudo().operator_id = self.expediteur
        t._register_file("doc.pdf", 4096)
        tailles = {f.s3_key: int(f.size) for f in t.file_ids}

        def _head(env, key):
            if key in tailles:
                return {"size": tailles[key], "etag": "etag-" + key[-8:]}
            return None
        # L'appel Python côté serveur passe toujours.
        with patch(S3_MOD + ".head_object", side_effect=_head):
            charge = t.action_finalize()
        self.assertEqual(t.state, "active")
        self.assertIn(t.sudo().token, charge["share_url"])
        return t

    def _refus_json(self, route, t, methode, args):
        reponse = self.opener.post(self.base_url() + route, json={
            "jsonrpc": "2.0", "method": "call", "id": 1,
            "params": {"model": "secure.transfer", "method": methode,
                       "args": [[t.id], *args], "kwargs": {}}}, timeout=30)
        self.assertEqual(reponse.status_code, 200)
        self.assertNotIn(t.sudo().token, reponse.text,
                         "%s par %s : le lien est sorti" % (methode, route))
        erreur = reponse.json().get("error")
        self.assertTrue(erreur, "%s par %s : appel accepté" % (methode, route))
        self.assertEqual(erreur["data"]["name"], "odoo.exceptions.AccessError")
        self.assertIn("Private methods", erreur["data"]["message"])

    @mute_logger("odoo.http")
    def test_call_kw_et_call_button_refusent_pour_tout_usager_interne(self):
        t = self._actif()
        journal = len(t.access_log_ids)
        for usager in (self.lecteur, self.expediteur):
            self.authenticate(usager.login, usager.login)
            for methode, args in METHODES:
                for route in ("/web/dataset/call_kw", "/web/dataset/call_button"):
                    with self.subTest(usager=usager.login, methode=methode,
                                      route=route):
                        self._refus_json(route, t, methode, args)
        t.invalidate_recordset()
        self.assertEqual(t.state, "active")
        self.assertEqual(len(t.access_log_ids), journal)

    @mute_logger("odoo.http")
    def test_execute_kw_refuse_pour_tout_usager_interne(self):
        t = self._actif()
        for usager in (self.lecteur, self.expediteur):
            for methode, args in METHODES:
                with self.subTest(usager=usager.login, methode=methode):
                    with self.assertRaises(xmlrpc.client.Fault) as refus:
                        self.xmlrpc_object.execute_kw(
                            self.env.cr.dbname, usager.id, usager.login,
                            "secure.transfer", methode, [[t.id], *args])
                    self.assertIn("Private methods", refus.exception.faultString)
                    self.assertNotIn(t.sudo().token, refus.exception.faultString)
