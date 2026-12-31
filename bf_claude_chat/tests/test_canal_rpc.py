"""Le canal ``api`` ne dépend plus du routage.

Odoo 18 retire la requête de la pile pendant un appel XML-RPC ou JSON-RPC
(``borrow_request``) : sans marque, le verrou prend l'appel pour du code
serveur et laisse tout lire. Jusqu'en 1.48.0, la marque se posait dans un
héritage du contrôleur RPC, que le routage sans base (``_serve_nodb`` : une
instance à plusieurs bases sans ``dbfilter`` qui en retienne une) ne charge
pas. Elle se pose désormais sur ``odoo.service.model.execute``.

Vrais appels, sous la clé API d'un usager. Une portée d'essai est posée sur
``res.partner.category`` le temps de l'essai : aucun module sensible requis.
"""
import json
import xmlrpc.client

import odoo.http
from odoo.exceptions import AccessError
from odoo.service import model as service_model
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged

from ..models import gen_sensitive

PORTEE = "essai.canal"
MODELE = "res.partner.category"
PHRASE = "Through the external API, a sensitive journal is read only"


def _marque():
    """Vrai pendant un appel marqué ``api``."""
    return getattr(gen_sensitive._FIL, "appel", None) is not None


class _PorteeDEssai:

    def _poser_portee(self):
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, PORTEE)
        self.patch(gen_sensitive, "portees_sensibles", lambda env: {MODELE: PORTEE})


@tagged("post_install", "-at_install", "verrou_gen")
class TestCanalDeLApiExterne(_PorteeDEssai, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="canal_a", password="canal_a_mdp",
                              groups="base.group_user,base.group_partner_manager")
        cls.a.lang = "en_US"
        cls.cle = cls.env["res.users.apikeys"].with_user(cls.a).sudo()._generate(
            None, "canal-a", None)
        cls.fiche = cls.env[MODELE].with_user(cls.a).create({"name": "Fiche du canal"})

    def setUp(self):
        super().setUp()
        self._poser_portee()

    # -- les trois portes de l'API externe --------------------------------

    def _xmlrpc(self, methode, *args, **kw):
        return self.xmlrpc_object.execute_kw(
            self.env.cr.dbname, self.a.id, self.cle, MODELE, methode, list(args), kw)

    def _jsonrpc(self, methode, *args, **kw):
        r = self.url_open("/jsonrpc", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {
                "service": "object", "method": "execute_kw",
                "args": [self.env.cr.dbname, self.a.id, self.cle, MODELE, methode,
                         list(args), kw]}}),
            headers={"Content-Type": "application/json"}).json()
        return r

    def _a_l_ecran(self, methode, *args, **kw):
        self.authenticate("canal_a", "canal_a_mdp")
        return self.url_open(f"/web/dataset/call_kw/{MODELE}/{methode}", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {
                "model": MODELE, "method": methode, "args": list(args), "kwargs": kw}}),
            headers={"Content-Type": "application/json"}).json()

    def _domaine(self):
        return [("id", "=", self.fiche.id)]

    # -- témoins ------------------------------------------------------------

    def test_temoins_la_cle_marche_et_l_ecran_lit_la_fiche(self):
        moi = self.xmlrpc_object.execute_kw(
            self.env.cr.dbname, self.a.id, self.cle, "res.users", "read",
            [[self.a.id], ["login"]], {})
        self.assertEqual(moi[0]["login"], "canal_a", "témoin : la clé API ouvre l'API")
        r = self._a_l_ecran("search_read", self._domaine(), ["name"])
        self.assertEqual([v["id"] for v in r["result"]], [self.fiche.id],
                         "témoin : à l'écran, la personne lit sa fiche")

    # -- les routes servies par une base -------------------------------------

    def test_xmlrpc_ne_lit_rien_sans_jeton(self):
        self.assertEqual(self._xmlrpc("search_read", self._domaine(), ["name"]), [])
        self.assertEqual(self._xmlrpc("search_count", self._domaine()), 0)

    def test_xmlrpc_ecriture_refusee(self):
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            self._xmlrpc("write", [self.fiche.id], {"name": "Écrite par l'API"})
        self.assertIn(PHRASE, refus.exception.faultString)
        self.assertEqual(self.fiche.name, "Fiche du canal")

    def test_jsonrpc_ne_lit_rien_et_n_ecrit_pas(self):
        r = self._jsonrpc("search_read", self._domaine(), fields=["name"])
        self.assertEqual(r.get("result"), [], r)
        r = self._jsonrpc("write", [self.fiche.id], {"name": "Écrite par l'API"})
        self.assertIn(PHRASE, json.dumps(r.get("error"), ensure_ascii=False), r)
        self.assertEqual(self.fiche.name, "Fiche du canal")

    # -- la requête qu'Odoo ne rattache à aucune base -----------------------

    def _sans_base(self):
        """Deux bases visibles, aucun ``dbfilter`` : la requête passe par
        ``_serve_nodb``. Rend la liste des chemins qui y sont passés."""
        base = self.env.cr.dbname
        self.patch(odoo.http, "db_list", lambda force=False, host=None: [base, "autre_base"])
        vus = []
        d_origine = odoo.http.Request._serve_nodb

        def compter(req):
            vus.append(req.httprequest.path)
            return d_origine(req)
        self.patch(odoo.http.Request, "_serve_nodb", compter)
        return vus

    def test_sans_base_xmlrpc_ne_lit_rien_et_n_ecrit_pas(self):
        vus = self._sans_base()
        self.assertEqual(self._xmlrpc("search_read", self._domaine(), ["name"]), [])
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            self._xmlrpc("write", [self.fiche.id], {"name": "Écrite sans base"})
        self.assertIn(PHRASE, refus.exception.faultString)
        self.assertEqual(self.fiche.name, "Fiche du canal")
        self.assertIn("/xmlrpc/2/object", vus, "l'appel est bien passé par le routage sans base")

    def test_sans_base_jsonrpc_ne_lit_rien(self):
        vus = self._sans_base()
        r = self._jsonrpc("search_read", self._domaine(), fields=["name"])
        self.assertEqual(r.get("result"), [], r)
        self.assertIn("/jsonrpc", vus, "l'appel est bien passé par le routage sans base")

    def _consentir_par_xmlrpc(self):
        return self.xmlrpc_object.execute_kw(
            self.env.cr.dbname, self.a.id, self.cle, "bf.gen.consent", "create",
            [{"scope": PORTEE}], {})

    def _consentements(self):
        return self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])

    def test_sans_base_le_consentement_ne_se_donne_pas_par_l_api(self):
        """Sans marque, ``_hors_requete`` prenait l'appel pour du code serveur :
        Gen aurait donné le consentement lui-même, sous la clé de la personne."""
        vus = self._sans_base()
        with self.assertRaises(xmlrpc.client.Fault) as refus:
            self._consentir_par_xmlrpc()
        self.assertIn("cannot be given through the API", refus.exception.faultString)
        self.assertFalse(self._consentements())
        self.assertIn("/xmlrpc/2/object", vus)

    def test_temoin_sans_la_garde_le_consentement_se_donnait(self):
        self.patch(service_model, "execute", service_model.execute._bf_gen_garde)
        self._sans_base()
        self._consentir_par_xmlrpc()
        self.assertTrue(self._consentements())

    def test_temoin_sans_la_garde_la_fiche_sort(self):
        """L'essai discrimine : la garde retirée, la même requête sans base rend
        la fiche (c'était la 1.48.0, dont l'héritage du contrôleur n'y était
        pas chargé)."""
        self.patch(service_model, "execute", service_model.execute._bf_gen_garde)
        vus = self._sans_base()
        lus = self._xmlrpc("search_read", self._domaine(), ["name"])
        self.assertEqual([v["id"] for v in lus], [self.fiche.id])
        self.assertIn("/xmlrpc/2/object", vus)


