"""Une ligne ne porte qu'une boîte de son propriétaire.

Le rangement de « Traité » et l'étoile agissent, en superutilisateur, dans la
boîte IMAP de ``account_id``. B posait sur SA ligne le compte de A : « Traité »
archivait, l'étoile marquait, le courriel de même Message-ID chez A.

Chaque refus a son témoin positif (le geste permis passe), et l'effet est
éprouvé sur le chemin réel : la connexion IMAP ouverte est celle de B, et,
témoin de la faille, une ligne qui porte le compte de A (posé en
superutilisateur, comme avant la garde) ouvre bien la boîte de A.

Données inventées ; aucune connexion IMAP (faux serveur du module).
"""
import contextlib
import json
import xmlrpc.client
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, get_db_name, new_test_user, tagged

from ..models.chemin_interne import chemin_interne
from .common import MobileApiCase
from .test_suivi_etoile import FakeImapEtoiles

IMAP = "odoo.addons.bf_email_management.models.bf_email_imap"
MID = "<meme-mid-essai@exterieur.invalid>"
# Le refus de CETTE garde, en anglais ou traduit : un autre AccessError
# (règle de lecture, authentification) ne doit pas faire passer un essai.
REFUS = r"owner's mailboxes|boîtes de son propriétaire"


def par_rpc():
    """Un appel d'usager : ni superutilisateur, ni chemin interne. Rien à
    simuler (XML-RPC aussi est servi sans requête) ; les essais HTTP plus bas
    passent par les vraies routes."""
    return contextlib.nullcontext()


