"""Le verrou de Gen sur la carte d'urgence, déclaré par ce module lui-même : la carte, l'assistant du lien et le
lien portent la portée santé sans dépendre de Healthy Fox ni du pont Healthy
Fox. Les essais par l'API ne jouent que si Gen (``bf_claude_chat``) est là.
Données inventées.
"""
import json
import unittest
import xmlrpc.client
from urllib.parse import urlparse

from odoo.tests import HttpCase, new_test_user, tagged

from ..models import emergency
from ..wizards import emergency_link_wizard
from .common import HOUSEHOLD

PHRASES = ("Through the external API, a sensitive journal is read only",
           "Par l'API externe, un journal sensible se lit seulement")


@tagged("post_install", "-at_install", "verrou_gen")
class TestGenLock(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sam = new_test_user(cls.env, login="gl-sam", password="gl-sam-mdp", name="Sam GL",
                                groups=HOUSEHOLD)
        cls.carte = cls.env["bf.household.emergency.card"].with_user(cls.sam).create(
            {"allergies": "ALLERGIEGL", "medications": "MEDGL"})

    def test_declared_by_this_module_without_the_bridges(self):
        """Les classes de CE module portent la portée et le titulaire : la carte
        est fermée même sans le pont Healthy Fox."""
        for classe in (emergency.HouseholdEmergencyCard, emergency.HouseholdEmergencyLink,
                       emergency_link_wizard.HouseholdEmergencyLinkWizard):
            with self.subTest(classe=classe._name):
                self.assertEqual(classe.__dict__.get("_gen_scope"), "bf_health")
                self.assertTrue(classe.__dict__.get("_gen_scope_label"))
        self.assertEqual(emergency.HouseholdEmergencyCard._gen_owner_field,
                         ("holder_user_id", "child_id.primary_parent_id"))
        self.assertEqual(emergency.HouseholdEmergencyLink._gen_owner_field,
                         ("card_id.holder_user_id", "card_id.child_id.primary_parent_id"))

    def test_closed_through_the_api_and_open_on_screen(self):
        if "bf.gen.consent" not in self.env:
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        self.env["ir.config_parameter"].sudo().set_param("bf_claude_chat.sensitive_open_scopes", "")
        cle = self.env["res.users.apikeys"].with_user(self.sam).sudo()._generate(None, "gl-sam", None)

        def rpc(model, method, *args, **kw):
            return self.xmlrpc_object.execute_kw(self.env.cr.dbname, self.sam.id, cle, model, method,
                                                 list(args), kw)
        Card = "bf.household.emergency.card"
        self.assertEqual(rpc(Card, "search_read", [], ["allergies", "medications"]), [])
        with self.assertRaises(xmlrpc.client.Fault):
            rpc(Card, "read", [self.carte.id], ["allergies"])
        for appel in (lambda: rpc(Card, "write", [self.carte.id], {"allergies": "x"}),
                      lambda: rpc("bf.household.emergency.link.wizard", "create",
                                  {"card_id": self.carte.id, "duration": "4"})):
            with self.assertRaises(xmlrpc.client.Fault) as refus:
                appel()
            self.assertTrue(any(p in refus.exception.faultString for p in PHRASES),
                            refus.exception.faultString[-300:])
        # Témoin : à l'écran, la personne lit sa carte et la partage ; la page
        # publique (superutilisateur) la montre à la gardienne.
        self.authenticate("gl-sam", "gl-sam-mdp")

        def web(model, method, args):
            r = self.url_open("/web/dataset/call_kw/%s/%s" % (model, method), data=json.dumps({
                "jsonrpc": "2.0", "method": "call",
                "params": {"model": model, "method": method, "args": args, "kwargs": {}}}),
                headers={"Content-Type": "application/json"}).json()
            self.assertNotIn("error", r, r)
            return r["result"]
        self.assertEqual(web(Card, "read", [[self.carte.id], ["allergies"]])[0]["allergies"], "ALLERGIEGL")
        Wizard = "bf.household.emergency.link.wizard"
        wid = web(Wizard, "create", [{"card_id": self.carte.id, "duration": "4"}])
        web(Wizard, "action_create", [[wid]])
        url = web(Wizard, "read", [[wid], ["url"]])[0]["url"]
        self.opener.cookies.pop("session_id", None)
        page = self.url_open(urlparse(url).path)
        self.assertEqual(page.status_code, 200)
        self.assertIn("ALLERGIEGL", page.text)
        self.assertIn("MEDGL", page.text)
