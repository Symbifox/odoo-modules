"""Le verrou de Gen sur les allergies des employés : vrais appels XML-RPC sous une clé d'API, comme le
MCP de Gen. Ce module ne dépend pas de Gen : sans ``bf_claude_chat``, ces
essais se taisent. Données inventées.
"""
import json
import unittest
import xmlrpc.client

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged

PORTEE = "bf_employee_experience_health"
PARAM = "bf_claude_chat.sensitive_open_scopes"
PHRASES = ("Through the external API, a sensitive journal is read only",
           "Par l'API externe, un journal sensible se lit seulement")


@tagged("post_install", "-at_install", "verrou_gen")
class TestVerrouGen(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "bf.gen.consent" not in cls.env:
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        cls.env["ir.config_parameter"].sudo().set_param(PARAM, "")
        # RH : lit toutes les allergies à l'écran, ce qui rend la borne visible.
        cls.rh = new_test_user(cls.env, login="vg-rh", password="vg-rh-mdp", name="RH VG",
                               groups="base.group_user,hr.group_hr_user")
        cls.bruno = new_test_user(cls.env, login="vg-bruno", name="Bruno VG", groups="base.group_user")
        Emp = cls.env["hr.employee"]
        emp_rh = Emp.create({"name": "RH VG", "user_id": cls.rh.id})
        emp_bruno = Emp.create({"name": "Bruno VG", "user_id": cls.bruno.id})
        peanut = cls.env.ref("bf_employee_experience_health.allergen_peanut")
        latex = cls.env.ref("bf_employee_experience_health.allergen_latex")
        # Saisies par l'administration (auteur : le superutilisateur) : la titulaire
        # est la personne de la fiche d'employé, pas l'auteur.
        Allergy = cls.env["bf.ex.allergy"]
        cls.la_sienne = Allergy.create({"employee_id": emp_rh.id, "allergen_id": peanut.id,
                                        "severity": "anaphylaxis", "note": "NOTE-RH"})
        cls.celle_de_bruno = Allergy.create({"employee_id": emp_bruno.id, "allergen_id": latex.id,
                                             "severity": "severe", "note": "NOTE-BRUNO"})
        cls.cle = cls.env["res.users.apikeys"].with_user(cls.rh).sudo()._generate(None, "vg-rh", None)

    def rpc(self, model, method, *args, **kw):
        return self.xmlrpc_object.execute_kw(self.env.cr.dbname, self.rh.id, self.cle, model, method,
                                             list(args), kw)

    def appel_web(self, model, method, args):
        r = self.url_open("/web/dataset/call_kw/%s/%s" % (model, method), data=json.dumps({
            "jsonrpc": "2.0", "method": "call",
            "params": {"model": model, "method": method, "args": args, "kwargs": {}}}),
            headers={"Content-Type": "application/json"}).json()
        self.assertNotIn("error", r, r)
        return r["result"]

    def assertRefus(self, appel):
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            appel()
        self.assertTrue(any(p in refus.exception.faultString for p in PHRASES),
                        refus.exception.faultString[-300:])

    def jeton(self):
        from odoo.addons.bf_claude_chat.models import gen_sensitive
        self.env["ir.config_parameter"].sudo().set_param(PARAM, PORTEE)
        self.authenticate("vg-rh", "vg-rh-mdp")
        self.appel_web("bf.gen.consent", "create", [{"scope": PORTEE}])
        session = self.env["claude.chat.session"].sudo().create(
            {"user_id": self.rh.id, "name": "x", "origin": "web"})
        pending = self.env["claude.chat.message"].sudo().create({
            "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
            "runner_heartbeat": fields.Datetime.now()})
        charge = {}
        gen_sensitive.preparer_tour(self.env, session, pending, charge)
        self.opener.cookies.pop("session_id", None)
        return charge["gen_grant"]["token"]

    def test_portee_declaree_avec_un_libelle(self):
        from odoo.addons.bf_claude_chat.models import gen_sensitive
        self.assertEqual(gen_sensitive.portees_sensibles(self.env).get("bf.ex.allergy"), PORTEE)
        self.assertEqual(gen_sensitive.libelles_portees(self.env(context=dict(self.env.context, lang="en_US")))[PORTEE],
                         "Employee Experience: allergies")

    def test_fermee_sans_jeton(self):
        self.assertEqual(self.rpc("bf.ex.allergy", "search_read", [], ["note"]), [])
        self.assertRefus(lambda: self.rpc("bf.ex.allergy", "catering_constraints"))
        self.assertRefus(lambda: self.rpc("bf.ex.allergy", "write", [self.la_sienne.id], {"note": "x"}))

    def test_avec_le_jeton_ses_propres_allergies_seulement(self):
        jeton = self.jeton()
        ctx = {"bf_gen_grant": jeton}
        lues = self.rpc("bf.ex.allergy", "search_read", [], ["note"], context=ctx)
        self.assertEqual([a["note"] for a in lues], ["NOTE-RH"], "la sienne, jamais celle de Bruno")
        self.assertRefus(lambda: self.rpc("bf.ex.allergy", "catering_constraints", context=ctx))
        self.assertRefus(lambda: self.rpc("bf.ex.allergy", "write", [self.la_sienne.id], {"note": "x"},
                                          context=ctx))

    def test_l_ecran_de_l_administration_lit_tout(self):
        """Témoin positif : à l'écran, l'administration lit les deux et obtient la
        liste de service."""
        self.authenticate("vg-rh", "vg-rh-mdp")
        notes = {a["note"] for a in self.appel_web("bf.ex.allergy", "search_read", [[], ["note"]])}
        self.assertLessEqual({"NOTE-RH", "NOTE-BRUNO"}, notes)
        self.assertTrue(self.appel_web("bf.ex.allergy", "catering_constraints", []))
