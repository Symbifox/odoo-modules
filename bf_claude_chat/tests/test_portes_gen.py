"""Les portes de Gen.

Ce que ces essais protègent :

* une porte sans tuile ni action, ou une tuile qui survit à sa porte ;
* une porte vue, ouverte ou appliquée par quelqu'un que ses groupes excluent,
  y compris par une conversation qui la porte encore ;
* des consignes de porte qui ne partiraient pas au pont, partiraient après
  celles des usagers, ou feraient dépasser le plafond du bloc ;
* une présentation de porte qui s'ajouterait à la personnalité de l'instance
  au lieu de la remplacer (deux noms pour Gen) ;
* une entrée par la porte qui sèmerait une conversation à chaque visite, ou
  qui titrerait la conversation par la routine de départ ;
* une appli installée qui porterait l'icône de Gen au lieu de celle de la porte.

Le pont n'est jamais appelé : le fil d'exécution est remplacé.
"""

import base64
import io
import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import HttpCase, tagged
from odoo.tools import file_open

from ..controllers import turns
from ..controllers.main import _attach_identity, _attach_steering
from ..models.claude_chat_door import DOOR_INSTRUCTIONS_MAX_CHARS
from ..models.claude_chat_instruction import STEERING_MAX_CHARS

ROUTINE = "Lis la carte du corpus la plus récente et dis la date du miroir."


def _png():
    with file_open("bf_claude_chat/static/description/icon.png", "rb") as icon:
        return base64.b64encode(icon.read())


