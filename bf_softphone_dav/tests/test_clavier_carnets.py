"""Le clavier du téléphone propose les cartes des carnets personnels.

La recherche de contacts du clavier lit aussi
``bf.dav.card`` : les carnets de l'usager et ceux qu'on lui partage, jamais
ceux d'un collègue. Modèle : la recherche de destinataires de la Messagerie
(bf_sms_archive 18.0.5.30.2), poste coupé, jamais ``false``.

Chaque essai lit ce que ``softphone_search_contacts`` REND à l'usager (le
chemin du clavier web et de ``/bf_softphone/mobile/v1/contacts``), avec un
témoin. Données fictives : 555-0960 à 555-0969, noms « Zqxfictive … » (un jeton qu'aucune fiche
de la base ne porte : la recherche des fiches lit toute la base, et un vrai nom ferait
dépendre l'essai de ses données).
"""

import uuid
from unittest.mock import patch

from odoo.addons.bf_softphone.models import res_users as module_softphone
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,bf_softphone.group_softphone_user"
PLAGE_DES_ESSAIS = "514555%"
_CLE = "right(regexp_replace(coalesce({0}, ''), '\\D', '', 'g'), 10)"


def neutraliser_les_fiches_de_la_plage(env):
    """Les fiches res.partner de la BASE dont le téléphone ou le cellulaire tombe
    dans la plage des essais (dix derniers chiffres) perdent ce numéro le temps de
    la classe : l'écriture vit dans la transaction de la classe et se défait avec
    elle. Puis on vérifie qu'il n'en reste aucune. Même fonction que dans les
    essais de bf_sms_dav et de bf_sms_archive, recopiée : un import d'un
    module à l'autre casserait la variante publiée. La recherche des fiches du clavier lit toute la base."""
    env["res.partner"].flush_model(["phone", "mobile"])
    tel, cell = _CLE.format("phone"), _CLE.format("mobile")
    env.cr.execute(
        f"""UPDATE res_partner
               SET phone = CASE WHEN {tel} LIKE %(plage)s THEN NULL ELSE phone END,
                   mobile = CASE WHEN {cell} LIKE %(plage)s THEN NULL ELSE mobile END
             WHERE {tel} LIKE %(plage)s OR {cell} LIKE %(plage)s""",
        {"plage": PLAGE_DES_ESSAIS})
    neutralisees = env.cr.rowcount
    env["res.partner"].invalidate_model(["phone", "mobile"])
    env.cr.execute(
        f"SELECT count(*) FROM res_partner WHERE {tel} LIKE %(plage)s OR {cell} LIKE %(plage)s",
        {"plage": PLAGE_DES_ESSAIS})
    reste = env.cr.fetchone()[0]
    assert not reste, f"{reste} fiche(s) de la base encore dans la plage des essais"
    return neutralisees


def _vcf(uid, nom, *tels):
    return "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{nom}", *tels,
                        "END:VCARD"]) + "\r\n"