@tagged("post_install", "-at_install", "verrou_gen")
class TestGarderExecute(_PorteeDEssai, TransactionCase):
    """L'enveloppe elle-même : sa marque, sa garde, et la base sans le module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="garde_a", groups="base.group_user")
        cls.a.lang = "en_US"

    def setUp(self):
        super().setUp()
        self._poser_portee()
        # Le refus se traduit sous un curseur neuf, comme dans le serveur.
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)
        self.appels = []

    def _origine(self, db, uid, obj, method, *args, **kw):
        self.appels.append((obj, method, _marque()))
        return "rendu"

    def test_posee_une_seule_fois_par_processus(self):
        garde = service_model.execute
        self.assertIsNotNone(getattr(garde, "_bf_gen_garde", None), "la garde est posée")
        gen_sensitive.envelopper_execute()
        self.assertIs(service_model.execute, garde, "aucune seconde enveloppe")
        self.assertIsNone(getattr(garde._bf_gen_garde, "_bf_gen_garde", None))

    def test_lecture_marquee_ecriture_refusee(self):
        execute = gen_sensitive.garder_execute(self._origine, registre_de=lambda db: self.registry)
        self.assertEqual(execute("base", self.a.id, MODELE, "search_read", []), "rendu")
        self.assertEqual(self.appels, [(MODELE, "search_read", True)],
                         "la lecture passe, sous la marque du canal api")
        with self.assertRaises(AccessError) as refus:
            execute("base", self.a.id, MODELE, "write", [1], {"name": "x"})
        self.assertIn(PHRASE, str(refus.exception))
        self.assertEqual(len(self.appels), 1, "l'écriture n'atteint jamais Odoo")
        self.assertFalse(_marque(), "la marque tombe à la sortie")

    def test_base_sans_le_module_rien_ne_change(self):
        execute = gen_sensitive.garder_execute(self._origine, registre_de=lambda db: {})
        self.assertEqual(execute("autre", self.a.id, MODELE, "write", [1], {"name": "x"}), "rendu")
        self.assertEqual(self.appels, [(MODELE, "write", False)],
                         "ni garde ni marque sur une base où Gen n'est pas installé")