@tagged("post_install", "-at_install")
class TestPortesGen(HttpCase):

    def setUp(self):
        super().setUp()
        interne = self.env.ref("base.group_user")
        self.groupe = self.env["res.groups"].create({"name": "Banc porte (groupe)"})
        self.user = self.env["res.users"].create({
            "name": "Banc porte", "login": "banc_porte",
            "password": "banc_porte",
            "groups_id": [(6, 0, (interne | self.groupe).ids)]})
        self.exclu = self.env["res.users"].create({
            "name": "Banc porte exclu", "login": "banc_porte_exclu",
            "password": "banc_porte_exclu",
            "groups_id": [(6, 0, interne.ids)]})
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_claude_chat.enabled", "True")
        ICP.set_param("bf_claude_chat.personality", "Tu t'appelles Gen.")
        # Une base copiée porte ses propres consignes partagées : sans elles, le
        # bloc composé ne contient que ce que l'essai pose.
        self.env["claude.chat.instruction"].sudo().search([]).action_archive()
        self.door = self.env["claude.chat.door"].create({
            "name": "Gen Ventes essai",
            "presentation": "Par cette porte, tu t'appelles Gen Ventes.",
            "instructions": "Parle des ventes.\n\n  Pas de processus ni de gabarits.  ",
            "startup_prompt": ROUTINE,
            "group_ids": [(6, 0, self.groupe.ids)],
        })

    # ------------------------------------------------------------------
    # La tuile et l'action
    # ------------------------------------------------------------------
    def test_la_porte_fabrique_sa_tuile_et_son_action(self):
        door = self.door
        self.assertEqual(door.action_id.tag, "claude_chat")
        self.assertEqual(door.action_id.params, {"door_id": door.id})
        self.assertEqual(door.menu_id.name, door.name)
        self.assertFalse(door.menu_id.parent_id, "une tuile, donc un menu racine")
        self.assertEqual(door.menu_id.action, door.action_id)
        self.assertEqual(door.menu_id.groups_id,
                         self.groupe | self.env.ref("base.group_system"))
        self.assertTrue(door.menu_id.web_icon_data, "l'icône de Gen sans image")
        self.assertFalse(self.env["ir.model.data"].search([
            ("model", "=", "ir.ui.menu"), ("res_id", "=", door.menu_id.id)]),
            "un xmlid dans l'espace du module serait effacé au prochain -u")

    def test_la_tuile_suit_la_porte(self):
        door, menu, action = self.door, self.door.menu_id, self.door.action_id
        door.write({"name": "Gen Ventes renommée", "image_1920": _png()})
        self.assertEqual((menu.name, action.name), ("Gen Ventes renommée",) * 2)
        door.action_archive()
        self.assertFalse(menu.with_context(active_test=False).active)
        door.action_unarchive()
        self.assertTrue(menu.active)
        door.unlink()
        self.assertFalse(menu.exists())
        self.assertFalse(action.exists())

    def test_les_textes_sont_plafonnes(self):
        with self.assertRaises(ValidationError):
            self.door.instructions = "x" * (DOOR_INSTRUCTIONS_MAX_CHARS + 1)

    # ------------------------------------------------------------------
    # Qui y a droit
    # ------------------------------------------------------------------
    def test_la_porte_ne_se_voit_que_par_ses_groupes(self):
        Door = self.env["claude.chat.door"]
        self.assertEqual(Door.with_user(self.user)._visible(self.door.id), self.door)
        self.assertFalse(Door.with_user(self.exclu)._visible(self.door.id))
        self.assertFalse(Door.with_user(self.user)._visible("pas un id"))
        self.door.group_ids = False
        self.assertFalse(Door.with_user(self.exclu)._visible(self.door.id),
                         "sans groupe : fermée (un groupe supprimé ne l'ouvre pas à tous)")
        self.assertFalse(Door.with_user(self.user)._visible(self.door.id))
        admin = self.env.ref("base.user_admin")
        self.assertEqual(Door.with_user(admin)._visible(self.door.id), self.door)
        self.assertEqual(self.door.menu_id.groups_id, self.env.ref("base.group_system"),
                         "la tuile d'une porte sans groupe : les administrateurs seuls")
        self.door.group_ids = self.groupe
        self.door.action_archive()
        self.assertFalse(Door.with_user(self.user)._visible(self.door.id))

    def test_une_conversation_ne_porte_pas_la_porte_chez_un_exclu(self):
        session = self.env["claude.chat.session"].create({
            "name": "Forcée", "user_id": self.exclu.id, "door_id": self.door.id})
        Door = self.env["claude.chat.door"].with_user(self.exclu)
        self.assertFalse(Door._door_of(session.with_user(self.exclu)))

    # ------------------------------------------------------------------
    # Ce qui part au pont
    # ------------------------------------------------------------------
    def test_les_consignes_de_la_porte_passent_en_tete(self):
        self.env["claude.chat.instruction"].create({
            "name": "Usager", "body": "Réponds en trois puces.",
            "user_id": self.user.id})
        door = self.door.with_user(self.user)
        payload = {}
        _attach_steering(self.env(user=self.user), payload, None, door)
        lignes = payload["context"]["steering"].split("\n")
        self.assertIn("« Gen Ventes essai »", lignes[0])
        self.assertEqual(lignes[1:3], ["Parle des ventes.", "Pas de processus ni de gabarits."])
        self.assertEqual(lignes[-1], "- Réponds en trois puces.")

    def test_les_consignes_des_usagers_se_rangent_dans_ce_qui_reste(self):
        self.door.instructions = "\n".join(["d" * 190] * 10)
        for rang in range(30):
            self.env["claude.chat.instruction"].create({
                "name": "U%d" % rang, "body": "u%02d " % rang + "u" * 150,
                "user_id": self.user.id, "sequence": rang})
        payload = {}
        _attach_steering(self.env(user=self.user), payload, None,
                         self.door.with_user(self.user))
        bloc = payload["context"]["steering"]
        self.assertLessEqual(len(bloc), STEERING_MAX_CHARS)
        lignes = bloc.split("\n")
        self.assertEqual(lignes[1:11], ["d" * 190] * 10, "la porte entière, d'abord")
        self.assertTrue(lignes[-1].startswith("- u"), "coupé sur une consigne entière")
        self.assertIn("- u00 ", bloc)

    def test_sans_porte_le_bloc_ne_change_pas(self):
        self.env["claude.chat.instruction"].create({
            "name": "Usager", "body": "Réponds en trois puces.", "user_id": self.user.id})
        payload = {}
        _attach_steering(self.env(user=self.user), payload, None)
        self.assertEqual(payload["context"]["steering"], "- Réponds en trois puces.")

    def test_la_presentation_remplace_la_personnalite(self):
        payload = {}
        _attach_identity(self.env, payload, self.door)
        self.assertEqual(payload["context"]["identity"],
                         "Par cette porte, tu t'appelles Gen Ventes.")
        self.door.presentation = False
        payload = {}
        _attach_identity(self.env, payload, self.door)
        self.assertEqual(payload["context"]["identity"], "Tu t'appelles Gen.")

    # ------------------------------------------------------------------
    # L'entrée par la porte
    # ------------------------------------------------------------------
    def _entrer(self, pont=True, door=None):
        Pont = type(self.env["bf.ai.bridge"])
        with patch.object(turns, "start_runner") as fil, \
                patch.object(Pont, "available", return_value=pont):
            reponse = self.make_jsonrpc_request(
                "/claude-chat/door-open", {"door_id": (door or self.door).id})
        return reponse, fil

    def _sessions(self, user=None):
        return self.env["claude.chat.session"].with_context(active_test=False).search([
            ("user_id", "=", (user or self.user).id), ("door_id", "=", self.door.id)])

    def test_entrer_lance_la_routine_avec_les_consignes_de_la_porte(self):
        self.authenticate(self.user.login, self.user.login)
        reponse, fil = self._entrer()
        session = self._sessions()
        self.assertEqual(len(session), 1)
        self.assertEqual(reponse["session_id"], session.id)
        self.assertEqual(session.name, self.door.name)
        question = session.message_ids.filtered(lambda m: m.role == "user")
        self.assertEqual((question.content, question.internal), (ROUTINE, True))
        tour = session.message_ids.filtered(lambda m: m.role == "assistant")
        self.assertEqual(reponse["turn_id"], tour.id)
        charge = json.loads(tour.sudo().turn_payload)
        self.assertEqual(charge["context"]["identity"],
                         "Par cette porte, tu t'appelles Gen Ventes.")
        self.assertIn("Pas de processus ni de gabarits.", charge["context"]["steering"])
        fil.assert_called_once()
        self.assertFalse(fil.call_args.kwargs["session_was_new"],
                         "la routine ne titre pas la conversation")

    def _entrer_neuf(self):
        Pont = type(self.env["bf.ai.bridge"])
        with patch.object(turns, "start_runner") as fil, \
                patch.object(Pont, "available", return_value=True):
            reponse = self.make_jsonrpc_request(
                "/claude-chat/door-open", {"door_id": self.door.id, "new": True})
        return reponse, fil

    def test_revenir_sans_avoir_rien_demande_rouvre_la_meme(self):
        self.authenticate(self.user.login, self.user.login)
        premiere, _fil = self._entrer()
        for entree in (self._entrer, self._entrer_neuf):
            reponse, fil = entree()
            self.assertEqual(reponse, {"session_id": premiere["session_id"], "reused": True})
            fil.assert_not_called()
        self.assertEqual(len(self._sessions()), 1)

    def test_revenir_par_la_porte_rouvre_la_conversation_en_cours(self):
        """Le fil d'Ariane ou la tuile ne relancent pas la routine."""
        self.authenticate(self.user.login, self.user.login)
        premiere, _fil = self._entrer()
        session = self._sessions()
        self.env["claude.chat.message"].create({
            "session_id": session.id, "role": "user", "content": "Une vraie question"})
        reponse, fil = self._entrer()
        self.assertEqual(reponse, {"session_id": premiere["session_id"], "reused": True})
        fil.assert_not_called()
        neuve, fil = self._entrer_neuf()
        self.assertNotEqual(neuve["session_id"], premiere["session_id"])
        fil.assert_called_once()

    def test_une_ouverture_utilisee_ou_vieille_n_est_pas_reprise(self):
        self.authenticate(self.user.login, self.user.login)
        premiere, _fil = self._entrer()
        session = self._sessions()
        self.env["claude.chat.message"].create({
            "session_id": session.id, "role": "user", "content": "Une vraie question"})
        deuxieme, _fil = self._entrer_neuf()
        self.assertNotEqual(deuxieme["session_id"], premiere["session_id"])
        il_y_a_13_h = fields.Datetime.now() - timedelta(hours=13)
        self.env.cr.execute(
            "UPDATE claude_chat_session SET create_date = %s, last_activity = %s"
            " WHERE id IN %s",
            (il_y_a_13_h, il_y_a_13_h, (premiere["session_id"], deuxieme["session_id"])))
        self.env.invalidate_all()
        troisieme, _fil = self._entrer()
        self.assertNotIn(troisieme["session_id"],
                         (premiere["session_id"], deuxieme["session_id"]))

    def test_entrer_sans_droit_ou_sans_pont(self):
        self.authenticate(self.exclu.login, self.exclu.login)
        reponse, fil = self._entrer()
        self.assertEqual(reponse, {"error": "not_found"})
        self.authenticate(self.user.login, self.user.login)
        reponse, fil = self._entrer(pont=False)
        self.assertEqual(reponse, {"error": "unavailable"})
        fil.assert_not_called()
        self.assertFalse(self._sessions())

    def test_l_icone_d_une_image_vectorielle_retombe_sur_gen(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
        self.door.write({"image_1920": base64.b64encode(svg)})
        reponse = self.url_open("/bf_claude_chat/door_icon/%d/192.png" % self.door.id)
        self.assertEqual(reponse.status_code, 200)
        self.assertTrue(reponse.content.startswith(b"\x89PNG"))

    def test_sans_routine_rien_ne_se_cree(self):
        self.door.startup_prompt = "   "
        self.authenticate(self.user.login, self.user.login)
        reponse, _fil = self._entrer()
        self.assertEqual(reponse, {"session_id": False})
        self.assertFalse(self._sessions())

    def test_la_premiere_vraie_question_titre_la_conversation(self):
        session = self.env["claude.chat.session"].create({
            "name": self.door.name, "user_id": self.user.id, "door_id": self.door.id})
        self.env["claude.chat.message"].create({
            "session_id": session.id, "role": "user", "content": ROUTINE, "internal": True})
        self.assertTrue(session._door_take_first_question())
        self.assertEqual(session.name, "New Chat")
        self.env["claude.chat.message"].create({
            "session_id": session.id, "role": "user", "content": "Question"})
        session.name = "Titrée"
        self.assertFalse(session._door_take_first_question())
        self.assertEqual(session.name, "Titrée")
        nommee = self.env["claude.chat.session"].create({
            "name": "À la main", "name_manual": True, "user_id": self.user.id,
            "door_id": self.door.id})
        self.assertFalse(nommee._door_take_first_question())
        sans_porte = self.env["claude.chat.session"].create({
            "name": "Sans porte", "user_id": self.user.id})
        self.assertFalse(sans_porte._door_take_first_question())

    def test_la_liste_de_la_porte_ne_montre_que_ses_conversations(self):
        Session = self.env["claude.chat.session"]
        dedans = Session.create({"name": "Dedans", "user_id": self.user.id,
                                 "door_id": self.door.id})
        dehors = Session.create({"name": "Dehors", "user_id": self.user.id})
        self.authenticate(self.user.login, self.user.login)
        reponse = self.make_jsonrpc_request(
            "/claude-chat/sessions", {"door_id": self.door.id})
        self.assertEqual([s["id"] for s in reponse["sessions"]], [dedans.id])
        self.assertEqual(reponse["door"]["name"], self.door.name)
        self.assertTrue(reponse["door"]["has_startup"])
        self.assertIn("app_id=bf_claude_chat_door_%d" % self.door.id,
                      reponse["door"]["install_url"])
        tout = self.make_jsonrpc_request("/claude-chat/sessions", {})
        self.assertEqual({dedans.id, dehors.id} - {s["id"] for s in tout["sessions"]}, set())
        self.assertFalse(tout["door"])
        self.authenticate(self.exclu.login, self.exclu.login)
        refus = self.make_jsonrpc_request(
            "/claude-chat/sessions", {"door_id": self.door.id})
        self.assertEqual((refus["sessions"], refus["door"]), ([], False))

    def test_une_conversation_neuve_ne_prend_qu_une_porte_permise(self):
        self.authenticate(self.exclu.login, self.exclu.login)
        with patch.object(turns, "start_runner"):
            reponse = self.url_open(
                "/claude-chat/stream",
                data=json.dumps({"message": "Bonjour", "door_id": self.door.id}),
                headers={"X-Claude-Stream": "1", "Content-Type": "application/json"})
        self.assertIn("Porte introuvable", reponse.text)
        self.assertFalse(self._sessions(self.exclu))

    # ------------------------------------------------------------------
    # L'appli installable
    # ------------------------------------------------------------------
    def test_l_appli_de_la_porte_porte_son_image(self):
        self.door.image_1920 = _png()
        app_id = "bf_claude_chat_door_%d" % self.door.id
        reponse = self.url_open(
            "/web/manifest.scoped_app_manifest?app_id=%s&path=/scoped_app/action-%d"
            "&app_name=Gen" % (app_id, self.door.action_id.id))
        icones = reponse.json()["icons"]
        self.assertEqual([i["src"] for i in icones], [
            "/bf_claude_chat/door_icon/%d/192.png" % self.door.id,
            "/bf_claude_chat/door_icon/%d/512.png" % self.door.id])
        image = self.url_open(icones[1]["src"])
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.headers["Content-Type"], "image/png")
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(image.content)).size, (512, 512))
        self.assertEqual(self.url_open(
            "/bf_claude_chat/door_icon/%d/64.png" % self.door.id).status_code, 404)
        self.door.action_archive()
        self.assertEqual(self.url_open(icones[0]["src"]).status_code, 404)
        autre = self.url_open(
            "/web/manifest.scoped_app_manifest?app_id=bf_claude_chat&path=/scoped_app/x")
        self.assertNotIn("door_icon", autre.text, "une autre appli garde ses icônes")
