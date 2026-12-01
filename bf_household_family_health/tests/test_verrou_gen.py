"""Le verrou de Gen sur la carte d'urgence, éprouvé par de VRAIS appels XML-RPC et
JSON-RPC sous une clé d'API, comme le MCP de Gen appelle Odoo. Données inventées.

Ce pont ne dépend pas de Gen : sans `bf_claude_chat`, ces essais se taisent.
"""
import importlib.util
import json
import unittest
import xmlrpc.client
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

MEMBRE = "bf_household_base.group_household_user,bf_health.group_health_user"
PARAM = "bf_claude_chat.sensitive_open_scopes"
PHRASES = ("Through the external API, a sensitive journal is read only",
           "Par l'API externe, un journal sensible se lit seulement")


def _sans_gen(env):
    return "bf.gen.consent" not in env


@tagged("post_install", "-at_install", "verrou_gen")
class TestVerrouGenParLApi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _sans_gen(cls.env):
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        cls.env["ir.config_parameter"].sudo().set_param("bf_health.activation_consent_required", "False")
        cls.env["ir.config_parameter"].sudo().set_param(PARAM, "")
        cls.sam = new_test_user(cls.env, login="vg-sam", password="vg-sam-mdp", name="Sam VG",
                                email="s@vg.test", groups=MEMBRE)
        cls.cle = cls.env["res.users.apikeys"].with_user(cls.sam).sudo()._generate(None, "gen-sam", None)
        cls.env["health.medication"].with_user(cls.sam).create(
            {"name": "SECRETMEDHF", "dosage": "5 mg", "state": "active"})
        cls.carte = cls.env["bf.household.emergency.card"].with_user(cls.sam).create(
            {"allergies": "SECRETALLERGIE", "include_health": True})

    # -- Outils ----------------------------------------------------------------
    def rpc(self, model, method, *args, **kw):
        return self.xmlrpc_object.execute_kw(self.env.cr.dbname, self.sam.id, self.cle, model, method,
                                             list(args), kw)

    def jsonrpc(self, model, method, *args, **kw):
        r = self.url_open("/jsonrpc", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {
                "service": "object", "method": "execute_kw",
                "args": [self.env.cr.dbname, self.sam.id, self.cle, model, method, list(args), kw]}}),
            headers={"Content-Type": "application/json"})
        return r.json()

    def appel_web(self, model, method, args, kwargs=None):
        """Comme le client web : /web/dataset/call_kw sous la session (l'écran)."""
        r = self.url_open("/web/dataset/call_kw/%s/%s" % (model, method), data=json.dumps({
            "jsonrpc": "2.0", "method": "call",
            "params": {"model": model, "method": method, "args": args, "kwargs": kwargs or {}}}),
            headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def assertRefusLectureSeule(self, appel):
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            appel()
        texte = refus.exception.faultString
        self.assertTrue(any(p in texte for p in PHRASES), texte[-300:])
        return texte

    def jeton(self):
        """Instance ouverte à la santé, consentement donné à l'écran, et un tour
        vivant : le jeton que le MCP de Gen présente."""
        from odoo.addons.bf_claude_chat.models import gen_sensitive
        self.env["ir.config_parameter"].sudo().set_param(PARAM, "bf_health")
        self.authenticate("vg-sam", "vg-sam-mdp")
        r = self.appel_web("bf.gen.consent", "create", [{"scope": "bf_health"}])
        self.assertNotIn("error", r)
        session = self.env["claude.chat.session"].sudo().create(
            {"user_id": self.sam.id, "name": "x", "origin": "web"})
        pending = self.env["claude.chat.message"].sudo().create({
            "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
            "runner_heartbeat": fields.Datetime.now()})
        charge = {}
        gen_sensitive.preparer_tour(self.env, session, pending, charge)
        self.opener.cookies.pop("session_id", None)
        return charge["gen_grant"]["token"]

    # -- Le lien de la gardienne -----------------------------------
    def test_lien_de_gardienne_refuse_par_l_api(self):
        Wizard = "bf.household.emergency.link.wizard"
        self.assertRefusLectureSeule(lambda: self.rpc(
            Wizard, "create", {"card_id": self.carte.id, "duration": "168", "label": "x"}))
        self.assertRefusLectureSeule(lambda: self.rpc(
            "bf.household.emergency.card", "action_share_link", [self.carte.id]))
        # Un assistant ouvert à l'écran ne se termine pas non plus par l'API.
        wizard = self.env[Wizard].with_user(self.sam).create({"card_id": self.carte.id, "duration": "4"})
        self.assertRefusLectureSeule(lambda: self.rpc(Wizard, "action_create", [wizard.id]))
        self.assertRefusLectureSeule(lambda: self.rpc(
            "bf.household.emergency.link", "action_revoke", [1]))
        # Par /jsonrpc aussi.
        r = self.jsonrpc(Wizard, "create", {"card_id": self.carte.id, "duration": "168"})
        self.assertTrue(any(p in json.dumps(r, ensure_ascii=False) for p in PHRASES), r)
        self.assertFalse(self.env["bf.household.emergency.link"].sudo().search(
            [("card_id", "=", self.carte.id)]), "aucun lien n'est né")
        # Témoin : la lecture passe la garde (la règle du verrou rend vide sans jeton).
        self.assertEqual(self.rpc(Wizard, "search_count", []), 0)
        self.assertIn("url", self.rpc(Wizard, "fields_get", ["url"]))

    def test_meme_avec_le_jeton_seule_la_lecture_passe(self):
        jeton = self.jeton()
        ctx = {"bf_gen_grant": jeton}
        lu = self.rpc("bf.household.emergency.card", "read", [self.carte.id], ["allergies"], context=ctx)
        self.assertEqual(lu[0]["allergies"], "SECRETALLERGIE", "témoin : consentie, la carte se lit")
        self.assertRefusLectureSeule(lambda: self.rpc(
            "bf.household.emergency.link.wizard", "create",
            {"card_id": self.carte.id, "duration": "168"}, context=ctx))
        self.assertRefusLectureSeule(lambda: self.rpc(
            "bf.household.emergency.card", "write", [self.carte.id], {"allergies": "x"}, context=ctx))

    def test_l_ecran_partage_et_la_gardienne_lit(self):
        """Témoin positif : la personne crée le lien à l'écran, et la page
        publique (qui lit en superutilisateur) montre la carte, santé comprise."""
        self.authenticate("vg-sam", "vg-sam-mdp")
        Wizard = "bf.household.emergency.link.wizard"
        wid = self.appel_web(Wizard, "create", [{"card_id": self.carte.id, "duration": "4"}])["result"]
        self.assertNotIn("error", self.appel_web(Wizard, "action_create", [[wid]]))
        url = self.appel_web(Wizard, "read", [[wid], ["url"]])["result"][0]["url"]
        self.assertTrue(url)
        self.opener.cookies.pop("session_id", None)
        page = self.url_open(urlparse(url).path)  # sans session : comme la gardienne
        self.assertEqual(page.status_code, 200)
        self.assertIn("SECRETALLERGIE", page.text)
        self.assertIn("SECRETMEDHF", page.text)

    # -- « Effacer » une personne suivie ---------------------------
    def _dependant(self):
        dep = self.env["health.dependent"].with_user(self.sam).create(
            {"name": "Lea", "birth_month": "3", "birth_year": date.today().year - 8,
             "consentement_parent": True})
        self.env["health.vital"].with_user(self.sam).create(
            {"vital_type": "weight", "value": 25, "dependent_id": dep.id})
        return dep

    def test_effacer_refuse_par_l_api(self):
        dep = self._dependant()
        for methode in ("action_effacer", "action_recevoir", "action_proposer_passage"):
            with self.subTest(methode=methode):
                self.assertRefusLectureSeule(lambda: self.rpc("health.dependent", methode, [dep.id]))
        r = self.jsonrpc("health.dependent", "action_effacer", [dep.id])
        self.assertTrue(any(p in json.dumps(r, ensure_ascii=False) for p in PHRASES), r)
        self.env.invalidate_all()
        self.assertTrue(dep.sudo().exists(), "la personne suivie et ses fiches restent")
        jeton = self.jeton()
        self.assertRefusLectureSeule(lambda: self.rpc(
            "health.dependent", "action_effacer", [dep.id], context={"bf_gen_grant": jeton}))
        self.env.invalidate_all()
        self.assertTrue(dep.sudo().exists())
        # Témoin : avec le jeton, la lecture passe et rend la personne suivie.
        self.assertEqual(self.rpc("health.dependent", "search", [("id", "=", dep.id)],
                                  context={"bf_gen_grant": jeton}), [dep.id])

    def test_l_ecran_efface_toujours(self):
        """Témoin positif : le parent efface à l'écran."""
        dep = self._dependant()
        self.authenticate("vg-sam", "vg-sam-mdp")
        r = self.appel_web("health.dependent", "action_effacer", [[dep.id]])
        self.assertNotIn("error", r)
        self.env.invalidate_all()
        self.assertFalse(dep.sudo().exists())


@tagged("post_install", "-at_install", "verrou_gen")
class TestRattrapageDesConversations(TransactionCase):
    """Posé après Gen, le pont laissait les conversations
    déjà rattachées à une carte d'urgence non privées. Le crochet d'installation
    et la migration 18.0.1.1.0 les rattrapent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _sans_gen(cls.env):
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        cls.env["ir.config_parameter"].sudo().set_param("bf_health.activation_consent_required", "False")
        cls.sam = new_test_user(cls.env, login="vg-rattrape", groups=MEMBRE)
        cls.carte = cls.env["bf.household.emergency.card"].with_user(cls.sam).create({"allergies": "x"})

    def _conversation_d_avant_le_pont(self, modele, res_id):
        """Comme si Gen l'avait calculée avant que le pont ne déclare la portée."""
        session = self.env["claude.chat.session"].sudo().create(
            {"user_id": self.sam.id, "name": "x", "origin": "web", "res_model": modele, "res_id": res_id})
        self.env.flush_all()
        self.env.cr.execute("UPDATE claude_chat_session SET gen_scope = NULL, gen_private = FALSE, "
                            "gen_read_scopes = NULL WHERE id = %s", [session.id])
        self.env.invalidate_all()
        self.assertFalse(session.gen_private)
        return session

    def _migration(self):
        chemin = Path(__file__).resolve().parents[1] / "migrations" / "18.0.1.1.0" / "end-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_hfh_end_migrate_1_1_0", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def test_installation_rattrape_la_carte(self):
        from odoo.addons.bf_household_family_health import hooks
        session = self._conversation_d_avant_le_pont("bf.household.emergency.card", self.carte.id)
        publique = self._conversation_d_avant_le_pont("res.partner", self.sam.partner_id.id)
        hooks.post_init_hook(self.env)
        self.env.invalidate_all()
        self.assertTrue(session.gen_private)
        self.assertEqual(session.gen_scope, "bf_health")
        self.assertEqual(session.gen_read_scopes, "bf_health")
        self.assertFalse(publique.gen_private, "témoin : une conversation ordinaire reste publique")

    def test_montee_rattrape_la_carte(self):
        migrate = self._migration()
        session = self._conversation_d_avant_le_pont("bf.household.emergency.card", self.carte.id)
        migrate(self.env.cr, None)  # installation neuve : la migration ne joue pas
        self.env.invalidate_all()
        self.assertFalse(session.gen_private, "témoin : sans version d'origine, rien")
        migrate(self.env.cr, "18.0.1.0.2")
        self.env.invalidate_all()
        self.assertTrue(session.gen_private)
        self.assertEqual(session.gen_read_scopes, "bf_health")


# -- Fiches d'autrui et partages -----------------------------

def _jeton_par_l_ecran(case, login, mdp, user, portee="bf_health"):
    """Instance ouverte, consentement donné à l'écran par la personne, tour vivant :
    le jeton que le MCP de Gen présente."""
    from odoo.addons.bf_claude_chat.models import gen_sensitive
    case.env["ir.config_parameter"].sudo().set_param(PARAM, portee)
    case.authenticate(login, mdp)
    r = case.appel_web("bf.gen.consent", "create", [{"scope": portee}])
    case.assertNotIn("error", r, r)
    session = case.env["claude.chat.session"].sudo().create(
        {"user_id": user.id, "name": "x", "origin": "web"})
    pending = case.env["claude.chat.message"].sudo().create({
        "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
        "runner_heartbeat": fields.Datetime.now()})
    charge = {}
    gen_sensitive.preparer_tour(case.env, session, pending, charge)
    case.opener.cookies.pop("session_id", None)
    return charge["gen_grant"]["token"]


@tagged("post_install", "-at_install", "verrou_gen")
class TestSesPropresFiches(HttpCase):
    """Le consentement du LECTEUR ouvrait la santé
    d'AUTRUI. Une portée ouverte ne rend plus que les fiches dont la personne est
    titulaire (``_gen_owner_field`` de Gen). Vrais appels XML-RPC sous une clé d'API."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _sans_gen(cls.env):
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        ICP = cls.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_health.activation_consent_required", "False")
        ICP.set_param(PARAM, "")
        cls.sam = new_test_user(cls.env, login="t2-sam", password="t2-sam-mdp", name="Sam T2",
                                email="s@t2.test", groups=MEMBRE)
        cls.bea = new_test_user(cls.env, login="t2-bea", password="t2-bea-mdp", name="Bea T2",
                                email="b@t2.test", groups=MEMBRE)
        Cle = cls.env["res.users.apikeys"]
        cls.cle_sam = Cle.with_user(cls.sam).sudo()._generate(None, "t2-sam", None)
        cls.cle_bea = Cle.with_user(cls.bea).sudo()._generate(None, "t2-bea", None)
        Med = cls.env["health.medication"]
        cls.med_sam = Med.with_user(cls.sam).create({"name": "SECRETMEDSAM", "dosage": "1 mg", "state": "active"})
        cls.med_bea = Med.with_user(cls.bea).create({"name": "SECRETMEDBEA", "dosage": "5 mg", "state": "active"})
        Carte = cls.env["bf.household.emergency.card"]
        cls.carte_sam = Carte.with_user(cls.sam).create({"allergies": "ALLERGIESAM", "include_health": True})
        cls.carte_bea = Carte.with_user(cls.bea).create({"allergies": "ALLERGIEBEA", "include_health": True})
        # Un jeune enfant : Sam en tient les fiches (parent principal), Bea est second parent.
        cls.dep = cls.env["health.dependent"].with_user(cls.sam).create(
            {"name": "Lou", "birth_month": "3", "birth_year": date.today().year - 7,
             "consentement_parent": True, "coparent_id": cls.bea.id})
        cls.enfant = cls.dep.sudo().household_child_id
        cls.med_enfant = Med.with_user(cls.bea).create(
            {"name": "SECRETMEDENFANT", "state": "active", "dependent_id": cls.dep.id})
        # Créée par Bea (second parent, qui peut l'écrire) : son auteur n'est pas son
        # titulaire. Gen la rend à Sam, qui tient les fiches de l'enfant, pas à Bea.
        cls.carte_enfant = Carte.with_user(cls.bea).create(
            {"child_id": cls.enfant.id, "allergies": "ALLERGIEENFANT", "include_health": True})
        assert cls.carte_enfant.create_uid == cls.bea

    def rpc(self, user, cle, model, method, *args, **kw):
        return self.xmlrpc_object.execute_kw(self.env.cr.dbname, user.id, cle, model, method, list(args), kw)

    def appel_web(self, model, method, args, kwargs=None):
        r = self.url_open("/web/dataset/call_kw/%s/%s" % (model, method), data=json.dumps({
            "jsonrpc": "2.0", "method": "call",
            "params": {"model": model, "method": method, "args": args, "kwargs": kwargs or {}}}),
            headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_sonde_a_la_carte_d_autrui_reste_fermee(self):
        """La sonde A du relecteur : avec le jeton de Sam, la carte de Bea (et son
        médicament) rend ``[]``. Témoin : Sam lit SA carte et SES fiches."""
        self.assertEqual(self.dep.sudo().create_uid, self.sam, "Sam tient les fiches de l'enfant")
        jeton = _jeton_par_l_ecran(self, "t2-sam", "t2-sam-mdp", self.sam)
        self.assertFalse(self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.bea.id)]))
        ctx = {"bf_gen_grant": jeton}
        Carte = "bf.household.emergency.card"
        self.assertEqual(self.rpc(self.sam, self.cle_sam, Carte, "search_read",
                                  [("holder_user_id", "=", self.bea.id)], ["allergies", "health_summary"],
                                  context=ctx), [])
        self.assertEqual(self.rpc(self.sam, self.cle_sam, "health.medication", "search_read",
                                  [("id", "=", self.med_bea.id)], ["name"], context=ctx), [])
        with self.assertRaises(xmlrpc.client.Fault):
            self.rpc(self.sam, self.cle_sam, Carte, "read", [self.carte_bea.id], ["allergies"], context=ctx)
        # Témoin positif : la sienne, résumé santé compris, et son médicament.
        siennes = self.rpc(self.sam, self.cle_sam, Carte, "search_read", [("holder_user_id", "=", self.sam.id)],
                           ["allergies", "health_summary"], context=ctx)
        self.assertEqual(len(siennes), 1)
        self.assertEqual(siennes[0]["allergies"], "ALLERGIESAM")
        self.assertIn("SECRETMEDSAM", siennes[0]["health_summary"])
        self.assertNotIn("SECRETMEDBEA", siennes[0]["health_summary"])
        meds = self.rpc(self.sam, self.cle_sam, "health.medication", "search_read", [], ["name"], context=ctx)
        noms = {m["name"] for m in meds}
        self.assertIn("SECRETMEDSAM", noms)
        self.assertNotIn("SECRETMEDBEA", noms)
        # Toutes les cartes que Sam tient : la sienne et celle de l'enfant, pas celle de Bea.
        ids = self.rpc(self.sam, self.cle_sam, Carte, "search", [], context=ctx)
        self.assertEqual(sorted(ids), sorted([self.carte_sam.id, self.carte_enfant.id]))

    def test_enfant_tenu_par_le_parent_principal_seulement(self):
        """Les fiches d'un enfant ont pour auteur le parent qui les tient : il les
        garde (fiche notée par le second parent comprise) ; le second parent, même
        consentant, ne les lit pas par Gen. Témoin : il les lit à l'écran."""
        jeton_sam = _jeton_par_l_ecran(self, "t2-sam", "t2-sam-mdp", self.sam)
        ctx = {"bf_gen_grant": jeton_sam}
        lu = self.rpc(self.sam, self.cle_sam, "bf.household.emergency.card", "read",
                      [self.carte_enfant.id], ["allergies", "health_summary"], context=ctx)
        self.assertEqual(lu[0]["allergies"], "ALLERGIEENFANT")
        self.assertIn("SECRETMEDENFANT", lu[0]["health_summary"])
        self.assertEqual(self.rpc(self.sam, self.cle_sam, "health.medication", "search",
                                  [("id", "=", self.med_enfant.id)], context=ctx), [self.med_enfant.id])
        jeton_bea = _jeton_par_l_ecran(self, "t2-bea", "t2-bea-mdp", self.bea)
        ctx = {"bf_gen_grant": jeton_bea}
        self.assertEqual(self.rpc(self.bea, self.cle_bea, "bf.household.emergency.card", "search",
                                  [("id", "in", [self.carte_enfant.id, self.carte_sam.id])], context=ctx), [])
        self.assertEqual(self.rpc(self.bea, self.cle_bea, "health.medication", "search",
                                  [("id", "=", self.med_enfant.id)], context=ctx), [])
        self.assertEqual(self.rpc(self.bea, self.cle_bea, "health.dependent", "search",
                                  [("id", "=", self.dep.id)], context=ctx), [])
        self.assertEqual(self.rpc(self.bea, self.cle_bea, "health.medication", "search",
                                  [("id", "=", self.med_bea.id)], context=ctx), [self.med_bea.id],
                         "témoin : Bea lit les siennes")
        # Témoin : à l'écran, le second parent lit les fiches de l'enfant et la carte.
        self.authenticate("t2-bea", "t2-bea-mdp")
        r = self.appel_web("health.medication", "search_read",
                           [[("id", "=", self.med_enfant.id)], ["name"]])
        self.assertEqual([m["name"] for m in r["result"]], ["SECRETMEDENFANT"])
        r = self.appel_web("bf.household.emergency.card", "read", [[self.carte_enfant.id], ["allergies"]])
        self.assertEqual(r["result"][0]["allergies"], "ALLERGIEENFANT")


@tagged("post_install", "-at_install", "verrou_gen")
class TestPartageDeLAdo(TransactionCase):
    """Une fiche qu'un ado partage avec son parent a l'ado pour
    auteur. Fermée au parent par Gen, même consentant ; ouverte à l'ado (témoin), et
    au parent à l'écran (témoin)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _sans_gen(cls.env):
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        ICP = cls.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_health.activation_consent_required", "False")
        ICP.set_param(PARAM, "bf_health")
        cls.parent = new_test_user(cls.env, login="t2-parent", name="Parent T2", groups=MEMBRE)
        cls.ado = new_test_user(cls.env, login="t2-ado", name="Ado T2", groups=MEMBRE)
        cls.bf = new_test_user(cls.env, login="t2-admin", name="Admin T2",
                               groups="base.group_user,base.group_system")

    def test_le_partage_de_l_ado_reste_ferme_au_parent(self):
        from odoo.addons.bf_claude_chat.models import gen_sensitive
        today = date.today()
        dep = self.env["health.dependent"].with_user(self.parent).create(
            {"name": "Ado", "birth_month": str(today.month), "birth_year": today.year - 10,
             "consentement_parent": True})
        dep.sudo().write({"birth_year": today.year - 14, "birth_month": str(today.month)})
        self.env.invalidate_all()
        Dep = self.env["health.dependent"].with_user(self.bf)
        Dep.browse(dep.id).write({"ado_id": self.ado.id})
        Dep.browse(dep.id).action_proposer_passage()
        self.env.invalidate_all()
        self.env["health.dependent"].with_user(self.ado).browse(dep.id).action_recevoir()
        self.env.invalidate_all()
        self.env["health.dependent"].with_user(self.ado).browse(dep.id).write({"partage_medication": True})
        med = self.env["health.medication"].with_user(self.ado).create({"name": "SECRETMEDADO"})
        partage = self.env["health.share"].sudo().search([("owner_id", "=", self.ado.id)])
        self.assertTrue(partage)
        self.env.invalidate_all()
        # Témoin : à l'écran (hors API), le parent lit le partage.
        self.assertEqual(self.env["health.medication"].with_user(self.parent).search(
            [("id", "=", med.id)]), med)

        def jeton(user):
            self.env["bf.gen.consent"].with_user(user).create({"scope": "bf_health"})
            session = self.env["claude.chat.session"].sudo().create(
                {"user_id": user.id, "name": "x", "origin": "web"})
            pending = self.env["claude.chat.message"].sudo().create({
                "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
                "runner_heartbeat": fields.Datetime.now()})
            charge = {}
            gen_sensitive.preparer_tour(self.env, session, pending, charge)
            return charge["gen_grant"]["token"]

        def par_gen(user, cle, modele, domaine):
            with gen_sensitive.appel_api():
                env = self.env(user=user, context={gen_sensitive.CLE_JETON: cle})
                gen_sensitive.oublier(env)
                return env[modele].search(domaine)

        jeton_parent, jeton_ado = jeton(self.parent), jeton(self.ado)
        self.assertFalse(par_gen(self.parent, jeton_parent, "health.medication", [("id", "=", med.id)]))
        self.assertFalse(par_gen(self.parent, jeton_parent, "health.share", [("id", "in", partage.ids)]))
        self.assertEqual(par_gen(self.ado, jeton_ado, "health.medication", [("id", "=", med.id)]), med,
                         "témoin : l'ado lit sa propre fiche")
        self.assertEqual(par_gen(self.ado, jeton_ado, "health.share", [("id", "in", partage.ids)]), partage)


PHRASES_FAMILLE = ("Through the external API, the parents of a child and the members of the household "
                   "do not change", "Par l'API externe, les parents d'un enfant et les membres du foyer")


@tagged("post_install", "-at_install", "verrou_gen")
class TestGestesDeLaFamilleRefuses(HttpCase):
    """Les gestes de modèles NON sensibles qui
    changent en sudo le titulaire des fiches santé sont refusés à l'API externe,
    avant toute écriture. Un essai par chemin ; témoins à l'écran."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _sans_gen(cls.env):
            raise unittest.SkipTest("Gen (bf_claude_chat) n'est pas installé")
        cls.env["ir.config_parameter"].sudo().set_param("bf_health.activation_consent_required", "False")
        gestion = MEMBRE + ",bf_household_family.group_household_manager"
        cls.sam = new_test_user(cls.env, login="g6-sam", password="g6-sam-mdp", name="Sam G6",
                                email="s@g6.test", groups=gestion)
        cls.bea = new_test_user(cls.env, login="g6-bea", password="g6-bea-mdp", name="Bea G6",
                                email="b@g6.test", groups=MEMBRE)
        cls.teo = new_test_user(cls.env, login="g6-teo", password="g6-teo-mdp", name="Teo G6",
                                email="t@g6.test", groups=MEMBRE)
        today = date.today()
        cls.teo.sudo().write({"bf_household_role": "teen", "bf_household_birth_month": str(today.month),
                              "bf_household_birth_year": today.year - 15})
        Cle = cls.env["res.users.apikeys"]
        cls.cle_sam = Cle.with_user(cls.sam).sudo()._generate(None, "g6-sam", None)
        cls.cle_teo = Cle.with_user(cls.teo).sudo()._generate(None, "g6-teo", None)
        cls.admin = cls.env.ref("base.user_admin")
        cls.cle_admin = Cle.with_user(cls.admin).sudo()._generate(None, "g6-admin", None)
        cls.dep = cls.env["health.dependent"].with_user(cls.sam).create(
            {"name": "Noa", "birth_month": "3", "birth_year": today.year - 7,
             "consentement_parent": True, "coparent_id": cls.bea.id})
        cls.enfant = cls.dep.sudo().household_child_id
        cls.vital = cls.env["health.vital"].with_user(cls.sam).create(
            {"vital_type": "weight", "value": 22, "dependent_id": cls.dep.id})

    def rpc(self, user, cle, model, method, *args, **kw):
        return self.xmlrpc_object.execute_kw(self.env.cr.dbname, user.id, cle, model, method, list(args), kw)

    def appel_web(self, model, method, args, kwargs=None):
        r = self.url_open("/web/dataset/call_kw/%s/%s" % (model, method), data=json.dumps({
            "jsonrpc": "2.0", "method": "call",
            "params": {"model": model, "method": method, "args": args, "kwargs": kwargs or {}}}),
            headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def assertRefus(self, appel):
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            appel()
        texte = refus.exception.faultString
        self.assertTrue(any(p in texte for p in PHRASES_FAMILLE), texte[-300:])

    def titulaire(self):
        self.env.invalidate_all()
        return self.dep.sudo().create_uid, self.vital.sudo().create_uid

    def test_enfant_write_refuse(self):
        Enfant = "bf.household.child"
        for vals in ({"name": "Renommee"}, {"second_parent_id": False},
                     {"primary_parent_id": self.bea.id}, {"name": "x", "birth_day": 3}):
            with self.subTest(vals=vals):
                self.assertRefus(lambda: self.rpc(self.sam, self.cle_sam, Enfant, "write",
                                                  [self.enfant.id], vals))
        self.env.invalidate_all()
        self.assertEqual(self.enfant.sudo().name, "Noa")
        self.assertEqual(self.dep.sudo().name, "Noa")
        self.assertEqual(self.enfant.sudo().second_parent_id, self.bea)
        self.assertEqual(self.dep.sudo().coparent_id, self.bea)
        # Témoin : un champ qui ne touche pas le titulaire passe par l'API.
        self.assertTrue(self.rpc(self.sam, self.cle_sam, Enfant, "write", [self.enfant.id], {"birth_day": 4}))

    def test_echanger_les_parents_refuse(self):
        self.assertRefus(lambda: self.rpc(self.sam, self.cle_sam, "bf.household.child",
                                          "action_swap_parents", [self.enfant.id]))
        self.assertEqual(self.titulaire(), (self.sam, self.sam))

    def test_retirer_un_membre_refuse(self):
        self.assertRefus(lambda: self.rpc(self.sam, self.cle_sam, "bf.household.member",
                                          "action_remove", [self.teo.id]))
        self.env.invalidate_all()
        self.assertTrue(self.teo.sudo().active)

    def test_quitter_le_foyer_refuse(self):
        wid = self.rpc(self.teo, self.cle_teo, "bf.household.leave", "create", {"confirm": True})
        self.assertRefus(lambda: self.rpc(self.teo, self.cle_teo, "bf.household.leave", "action_leave", [wid]))
        self.env.invalidate_all()
        self.assertTrue(self.teo.sudo().active)
        self.assertFalse(self.env["bf.household.departure"].sudo().search([("user_id", "=", self.teo.id)]))

    def test_programmer_un_retrait_refuse(self):
        Retrait = "bf.household.member.removal"
        wid = self.rpc(self.admin, self.cle_admin, Retrait, "create", {"user_id": self.sam.id})
        self.assertRefus(lambda: self.rpc(self.admin, self.cle_admin, Retrait, "action_schedule", [wid]))
        self.assertFalse(self.env["bf.household.departure"].sudo().search([("user_id", "=", self.sam.id)]))

    def test_l_ecran_renomme_echange_et_retire_toujours(self):
        """Témoins positifs : à l'écran, le parent renomme l'enfant (Healthy Fox
        suit), échange les parents (les fiches passent à Bea), le responsable retire
        un ado, et l'ado quitte le foyer."""
        self.authenticate("g6-sam", "g6-sam-mdp")
        self.assertNotIn("error", self.appel_web("bf.household.child", "write",
                                                 [[self.enfant.id], {"name": "Noa B"}]))
        self.env.invalidate_all()
        self.assertEqual(self.dep.sudo().name, "Noa B")
        self.assertNotIn("error", self.appel_web("bf.household.child", "action_swap_parents",
                                                 [[self.enfant.id]]))
        self.assertEqual(self.titulaire(), (self.bea, self.bea))
        teen2 = new_test_user(self.env, login="g6-teen2", name="Teen2 G6", groups=MEMBRE)
        teen2.sudo().write({"bf_household_role": "teen"})
        self.assertNotIn("error", self.appel_web("bf.household.member", "action_remove", [[teen2.id]]))
        self.env.invalidate_all()
        self.assertFalse(teen2.sudo().active)
        self.authenticate("g6-teo", "g6-teo-mdp")
        wid = self.appel_web("bf.household.leave", "create", [{"confirm": True}])["result"]
        self.assertNotIn("error", self.appel_web("bf.household.leave", "action_leave", [[wid]]))
        self.env.invalidate_all()
        self.assertFalse(self.teo.sudo().active)
