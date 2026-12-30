"""Les gardes de bf.email tiennent sans requête HTTP.

Odoo 18 sert XML-RPC et ``/jsonrpc`` SANS requête sur la pile
(`borrow_request` dans `odoo.http.dispatch_rpc`). Les gardes du message
qu'on ne lit pas et du propriétaire (lien de dossier) se bornaient à
`request` : un script externe muni de la clé API d'un usager passait. Elles
jugent maintenant tout appel, sauf le superutilisateur et les chemins internes
(crons), marqués par une variable de contexte Python que nul appel RPC ne pose.

Chaque refus a son témoin positif ; la marque est éprouvée sur le vrai
`ir.cron._callback`. Données inventées.
"""
import xmlrpc.client
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, get_db_name, new_test_user, tagged

from ..models.chemin_interne import chemin_interne, est_interne

SECRET = "SECRET-essai-note-privee"
GROUPES = "base.group_user,project.group_project_user"


def _monde(cls):
    cls.a = new_test_user(cls.env, login="xa_essai", groups=GROUPES)
    cls.b = new_test_user(cls.env, login="xb_essai", groups=GROUPES)
    cls.projet_a = cls.env["project.project"].create({
        "name": "Privé A essai", "privacy_visibility": "followers",
        "message_partner_ids": [(6, 0, cls.a.partner_id.ids)]})
    cls.tache_a = cls.env["project.task"].create(
        {"name": "Tâche A essai", "project_id": cls.projet_a.id})
    cls.projet_b = cls.env["project.project"].create({
        "name": "Privé B essai", "privacy_visibility": "followers",
        "message_partner_ids": [(6, 0, cls.b.partner_id.ids)]})
    cls.tache_b = cls.env["project.task"].create(
        {"name": "Tâche B essai", "project_id": cls.projet_b.id})
    cls.note_a = cls.tache_a.with_user(cls.a).message_post(
        body=SECRET, message_type="comment", subtype_xmlid="mail.mt_note")
    cls.note_b = cls.tache_b.with_user(cls.b).message_post(
        body="note de B", message_type="comment", subtype_xmlid="mail.mt_note")
    cls.ligne_b = cls.env["bf.email"].create({
        "subject": "Ligne de B essai", "direction": "in", "user_id": cls.b.id,
        "date": "2026-12-28 15:00:00",
        "message_id_header": "<ligne-b-essai@exterieur.invalid>"})


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestGardesParXmlRpc(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _monde(cls)
        cls.cle_b = cls.env["res.users.apikeys"].with_user(cls.b).sudo()._generate(
            None, "essai essai", None)

    def _b(self, methode, *args):
        objet = xmlrpc.client.ServerProxy(f"{self.base_url()}/xmlrpc/2/object")
        return objet.execute_kw(get_db_name(), self.b.id, self.cle_b, "bf.email",
                                methode, list(args))

    def _refus(self, methode, *args, motif=None):
        with self.assertRaises(xmlrpc.client.Fault) as e:
            self._b(methode, *args)
        # 4 = AccessError ; 3 serait un refus d'authentification, qui ne dit
        # rien de la garde.
        self.assertEqual(e.exception.faultCode, 4, e.exception.faultString)
        if motif:
            self.assertRegex(e.exception.faultString, motif)
        return e.exception

    # ── Le message qu'on ne lit pas ──

    def test_b_ne_rattache_pas_la_note_privee_de_a(self):
        faute = self._refus("create", {
            "subject": "x", "direction": "in", "date": "2026-12-28 15:00:00",
            "mail_message_id": self.note_a.id})
        self.assertNotIn(SECRET, faute.faultString)
        self.assertFalse(self.env["bf.email"].sudo().search(
            [("mail_message_id", "=", self.note_a.id)]))

    def test_b_ne_la_rattache_pas_a_sa_ligne_existante(self):
        self._refus("write", [self.ligne_b.id], {"mail_message_id": self.note_a.id})
        self.ligne_b.invalidate_recordset()
        self.assertFalse(self.ligne_b.mail_message_id)

    def test_b_rattache_sa_propre_note(self):
        rid = self._b("create", {
            "subject": "x", "direction": "in", "date": "2026-12-28 15:00:00",
            "mail_message_id": self.note_b.id})
        self.assertEqual(self.env["bf.email"].browse(rid).mail_message_id, self.note_b)

    # ── Le propriétaire et le dossier ──

    def test_b_ne_donne_pas_sa_ligne_a_a(self):
        self._refus("write", [self.ligne_b.id], {"user_id": self.a.id},
                    motif=r"does not change owner|ne change pas de propriétaire")
        self.ligne_b.invalidate_recordset()
        self.assertEqual(self.ligne_b.user_id, self.b)

    def test_b_ne_lie_pas_sa_ligne_a_la_tache_privee_de_a(self):
        self._refus("write", [self.ligne_b.id],
                    {"res_model": "project.task", "res_id": self.tache_a.id})
        self.ligne_b.invalidate_recordset()
        self.assertFalse(self.ligne_b.res_model)

    def test_b_lie_sa_ligne_a_sa_propre_tache(self):
        self.assertTrue(self._b("write", [self.ligne_b.id], {
            "res_model": "project.task", "res_id": self.tache_b.id}))
        self.ligne_b.invalidate_recordset()
        self.assertEqual((self.ligne_b.res_model, self.ligne_b.res_id),
                         ("project.task", self.tache_b.id))


@tagged("post_install", "-at_install", "compte_proprietaire")
class TestCheminInterne(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _monde(cls)

    def _lier_a_la_tache_de_a(self):
        self.env["bf.email"].with_user(self.b).browse(self.ligne_b.id).write(
            {"res_model": "project.task", "res_id": self.tache_a.id})

    def test_hors_chemin_interne_le_lien_est_refuse(self):
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self._lier_a_la_tache_de_a()

    def test_un_cron_garde_le_geste(self):
        # La projection crée la ligne au nom du destinataire, qui n'écrit pas
        # forcément sur la fiche : sous la marque, rien ne change pour elle.
        with chemin_interne():
            self._lier_a_la_tache_de_a()
        self.assertEqual(self.ligne_b.res_id, self.tache_a.id)

    def test_un_cron_ne_rattache_pas_un_compte_d_autrui(self):
        compte_a = self.env["bf.email.account"].create({
            "name": "A", "user_id": self.a.id, "host": "imap.a.invalid",
            "port": 993, "login": "a@test.invalid", "password": "x"})
        with chemin_interne(), self.assertRaises(AccessError), \
                self.env.cr.savepoint():
            self.env["bf.email"].with_user(self.b).browse(self.ligne_b.id).write(
                {"account_id": compte_a.id})

    def test_la_marque_ne_survit_pas_au_bloc(self):
        with chemin_interne():
            self.assertTrue(est_interne())
        self.assertFalse(est_interne())
        with self.assertRaises(RuntimeError):
            with chemin_interne():
                raise RuntimeError("panne au milieu d'un cron")
        self.assertFalse(est_interne())

    def test_le_contexte_odoo_ne_pose_pas_la_marque(self):
        # Ce que tout appelant RPC choisit ne compte pas.
        env = self.env(context=dict(self.env.context, bf_email_chemin_interne=True))
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            env["bf.email"].with_user(self.b).browse(self.ligne_b.id).write(
                {"res_model": "project.task", "res_id": self.tache_a.id})

    def test_le_vrai_callback_de_cron_pose_la_marque(self):
        vus = []
        Modele = type(self.env["bf.email"])
        cron = self.env["ir.cron"].create({
            "name": "Sonde essai", "model_id": self.env.ref(
                "bf_email_management.model_bf_email").id,
            "state": "code", "code": "model._cron_imap_flag_writeback()",
            "interval_number": 1, "interval_type": "days", "active": False})
        with patch.object(Modele, "_cron_imap_flag_writeback",
                          lambda self_: vus.append(est_interne()), create=False):
            cron._callback(cron.name, cron.ir_actions_server_id.id)
            # « Exécuter manuellement » porte une requête : jamais marqué.
            cron.method_direct_trigger()
        self.assertEqual(vus, [True, False])
        self.assertFalse(est_interne())

    # ── Une création en sudo pour l'usager ──

    def _empoisonne(self):
        """B pose LUI-MÊME ses défauts personnels (`ir.default`, permis à tout
        interne pour lui). Ils jouent sous son uid, en `sudo` aussi : Odoo 18
        retire les `default_*` du CONTEXTE en passant en superutilisateur
        (`clean_context`), pas ceux d'`ir.default`."""
        Defaut = self.env["ir.default"].with_user(self.b)
        Defaut.set("bf.email", "mail_message_id", self.note_a.id, user_id=True)
        Defaut.set("bf.email", "res_model", "project.task", user_id=True)
        Defaut.set("bf.email", "res_id", self.tache_a.id, user_id=True)
        return self.env["bf.email"].with_user(self.b)

    def test_temoin_les_defauts_jouaient(self):
        for modele in (self._empoisonne(), self._empoisonne().sudo()):
            defauts = modele.default_get(["mail_message_id", "res_model", "res_id"])
            self.assertEqual(defauts.get("mail_message_id"), self.note_a.id)
            self.assertEqual(defauts.get("res_id"), self.tache_a.id)

    def test_une_creation_ignore_les_defauts_de_b(self):
        for n, modele in enumerate((self._empoisonne(), self._empoisonne().sudo())):
            ligne = modele.create({
                "subject": "x", "direction": "in", "date": "2026-12-28 15:00:00",
                "message_id_header": "<defauts-%d-essai@exterieur.invalid>" % n})
            ligne = ligne.sudo()
            self.assertFalse(ligne.mail_message_id)
            self.assertFalse(ligne.res_model)
            self.assertFalse(ligne.res_id)
            self.assertEqual(ligne.user_id, self.b)
            self.assertNotIn(SECRET, ligne.body_html or "")

    def test_les_valeurs_donnees_restent(self):
        ligne = self._empoisonne().sudo().create({
            "subject": "x", "direction": "in", "date": "2026-12-28 15:00:00",
            "res_model": "project.task", "res_id": self.tache_b.id})
        self.assertEqual((ligne.res_model, ligne.res_id),
                         ("project.task", self.tache_b.id))