@tagged("bf_softphone_dav", "softphone_dav", "post_install", "-at_install")
class TestClavierCarnets(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        neutraliser_les_fiches_de_la_plage(cls.env)
        cls.alice = new_test_user(cls.env, login="alice_clavier", groups=GROUPES)
        cls.bob = new_test_user(cls.env, login="bob_clavier", groups=GROUPES)
        cls.charlie = new_test_user(cls.env, login="charlie_clavier", groups=GROUPES)
        cls.dehors = new_test_user(cls.env, login="dehors_clavier", groups="base.group_user")
        Book = cls.env["bf.dav.addressbook"].sudo()
        cls.carnet_alice = Book.create({"name": "Carnet fictif A", "owner_id": cls.alice.id})
        cls.carnet_bob = Book.create({"name": "Carnet fictif B", "owner_id": cls.bob.id})
        cls.carnet_charlie = Book.create({"name": "Carnet fictif C", "owner_id": cls.charlie.id})
        cls.partage = cls.env["bf.dav.addressbook.share"].sudo().create(
            {"book_id": cls.carnet_bob.id, "grantee_id": cls.alice.id, "level": "read"})
        cls._carte(cls.carnet_alice, "Zqxfictive Fictive",
                   "TEL;TYPE=CELL:+1 514 555-0960", "TEL;TYPE=WORK:514 555-0961 poste 22")
        cls._carte(cls.carnet_alice, "Zqxfictive Poste Court", "TEL:ext. 9")
        cls._carte(cls.carnet_alice, "Zqxfictive Doublon", "TEL:+15145550964")
        cls._carte(cls.carnet_bob, "Zqxfictive Partagée", "TEL:+15145550962")
        cls._carte(cls.carnet_charlie, "Zqxfictive Secrète", "TEL:+15145550963")
        cls.fiche = cls.env["res.partner"].create({"name": "Zqxfictive Fiche", "mobile": "+15145550964"})

    @classmethod
    def _carte(cls, carnet, nom, *tels):
        uid = f"essai-clavier-{uuid.uuid4()}"
        return cls.env["bf.dav.card"].sudo().create({
            "book_id": carnet.id, "uid": uid, "href": uid + ".vcf", "name": nom,
            "vcard": _vcf(uid, nom, *tels)})

    def setUp(self):
        super().setUp()
        module_softphone._SEARCH_HITS.clear()

    def _cherche(self, terme, usager=None, limit=20):
        return self.env["res.users"].with_user(usager or self.alice).softphone_search_contacts(
            terme, limit=limit)

    def _noms(self, rendus):
        return sorted(r["name"] for r in rendus)

    def test_les_carnets_de_l_usager_et_ceux_qu_on_lui_partage(self):
        rendus = self._cherche("Zqxfictive")
        self.assertEqual(self._noms(rendus),
                         ["Zqxfictive Fiche", "Zqxfictive Fictive", "Zqxfictive Fictive", "Zqxfictive Partagée"])
        self.assertNotIn("Zqxfictive Secrète", self._noms(rendus), "jamais le carnet d'un collègue")
        self.assertIn("Zqxfictive Secrète", self._noms(self._cherche("Zqxfictive", self.charlie)),
                      "témoin : la carte se trouve dans le carnet de son propriétaire")

    def test_un_carnet_qui_n_est_plus_partage_ne_se_lit_plus(self):
        self.partage.unlink()
        self.assertNotIn("Zqxfictive Partagée", self._noms(self._cherche("Zqxfictive")))

    def test_un_carnet_archive_ne_se_lit_plus(self):
        self.carnet_alice.active = False
        self.assertEqual(self._noms(self._cherche("Zqxfictive")), ["Zqxfictive Fiche", "Zqxfictive Partagée"])

    def test_poste_coupe_numero_court_ecarte_jamais_false(self):
        rendus = self._cherche("Zqxfictive")
        numeros = sorted(r["number"] for r in rendus if r["name"] == "Zqxfictive Fictive")
        self.assertEqual(numeros, ["+1 514 555-0960", "514 555-0961"])
        self.assertNotIn("Zqxfictive Poste Court", self._noms(rendus))
        for r in rendus:
            self.assertIsInstance(r["name"], str)
            self.assertIsInstance(r["number"], str)
            self.assertTrue(r["number"])

    def test_un_numero_une_fois_la_fiche_d_abord(self):
        rendus = self._cherche("Zqxfictive")
        au_0964 = [r for r in rendus if r["number"].endswith("0964")]
        self.assertEqual([(r["id"], r["name"]) for r in au_0964], [(self.fiche.id, "Zqxfictive Fiche")])

    def test_identifiants_uniques_negatifs_pour_les_cartes(self):
        rendus = self._cherche("Zqxfictive")
        ids = [r["id"] for r in rendus]
        self.assertEqual(len(ids), len(set(ids)), "clé de liste du clavier et de l'appli")
        cartes = [r for r in rendus if r["name"] != "Zqxfictive Fiche"]
        self.assertTrue(cartes)
        self.assertTrue(all(isinstance(r["id"], int) and r["id"] < 0 for r in cartes))

    def test_par_le_numero_depuis_l_appli(self):
        """L'appli cherche aussi par chiffres (le clavier web non) : trois
        chiffres et plus suffisent."""
        rendus = self._cherche("5550962")
        self.assertEqual([r["name"] for r in rendus if r["id"] < 0], ["Zqxfictive Partagée"],
                         "les cartes ; une fiche de la base au même numéro passerait devant")

    def test_une_seule_lettre_ne_cherche_rien(self):
        self.assertEqual(self._cherche("Z"), [])
        self.assertIn("Zqxfictive Partagée", self._noms(self._cherche("Zq")),
                      "témoin : deux lettres suffisent")

    def test_la_limite_tient(self):
        self.assertEqual(len(self._cherche("Zqxfictive", limit=2)), 2)

    def test_une_fiche_sans_nom_rend_du_texte(self):
        societe = self.env["res.partner"].create({"name": "Entreprise fictive", "is_company": True})
        sans_nom = self.env["res.partner"].create({"parent_id": societe.id, "type": "other",
                                                   "phone": "514 555-0965"})
        rendus = self._cherche("555-0965")
        la_sienne = [r for r in rendus if r["id"] == sans_nom.id]
        self.assertEqual(len(la_sienne), 1, "la fiche sans nom est bien celle qui est rendue")
        self.assertIsInstance(la_sienne[0]["name"], str)
        self.assertTrue(all(isinstance(r["name"], str) for r in rendus))

    def test_un_carnet_illisible_ne_prive_pas_des_fiches(self):
        Thread = type(self.env["sms.archive.thread"])
        with patch.object(Thread, "_dav_card_suggestions", side_effect=RuntimeError("carnet")), \
                self.assertLogs("odoo.addons.bf_softphone_dav.models.res_users", "WARNING"):
            rendus = self._cherche("Zqxfictive")
        self.assertEqual(self._noms(rendus), ["Zqxfictive Fiche"])

    def test_hors_du_groupe_refuse_comme_avant(self):
        with self.assertRaises(AccessError):
            self._cherche("Zqxfictive", self.dehors)


@tagged("bf_softphone_dav", "softphone_dav", "post_install", "-at_install")
class TestPoseDuPont(TransactionCase):
    """La post-migration 18.0.5.34.0 de bf_sms_archive marque le pont « to
    install » sur une base existante (un -u ne pose pas un module neuf), là où
    bf_softphone et bf_dav_server sont installés, et là seulement. Rejouée dans
    la transaction de l'essai (défaite avec lui)."""

    def _migration(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = get_module_path("bf_sms_archive") + "/migrations/18.0.5.34.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("migration_pont_clavier", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _etat(self, nom):
        self.env.cr.execute("SELECT state FROM ir_module_module WHERE name = %s", (nom,))
        return self.env.cr.fetchone()[0]

    def _poser(self, nom, etat):
        self.env.cr.execute("UPDATE ir_module_module SET state = %s WHERE name = %s", (etat, nom))

    def test_marque_le_pont_la_ou_les_deux_sont_installes(self):
        self._poser("bf_softphone_dav", "uninstalled")
        self._migration().migrate(self.env.cr, "18.0.5.33.0")
        self.assertEqual(self._etat("bf_softphone_dav"), "to install")

    def test_pont_absent_de_l_arbre_le_journal_le_dit(self):
        """Les deux modules sont là, mais
        l'arbre ne porte pas le pont (pas de fiche) : la migration ne se rejouera
        pas, elle doit le dire. Témoin : rien quand il manque bf_softphone."""
        migration = self._migration()
        self.env.cr.execute("UPDATE ir_module_module SET name = 'bf_softphone_dav_cache_essai'"
                            " WHERE name = 'bf_softphone_dav'")
        with self.assertLogs("migration_pont_clavier", "WARNING") as journal:
            migration.migrate(self.env.cr, "18.0.5.33.0")
        self.assertIn("-i bf_softphone_dav", "".join(journal.output))
        self._poser("bf_softphone", "uninstalled")
        with self.assertNoLogs("migration_pont_clavier", "WARNING"):
            migration.migrate(self.env.cr, "18.0.5.33.0")

    def test_sans_carnets_ni_telephone_rien_n_est_marque(self):
        migration = self._migration()
        for absent in ("bf_dav_server", "bf_softphone"):
            with self.subTest(absent=absent):
                self._poser("bf_softphone_dav", "uninstalled")
                self._poser(absent, "uninstalled")
                migration.migrate(self.env.cr, "18.0.5.33.0")
                self.assertEqual(self._etat("bf_softphone_dav"), "uninstalled")
                self._poser(absent, "installed")