class CompteCase(MobileApiCase):
    """A = ``owner`` (boîte ``account``), B = ``stranger`` (deux boîtes)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Compte = cls.env["bf.email.account"]
        cls.compte_b = Compte.create({
            "name": "Boîte de B", "user_id": cls.stranger.id,
            "host": "imap.b.invalid", "port": 993,
            "login": "stranger@test.invalid", "password": "x",
            "state": "connected"})
        cls.compte_b2 = Compte.create({
            "name": "2e boîte de B", "user_id": cls.stranger.id,
            "host": "imap.b2.invalid", "port": 993,
            "login": "b2@test.invalid", "password": "x",
            "state": "connected"})
        # La ligne de A et celle de B citent le même Message-ID : c'est ce
        # que le rangement et l'étoile cherchent dans la boîte visée.
        cls.inbound.sudo().write({"message_id_header": MID})
        cls.ligne_b = cls.env["bf.email"].with_user(cls.stranger).create({
            "subject": "Copie de B", "email_from": "client@acme.test",
            "direction": "in", "status": "new", "source": "imap",
            "user_id": cls.stranger.id, "account_id": cls.compte_b.id,
            "message_id_header": MID, "imap_uid": "501",
            "imap_folder": "INBOX", "imap_in_inbox": True,
            "date": "2026-12-28 15:00:00"})

    def en_b(self):
        return self.env["bf.email"].with_user(self.stranger)

    def refuse(self, geste):
        with par_rpc(), self.assertRaisesRegex(AccessError, REFUS):
            with self.env.cr.savepoint():
                geste()


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestGardeDuCompte(CompteCase):

    # ── Refus ──

    def test_compte_et_proprietaire_changes_ensemble(self):
        # Sous la marque interne, le nouveau propriétaire est jugé.
        with chemin_interne(), self.assertRaisesRegex(AccessError, REFUS):
            with self.env.cr.savepoint():
                self.en_b().browse(self.ligne_b.id).write({
                    "user_id": self.owner.id, "account_id": self.compte_b2.id})

    def test_b_ne_pose_pas_le_compte_de_a_sur_sa_ligne(self):
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id}))
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.account_id, self.compte_b)

    def test_b_ne_le_pose_pas_avec_un_autre_champ(self):
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id, "is_flagged": True}))

    def test_b_ne_cree_pas_une_ligne_au_compte_de_a(self):
        self.refuse(lambda: self.en_b().create({
            "subject": "forgée", "direction": "in", "user_id": self.stranger.id,
            "account_id": self.account.id, "message_id_header": MID,
                "date": "2026-12-28 15:00:00"}))

    # Les défauts ne sont plus refusés : ils sont IGNORÉS (une création
    # en sudo les reprenait et sautait toutes les gardes).

    def _creee(self, modele):
        self._n = getattr(self, "_n", 0) + 1
        return modele.create({
            "subject": "forgée", "direction": "in",
            "message_id_header": "<forgee-essai-%d@exterieur.invalid>" % self._n,
            "date": "2026-12-28 15:00:00"})

    def test_le_defaut_du_contexte_est_ignore(self):
        for modele in (self.en_b(), self.en_b().sudo()):
            with self.env.cr.savepoint():
                ligne = self._creee(modele.with_context(
                    default_account_id=self.account.id))
                self.assertFalse(ligne.account_id)
                self.assertEqual(ligne.user_id, self.stranger)

    def test_un_ir_default_de_b_est_ignore(self):
        self.env["ir.default"].set("bf.email", "account_id", self.account.id,
                                   user_id=self.stranger.id)
        self.assertEqual(self.en_b().default_get(["account_id"]).get("account_id"),
                         self.account.id, "témoin : le défaut est bien posé")
        for modele in (self.en_b(), self.en_b().sudo()):
            with self.env.cr.savepoint():
                self.assertFalse(self._creee(modele).account_id)

    def test_un_compte_archive_de_a_reste_a_a(self):
        self.account.active = False
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id}))

    def test_un_compte_inexistant_est_refuse_par_la_garde(self):
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": 987654321}))

    def test_l_administrateur_courriel_non_plus(self):
        self.stranger.groups_id = [(4, self.env.ref(
            "bf_email_management.group_email_admin").id)]
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id}))

    def test_une_ligne_confiee_ne_change_pas_de_boite_pour_autant(self):
        # Ligne de A sur la boîte de B (« Confier à ») : A ne la déplace pas
        # vers une autre boîte de B.
        confiee = self.ligne_b.sudo()
        confiee.write({"user_id": self.owner.id,
                       "message_id_header": "<confiee-essai@exterieur.invalid>"})
        self.refuse(lambda: self.env["bf.email"].with_user(self.owner).browse(
            confiee.id).write({"account_id": self.compte_b2.id}))

    # ── Témoins positifs ──

    def test_b_passe_sa_ligne_sur_sa_deuxieme_boite(self):
        with par_rpc():
            self.en_b().browse(self.ligne_b.id).write(
                {"account_id": self.compte_b2.id})
        self.assertEqual(self.ligne_b.account_id, self.compte_b2)

    def test_b_cree_sur_sa_boite_explicite(self):
        with par_rpc():
            explicite = self.en_b().create({
                "subject": "à moi", "direction": "in",
                "date": "2026-12-28 15:00:00", "account_id": self.compte_b.id})
            en_sudo = self.en_b().sudo().create({
                "subject": "à moi aussi", "direction": "in",
                "date": "2026-12-28 15:00:00", "account_id": self.compte_b2.id})
        self.assertEqual(explicite.account_id, self.compte_b)
        self.assertEqual(en_sudo.account_id, self.compte_b2)

    def test_b_retire_le_compte_de_sa_ligne(self):
        with par_rpc():
            self.en_b().browse(self.ligne_b.id).write({"account_id": False})
        self.assertFalse(self.ligne_b.account_id)

    def test_la_ligne_confiee_reste_ecrivable_par_son_proprietaire(self):
        confiee = self.ligne_b.sudo()
        confiee.write({"user_id": self.owner.id,
                       "message_id_header": "<confiee-essai@exterieur.invalid>"})
        a = self.env["bf.email"].with_user(self.owner).browse(confiee.id)
        with par_rpc():
            a.write({"account_id": self.compte_b.id, "is_flagged": True})
            a.write({"category": "client"})
        self.assertEqual(confiee.category, "client")
        self.assertEqual(confiee.account_id, self.compte_b)

    def test_sans_requete_le_refus_tient(self):
        # XML-RPC retire la requête de la pile (`borrow_request`) : la garde
        # du compte ne se borne donc pas à `request`.
        with self.assertRaisesRegex(AccessError, REFUS):
            with self.env.cr.savepoint():
                self.en_b().browse(self.ligne_b.id).write(
                    {"account_id": self.account.id})

    def test_le_superutilisateur_garde_le_geste(self):
        # Ingestion, rattrapage, balayage : en superutilisateur ou avec le
        # compte du propriétaire.
        self.ligne_b.sudo().write({"account_id": self.account.id})
        self.assertEqual(self.ligne_b.account_id, self.account)

    def test_l_ingestion_au_nom_du_proprietaire_passe(self):
        # Hors requête et hors sudo, comme `with_user(owner)` d'un cron.
        ligne = self.en_b().create({
            "subject": "ingérée", "direction": "in", "source": "imap",
            "date": "2026-12-28 15:00:00", "account_id": self.compte_b2.id,
            "message_id_header": "<ingeree-essai@exterieur.invalid>"})
        self.assertEqual(ligne.account_id, self.compte_b2)


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestEffetsDansLaBoite(CompteCase):
    """« Traité » et l'étoile, jusqu'à la connexion IMAP ouverte."""

    def _hotes(self, geste):
        ouvertes = []
        fake = FakeImapEtoiles(inbox={"501": MID})

        def ouvrir(host, *args, **kwargs):
            ouvertes.append(host)
            return fake
        with patch(f"{IMAP}.open_connection", side_effect=ouvrir):
            geste()
        return ouvertes, fake

    def _traiter(self):
        # Le geste de B sur SA ligne, tel qu'un appel RPC le permet : traitée,
        # rangement en attente. Le cron différé range en superutilisateur
        # dans la boîte que porte la ligne. (Le bouton web, lui, lit
        # `account_id.writeback_archive` sous B et levait déjà.)
        with par_rpc():
            self.en_b().browse(self.ligne_b.id).write({
                "is_handled": True, "imap_writeback_pending": True})
        self.env["bf.email"]._cron_imap_writeback_pending()

    def _etoiler(self):
        self.en_b().browse(self.ligne_b.id).action_flag()
        self.env["bf.email"]._cron_imap_flag_writeback()

    # Garde à l'effet : le compte de A, posé ici en superutilisateur (par un
    # chemin qui aurait échappé aux gardes), n'ouvre toujours pas sa boîte.
    # Sans elle, ces deux gestes l'ouvraient (mesuré avant la garde ; les
    # mutants le revérifient).

    def test_traite_ne_range_pas_chez_a_meme_compte_pose_en_sudo(self):
        self.ligne_b.sudo().account_id = self.account
        ouvertes, fake = self._hotes(self._traiter)
        self.assertEqual(ouvertes, [])
        self.assertEqual(fake.copied, [])
        self.assertFalse(self.ligne_b.imap_writeback_pending, "l'attente tombe")
        self.assertTrue(self.ligne_b.is_handled, "traitée ici")

    def test_etoile_ne_marque_pas_chez_a_meme_compte_pose_en_sudo(self):
        self.ligne_b.sudo().account_id = self.account
        ouvertes, fake = self._hotes(self._etoiler)
        self.assertEqual(ouvertes, [])
        self.assertEqual(fake.stored, [])
        self.assertTrue(self.ligne_b.is_flagged, "l'étoile reste dans Odoo")

    def test_traite_apres_la_tentative_ouvre_la_boite_de_b(self):
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id}))
        ouvertes, fake = self._hotes(self._traiter)
        self.assertEqual(set(ouvertes), {"imap.b.invalid"})
        self.assertEqual(fake.copied, [("501", "Archives/2026")])

    def test_etoile_apres_la_tentative_ouvre_la_boite_de_b(self):
        self.refuse(lambda: self.en_b().browse(self.ligne_b.id).write(
            {"account_id": self.account.id}))
        ouvertes, fake = self._hotes(self._etoiler)
        self.assertEqual(ouvertes, ["imap.b.invalid"])
        self.assertEqual(fake.stored, [("INBOX", "501", "+FLAGS")])


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestParLaVraieRequete(HttpCase):
    """Sans simuler ``request`` : JSON-RPC du client web et XML-RPC externe."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="a_essai", groups="base.group_user")
        cls.b = new_test_user(cls.env, login="b_essai", groups="base.group_user")
        Compte = cls.env["bf.email.account"]
        cls.compte_a = Compte.create({
            "name": "A", "user_id": cls.a.id, "host": "imap.a.invalid",
            "port": 993, "login": "a@test.invalid", "password": "x"})
        cls.compte_b = Compte.create({
            "name": "B", "user_id": cls.b.id, "host": "imap.b.invalid",
            "port": 993, "login": "b@test.invalid", "password": "x"})
        cls.compte_b2 = Compte.create({
            "name": "B2", "user_id": cls.b.id, "host": "imap.b2.invalid",
            "port": 993, "login": "b2@test.invalid", "password": "x"})
        cls.cle_b = cls.env["res.users.apikeys"].with_user(cls.b).sudo()._generate(
            None, "essai essai", None)
        cls.ligne_b = cls.env["bf.email"].create({
            "subject": "Ligne de B", "direction": "in", "source": "imap",
            "user_id": cls.b.id, "account_id": cls.compte_b.id,
            "message_id_header": MID, "date": "2026-12-28 15:00:00"})

    def _json(self, compte):
        """L'appel du client web ; rend la réponse entière (le texte du refus
        est dans ``error.data.message``, que `make_jsonrpc_request` jette)."""
        self.authenticate("b_essai", "b_essai")
        reponse = self.url_open(
            "/web/dataset/call_kw/bf.email/write",
            data=json.dumps({"id": 0, "jsonrpc": "2.0", "method": "call", "params": {
                "model": "bf.email", "method": "write",
                "args": [[self.ligne_b.id], {"account_id": compte.id}],
                "kwargs": {}}}).encode(),
            headers={"Content-Type": "application/json"})
        reponse.raise_for_status()
        return reponse.json()

    def _xml(self, compte):
        objet = xmlrpc.client.ServerProxy(
            f"{self.base_url()}/xmlrpc/2/object")
        return objet.execute_kw(get_db_name(), self.b.id, self.cle_b, "bf.email",
                                "write", [[self.ligne_b.id], {"account_id": compte.id}])

    def test_json_rpc_refuse_le_compte_de_a(self):
        erreur = self._json(self.compte_a).get("error")
        self.assertTrue(erreur, "le client web a écrit le compte de A")
        self.assertEqual(erreur["data"]["name"], "odoo.exceptions.AccessError")
        self.assertRegex(erreur["data"]["message"], REFUS)
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.account_id, self.compte_b)

    def test_json_rpc_accepte_la_boite_de_b(self):
        self.assertIs(self._json(self.compte_b2).get("result"), True)
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.account_id, self.compte_b2)

    def test_xml_rpc_refuse_le_compte_de_a(self):
        with self.assertRaises(xmlrpc.client.Fault) as e:
            self._xml(self.compte_a)
        self.assertEqual(e.exception.faultCode, 4, e.exception.faultString)
        self.assertRegex(e.exception.faultString, REFUS)
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.account_id, self.compte_b)

    def test_xml_rpc_accepte_la_boite_de_b(self):
        self.assertTrue(self._xml(self.compte_b2))
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.account_id, self.compte_b2)


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestLigneConfiee(CompteCase):
    """« Confier à » : la ligne passe à A et garde le compte de B. Elle
    se traite dans Odoo, rien ne part dans la boîte de B."""

    def setUp(self):
        super().setUp()
        self.ligne_b.sudo().write({
            "user_id": self.owner.id,
            "message_id_header": "<confiee-essai@exterieur.invalid>"})
        self.en_a = self.env["bf.email"].with_user(self.owner).browse(self.ligne_b.id)
        self.ouvertes = []
        self.fake = FakeImapEtoiles(inbox={"501": "<confiee-essai@exterieur.invalid>"})

        def ouvrir(host, *args, **kwargs):
            self.ouvertes.append(host)
            return self.fake
        motif = patch(f"{IMAP}.open_connection", side_effect=ouvrir)
        motif.start()
        self.addCleanup(motif.stop)

    def test_traite_par_le_bouton_reste_dans_odoo(self):
        # Avant : AccessError (A ne lit pas le compte de B).
        self.en_a.action_archive()
        self.assertTrue(self.ligne_b.sudo().is_handled)
        self.assertEqual(self.ouvertes, [])

    def test_traite_differe_reste_dans_odoo(self):
        self.en_a.with_context(bf_email_defer_writeback=True).action_archive()
        self.ligne_b.sudo().imap_writeback_pending = True
        self.env["bf.email"]._cron_imap_writeback_pending()
        self.assertEqual(self.ouvertes, [])
        self.assertFalse(self.ligne_b.sudo().imap_writeback_pending)

    def test_etoile_reste_dans_odoo(self):
        self.en_a.action_flag()
        self.assertTrue(self.ligne_b.sudo().is_flagged)
        self.assertFalse(self.ligne_b.sudo().imap_flag_pending)
        self.ligne_b.sudo().imap_flag_pending = True  # attente forgée
        self.env["bf.email"]._cron_imap_flag_writeback()
        self.assertEqual(self.ouvertes, [])
        self.assertFalse(self.ligne_b.sudo().imap_flag_pending, "l'attente tombe")

    def test_remise_en_boite_et_rangement_force_restent_dans_odoo(self):
        self.ligne_b.sudo()._imap_writeback_restore()
        self.ligne_b.sudo()._imap_writeback_move("Archives", account=self.compte_b)
        self.assertEqual(self.ouvertes, [])

    def test_annuler_reste_dans_odoo(self):
        # « Traité » passait, l'annuler levait (compte de B illisible).
        self.en_a.action_archive()
        self.ligne_b.sudo().imap_in_inbox = False
        # Une autre requête : cache vide (le compte lu en sudo par « Traité »
        # y resterait, et Odoo ne revérifie pas les droits d'une valeur en cache).
        self.env.invalidate_all()
        self.en_a.action_unhandle()
        self.assertFalse(self.ligne_b.sudo().is_handled)
        self.assertEqual(self.ouvertes, [])

    def test_regle_et_pourriel_restent_dans_odoo(self):
        # Chemin des règles « déplacer vers » et du pourriel : sans compte forcé.
        self.ligne_b.sudo()._imap_writeback_move("Clients/{YYYY}")
        self.ligne_b.sudo()._imap_writeback_move("Junk", create_missing=False)
        self.assertEqual(self.ouvertes, [])

    def test_les_en_tetes_se_cherchent_dans_les_boites_de_a(self):
        self.assertEqual(self.ligne_b.sudo()._bf_comptes_de_la_ligne(), self.account)

    def test_temoin_la_ligne_de_b_agit_dans_la_boite_de_b(self):
        self.ligne_b.sudo().write({"user_id": self.stranger.id})
        self.ligne_b.sudo()._imap_writeback_move("Archives", account=self.compte_b)
        self.ligne_b.sudo()._imap_writeback_restore()
        self.ligne_b.sudo()._imap_writeback_move("Clients/{YYYY}")
        self.assertEqual(self.ouvertes, ["imap.b.invalid"] * 3)
        self.assertEqual(self.ligne_b.sudo()._bf_comptes_de_la_ligne(), self.compte_b)
