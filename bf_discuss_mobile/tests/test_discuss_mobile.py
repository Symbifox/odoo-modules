"""Ces essais éprouvent ce qui casse, pas ce qui marche déjà.

Chaque essai porte une valeur qui ferait passer une implémentation naïve : la
conversation de deux AUTRES collègues, une pièce déposée ailleurs, un membre en
sourdine, un collègue au portail, un téléphone trop ancien, un envoi rejoué.
"""

import json
import uuid
from datetime import timedelta
from unittest.mock import patch

from markupsafe import Markup

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bf_discuss_mobile.models.discuss_channel import GROUPE_MAX, PIECE_EN_ATTENTE
from odoo.addons.bf_discuss_mobile.models.push_queue import (
    VERSION_MOBILE_CANAUX,
    VERSION_MOBILE_DISCUSS,
    version_tuple,
)
from odoo.addons.bf_email_management.tests.test_webpush import subscription


def _usager(env, login, name, share=False, tz=None):
    groupe = "base.group_portal" if share else "base.group_user"
    return env["res.users"].create({
        "name": name,
        "login": login,
        "email": "%s@example.org" % login,
        "tz": tz or "America/Toronto",
        "groups_id": [(6, 0, [env.ref(groupe).id])],
    })


@tagged("post_install", "-at_install", "bf_discuss_mobile")
class TestDiscussMobile(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = _usager(cls.env, "essai.discuss.alice", "Essai Alice")
        cls.bruno = _usager(cls.env, "essai.discuss.bruno", "Essai Bruno", tz="Pacific/Auckland")
        cls.chloe = _usager(cls.env, "essai.discuss.chloe", "Essai Chloé")
        cls.portail = _usager(cls.env, "essai.discuss.portail", "Essai Portail", share=True)
        cls.Channel = cls.env["discuss.channel"]
        # Ramenés dans l'environnement de l'essai : un enregistrement rendu par
        # `with_user(alice)` garde les droits d'Alice pour toute la suite.
        cls.chat_ab = cls.Channel.with_user(cls.alice).channel_get(
            partners_to=cls.bruno.partner_id.ids).with_env(cls.env)
        cls.chat_bc = cls.Channel.with_user(cls.bruno).channel_get(
            partners_to=cls.chloe.partner_id.ids).with_env(cls.env)

    def _as(self, user):
        return self.Channel.with_user(user)

    # ------------------------------------------------------------------
    # Portée
    # ------------------------------------------------------------------

    def test_la_conversation_de_deux_autres_est_fermee(self):
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_messages(self.chat_bc.id)
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_post(self.chat_bc.id, body="intrus")

    def _canal(self, nom="Essai canal", membres=None):
        canal = self.Channel.create({"name": nom, "channel_type": "channel"})
        # `create` inscrit l'usager de l'essai : le canal n'est qu'à ses membres choisis.
        canal.channel_member_ids.unlink()
        canal.add_members(partner_ids=(membres or self.alice).partner_id.ids)
        return canal

    def test_un_canal_ne_s_ouvre_qu_a_ses_membres(self):
        """#essai : un canal est servi à ses MEMBRES ; à un autre, la même erreur
        qu'une conversation de deux autres."""
        canal = self._canal()
        self.assertTrue(self._as(self.alice)._bf_mobile_messages(canal.id)["ok"])
        with self.assertRaises(AccessError):
            self._as(self.chloe)._bf_mobile_messages(canal.id)
        with self.assertRaises(AccessError):
            self._as(self.chloe)._bf_mobile_post(canal.id, body="intrus")

    def test_la_liste_montre_les_canaux_a_l_app_qui_les_demande(self):
        canal = self._canal()
        ids = [c["id"] for c in self._as(self.alice)._bf_mobile_conversations()["conversations"]]
        self.assertNotIn(canal.id, ids, "une app d'avant 3.38 ne sait pas les montrer")
        ids = [c["id"] for c in self._as(self.alice)._bf_mobile_conversations(canaux=True)["conversations"]]
        self.assertIn(canal.id, ids)

    def test_un_fil_de_canal_n_est_pas_servi(self):
        canal = self._canal(membres=self.alice | self.bruno)
        fil = canal.with_user(self.alice)._create_sub_channel(name="Fil essai").with_env(self.env)
        self.assertTrue(fil.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id))
        # Bruno au fil, réglé « tout » : sans la garde, il sonnerait.
        fil.add_members(partner_ids=self.bruno.partner_id.ids)
        fil.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id).custom_notifications = "all"
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_messages(fil.id)
        ids = [c["id"] for c in self._as(self.alice)._bf_mobile_conversations(canaux=True)["conversations"]]
        self.assertNotIn(fil.id, ids)
        self.assertEqual(fil._bf_mobile_push_plan(self._message(fil, self.alice)), [])

    def test_la_carte_d_un_canal_ne_porte_ni_membres_ni_vus(self):
        canal = self._canal(membres=self.alice | self.bruno | self.chloe)
        self._message(canal, self.bruno, partner_ids=self.alice.partner_id.ids)
        carte = self._as(self.alice)._bf_mobile_messages(canal.id)["conversation"]
        self.assertEqual(carte["type"], "channel")
        self.assertEqual(carte["name"], "Essai canal")
        self.assertEqual(carte["members"], [])
        self.assertEqual(carte["seen"], {})
        self.assertEqual(carte["member_count"], 3)
        self.assertEqual(carte["notify"], "mentions", "le défaut d'Odoo pour un canal")
        self.assertFalse(carte["muted"])
        self.assertEqual(carte["mentions"], 1)
        self.assertEqual(carte["unread"], 1)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        membre._set_last_seen_message(canal.message_ids[:1], notify=False)
        carte = self._as(self.alice)._bf_mobile_messages(canal.id)["conversation"]
        self.assertEqual(carte["mentions"], 0, "une mention lue ne compte plus")

    def test_la_carte_d_un_tete_a_tete_garde_membres_et_vus(self):
        carte = self._as(self.alice)._bf_mobile_messages(self.chat_ab.id)["conversation"]
        self.assertEqual(len(carte["members"]), 2)
        self.assertEqual(carte["notify"], "all")
        self.assertEqual(carte["mentions"], 0)

    def test_ce_qui_est_en_sourdine_descend_sous_le_reste(self):
        # Le tête-à-tête est plus ANCIEN d'un jour : à la même seconde, le tri
        # stable le laissait devant sans rien prouver.
        self.chat_ab.last_interest_dt = fields.Datetime.now() - timedelta(days=1)
        veille = self._canal("Essai veille")
        membre = veille.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        membre.mute_until_dt = fields.Datetime.now() + timedelta(days=3650)
        self._message(veille, self.bruno.with_env(self.env), body="plus récent")
        cartes = self._as(self.alice)._bf_mobile_conversations(canaux=True)["conversations"]
        ids = [c["id"] for c in cartes]
        self.assertLess(ids.index(self.chat_ab.id), ids.index(veille.id),
                        "le canal en sourdine, même plus récent, vient après")
        self.assertTrue(cartes[-1]["muted"])

    def test_un_canal_archive_n_est_plus_servi(self):
        """Odoo garde les membres d'un canal archivé ; Mobile ne doit plus le servir."""
        canal = self._canal(membres=self.alice | self.bruno)
        msg = self._message(canal, self.bruno)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        # Réglée « tout » et lue : sans l'archivage, un effacement partirait.
        membre.custom_notifications = "all"
        membre.sudo().write({"seen_message_id": msg.id})
        canal.active = False
        self.assertTrue(membre.exists(), "le membre reste : c'est tout le piège")
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_messages(canal.id)
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_post(canal.id, body="encore là?")
        ids = [c["id"] for c in self._as(self.alice)._bf_mobile_conversations(canaux=True)["conversations"]]
        self.assertNotIn(canal.id, ids)
        self.assertEqual(canal._bf_mobile_push_plan(self._message(canal, self.bruno, partner_ids=self.alice.partner_id.ids)), [])
        self.assertEqual(membre._bf_mobile_clear_plan(0), [])

    def test_un_canal_reserve_a_un_groupe_quitte_se_ferme(self):
        """Retirer quelqu'un du groupe autorisé ne le désinscrit pas : la règle tranche."""
        groupe = self.env["res.groups"].create({"name": "Essai direction"})
        canal = self.Channel.create({"name": "Essai direction", "channel_type": "channel",
                                     "group_public_id": groupe.id})
        canal.channel_member_ids.unlink()
        canal.add_members(partner_ids=(self.alice | self.bruno).partner_id.ids)
        self.alice.groups_id = [(4, groupe.id)]
        self.assertTrue(canal.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id))
        self.assertTrue(self._as(self.alice)._bf_mobile_messages(canal.id)["ok"])
        with self.assertRaises(AccessError):
            self._as(self.bruno)._bf_mobile_messages(canal.id)
        ids = [c["id"] for c in self._as(self.bruno)._bf_mobile_conversations(canaux=True)["conversations"]]
        self.assertNotIn(canal.id, ids)
        plan = canal._bf_mobile_push_plan(self._message(canal, self.alice, partner_ids=self.bruno.partner_id.ids))
        self.assertEqual(plan, [])
        membre_b = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id)
        membre_b._set_last_seen_message(canal.message_ids[:1], notify=False)
        self.assertEqual(membre_b._bf_mobile_clear_plan(0), [])
        # Une mention au téléphone ne lui envoie pas le message par courriel non plus.
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@Essai Bruno tu vois?")["message"]
        self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids)

    def test_une_mention_ecrite_au_telephone_fait_sonner(self):
        canal = self._canal(membres=self.alice | self.bruno | self.chloe)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@essai bruno, tu regardes?")["message"]
        message = self.env["mail.message"].browse(msg["id"])
        self.assertEqual(message.partner_ids, self.bruno.partner_id)
        plan = canal._bf_mobile_push_plan(message)
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id})
        # « @Essai » désigne trois membres : personne ; un nom qui continue : personne.
        for texte in ("@Essai tout le monde", "@Essai Brunoxyz", "courriel essai@bruno.org",
                      "écris à x@essai bruno", "équipe team@everyone.com"):
            msg = self._as(self.alice)._bf_mobile_post(canal.id, body=texte)["message"]
            self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids, texte)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@everyone réunion à 14 h")["message"]
        self.assertEqual(self.env["mail.message"].browse(msg["id"]).partner_ids,
                         (self.alice | self.bruno | self.chloe).partner_id)

    def test_un_prenom_unique_suffit(self):
        dora = _usager(self.env, "essai.discuss.dora", "Dora Lapointe")
        canal = self._canal(membres=self.alice | dora)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="Merci @dora!")["message"]
        self.assertEqual(self.env["mail.message"].browse(msg["id"]).partner_ids, dora.partner_id)
        self.assertEqual(canal._bf_mobile_push_plan(self.env["mail.message"].browse(msg["id"]))[0][0], dora.id)

    def test_un_courriel_ne_nomme_pas_un_prenom_unique(self):
        dora = _usager(self.env, "essai.discuss.dora2", "Dora Lapointe")
        canal = self._canal(membres=self.alice | dora)
        for texte in ("écris à info@dora.ca", "x.@dora", "a+@dora"):
            msg = self._as(self.alice)._bf_mobile_post(canal.id, body=texte)["message"]
            self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids, texte)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="(@dora) merci")["message"]
        self.assertEqual(self.env["mail.message"].browse(msg["id"]).partner_ids, dora.partner_id)

    def test_un_prenom_porte_par_un_collegue_hors_du_canal_ne_nomme_personne(self):
        z1 = _usager(self.env, "essai.discuss.z1", "Zéphyrine Verval")
        _usager(self.env, "essai.discuss.z2", "Zéphyrine Gagnon")
        canal = self._canal(membres=self.alice | z1)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@Zéphyrine tu viens?")["message"]
        self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@zephyrine  verval tu viens?")["message"]
        self.assertEqual(self.env["mail.message"].browse(msg["id"]).partner_ids, z1.partner_id,
                         "accents, casse et espaces ne comptent pas")

    def test_un_invite_ne_se_nomme_pas_meme_au_prenom(self):
        hortense = _usager(self.env, "essai.discuss.hortense", "Hortense Verval")
        invitee = self.env["res.partner"].create({"name": "Hortense Gagnon", "email": "hg@example.org"})
        canal = self._canal(membres=self.alice | hortense)
        canal.add_members(partner_ids=invitee.ids)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@Hortense et @Hortense Gagnon")["message"]
        self.assertEqual(self.env["mail.message"].browse(msg["id"]).partner_ids, hortense.partner_id)

    def test_everyone_ne_vaut_rien_en_tete_a_tete(self):
        msg = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="@everyone")["message"]
        self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids)

    def test_un_canal_en_mentions_lu_au_bureau_n_efface_que_s_il_m_a_nomme(self):
        canal = self._canal(membres=self.alice | self.bruno)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        msg = self._message(canal, self.bruno)
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(membre._bf_mobile_clear_plan(0), [], "rien n'a sonné")
        avant = membre.seen_message_id.id
        msg = self._message(canal, self.bruno, partner_ids=self.alice.partner_id.ids)
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(len(membre._bf_mobile_clear_plan(avant)), 1)

    def test_ne_pas_deranger_n_empeche_pas_d_effacer(self):
        canal = self._canal(membres=self.alice | self.bruno)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        membre.custom_notifications = "all"
        self.env["res.users.settings"]._find_or_create_for_user(self.alice).mute_until_dt = (
            fields.Datetime.now() + timedelta(hours=1))
        msg = self._message(canal, self.bruno)
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(len(membre._bf_mobile_clear_plan(0)), 1, "ce qui a sonné avant doit s'effacer")

    def test_un_groupe_en_sourdine_efface_encore(self):
        groupe = self.Channel.with_user(self.alice).create_group(
            partners_to=(self.bruno.partner_id | self.chloe.partner_id).ids, name="G3").with_env(self.env)
        membre = groupe.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        msg = self._message(groupe, self.bruno)
        membre.custom_notifications = "no_notif"
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(len(membre._bf_mobile_clear_plan(0)), 1, "l'avis reçu avant la sourdine part")

    def test_un_non_membre_ne_se_mentionne_pas(self):
        canal = self._canal(membres=self.alice | self.bruno)
        msg = self._as(self.alice)._bf_mobile_post(canal.id, body="@Essai Chloé tu vois?")["message"]
        self.assertFalse(self.env["mail.message"].browse(msg["id"]).partner_ids)

    def test_un_canal_en_sourdine_lu_au_bureau_ne_reveille_pas(self):
        canal = self._canal(membres=self.alice | self.bruno)
        msg = self._message(canal, self.bruno)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        membre.custom_notifications = "no_notif"
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(membre._bf_mobile_clear_plan(0), [])

    def test_un_titre_de_canal_sans_auteur_ne_se_coupe_pas_au_mauvais_endroit(self):
        canal = self._canal("Flux · News", membres=self.alice | self.bruno)
        canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id).custom_notifications = "all"
        msg = canal.message_post(body=Markup("<p>x</p>"), message_type="comment",
                                 subtype_xmlid="mail.mt_comment", author_id=False, email_from="robot@example.org")
        plan = canal._bf_mobile_push_plan(msg)
        titres = [p["title"] for _u, p in plan]
        self.assertTrue(titres and all(t == "Flux · News · —" for t in titres), titres)

    def test_les_mentions_ne_se_comptent_que_la_ou_elles_sonnent(self):
        canal = self._canal(membres=self.alice | self.bruno)
        self._message(canal, self.bruno, partner_ids=self.alice.partner_id.ids)
        canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id).custom_notifications = "all"
        carte = self._as(self.alice)._bf_mobile_messages(canal.id)["conversation"]
        self.assertEqual((carte["notify"], carte["mentions"]), ("all", 0))

    def test_identifiant_absurde_refuse_proprement(self):
        with self.assertRaises(UserError):
            self._as(self.alice)._bf_mobile_messages("abc")

    # ------------------------------------------------------------------
    # Liste et fil
    # ------------------------------------------------------------------

    def test_liste_titre_et_non_lus_vus_par_chacun(self):
        self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="Bonjour Bruno")
        carte_b = next(c for c in self._as(self.bruno)._bf_mobile_conversations()["conversations"]
                       if c["id"] == self.chat_ab.id)
        self.assertEqual(carte_b["name"], "Essai Alice", "Le tête-à-tête porte le nom de l'AUTRE.")
        self.assertEqual(carte_b["unread"], 1)
        self.assertEqual(carte_b["last_message"]["preview"], "Bonjour Bruno")
        carte_a = next(c for c in self._as(self.alice)._bf_mobile_conversations()["conversations"]
                       if c["id"] == self.chat_ab.id)
        self.assertEqual(carte_a["name"], "Essai Bruno")
        self.assertEqual(carte_a["unread"], 0, "Écrire, c'est avoir lu jusque-là.")
        fuseaux = {m["name"]: m["tz"] for m in carte_a["members"]}
        self.assertEqual(fuseaux["Essai Bruno"], "Pacific/Auckland")

    def test_pagination_du_plus_recent_avec_reste(self):
        for i in range(5):
            self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="m%d" % i)
        page = self._as(self.bruno)._bf_mobile_messages(self.chat_ab.id, limit=2)
        self.assertEqual([m["text"] for m in page["messages"]], ["m4", "m3"])
        self.assertTrue(page["has_more"])
        suite = self._as(self.bruno)._bf_mobile_messages(
            self.chat_ab.id, before=page["messages"][-1]["id"], limit=10)
        self.assertEqual([m["text"] for m in suite["messages"]], ["m2", "m1", "m0"])
        self.assertFalse(suite["has_more"])

    def test_le_texte_est_echappe_pas_interprete(self):
        res = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="<b>gras</b> & co")
        self.assertIn("&lt;b&gt;", res["message"]["body_html"])
        self.assertEqual(res["message"]["text"], "<b>gras</b> & co")

    def test_vu_par_avance_quand_bruno_lit(self):
        msg = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="Lu?")["message"]
        self._as(self.bruno)._bf_mobile_mark_read(self.chat_ab.id)
        carte = self._as(self.alice)._bf_mobile_messages(self.chat_ab.id)["conversation"]
        self.assertEqual(carte["seen"][str(self.bruno.partner_id.id)], msg["id"])

    # ------------------------------------------------------------------
    # Envoi
    # ------------------------------------------------------------------

    def test_message_vide_refuse(self):
        with self.assertRaises(UserError):
            self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="   ")

    def test_l_auteur_est_la_personne_pas_le_superutilisateur(self):
        res = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="c'est moi")
        message = self.env["mail.message"].browse(res["message"]["id"])
        self.assertEqual(message.author_id, self.alice.partner_id)
        self.assertEqual(message.message_type, "comment")
        self.assertTrue(res["message"]["mine"])

    def test_citation_d_une_autre_conversation_refusee(self):
        ailleurs = self._as(self.bruno)._bf_mobile_post(self.chat_bc.id, body="privé")["message"]
        with self.assertRaises(UserError):
            self._as(self.bruno)._bf_mobile_post(self.chat_ab.id, body="re", parent_id=ailleurs["id"])

    def test_piece_deposee_ailleurs_refusee(self):
        piece = self._as(self.bruno)._bf_mobile_upload(
            self.chat_bc.id, "secret.txt", b"secret")["attachment"]
        with self.assertRaises(AccessError):
            self._as(self.bruno)._bf_mobile_post(
                self.chat_ab.id, body="tiens", attachment_ids=[piece["id"]])

    def test_piece_d_une_autre_personne_refusee(self):
        piece = self._as(self.bruno)._bf_mobile_upload(
            self.chat_ab.id, "a-bruno.txt", b"x")["attachment"]
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_post(
                self.chat_ab.id, body="je prends", attachment_ids=[piece["id"]])

    def test_piece_inexistante_refusee(self):
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_post(
                self.chat_ab.id, body="x", attachment_ids=[999999999])

    def test_piece_seule_envoyee_et_telechargeable_par_le_membre(self):
        piece = self._as(self.alice)._bf_mobile_upload(
            self.chat_ab.id, "photo.jpg", b"\xff\xd8\xff", "image/jpeg")["attachment"]
        msg = self._as(self.alice)._bf_mobile_post(
            self.chat_ab.id, attachment_ids=[piece["id"]])["message"]
        self.assertEqual([a["id"] for a in msg["attachments"]], [piece["id"]])
        trouvee = self._as(self.bruno)._bf_mobile_attachment(msg["id"], piece["id"])
        self.assertEqual(trouvee.raw, b"\xff\xd8\xff")
        with self.assertRaises(AccessError):
            self._as(self.chloe)._bf_mobile_attachment(msg["id"], piece["id"])

    def test_piece_nommee_hors_du_message_refusee(self):
        autre = self.env["ir.attachment"].create({
            "name": "fiche.pdf", "raw": b"%PDF", "res_model": "res.partner",
            "res_id": self.alice.partner_id.id})
        msg = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="x")["message"]
        with self.assertRaises(AccessError):
            self._as(self.bruno)._bf_mobile_attachment(msg["id"], autre.id)

    def test_reaction_ajoutee_puis_retiree(self):
        msg = self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="👍?")["message"]
        res = self._as(self.bruno)._bf_mobile_react(msg["id"], "👍")
        self.assertEqual(res["message"]["reactions"], [{"content": "👍", "count": 1, "mine": True}])
        vu_par_alice = self._as(self.alice)._bf_mobile_messages(self.chat_ab.id)["messages"][0]
        self.assertEqual(vu_par_alice["reactions"][0]["mine"], False)
        res = self._as(self.bruno)._bf_mobile_react(msg["id"], "👍", "remove")
        self.assertEqual(res["message"]["reactions"], [])
        with self.assertRaises(AccessError):
            self._as(self.chloe)._bf_mobile_react(msg["id"], "👍")

    # ------------------------------------------------------------------
    # Collègues et nouvelles conversations
    # ------------------------------------------------------------------

    def test_collegues_sans_portail_ni_soi(self):
        noms = [c["name"] for c in self._as(self.alice)._bf_mobile_colleagues("Essai")["colleagues"]]
        self.assertIn("Essai Bruno", noms)
        self.assertNotIn("Essai Portail", noms)
        self.assertNotIn("Essai Alice", noms)

    def test_tete_a_tete_retrouve_le_meme(self):
        a = self._as(self.alice)._bf_mobile_open_chat(self.bruno.id)["conversation"]
        self.assertEqual(a["id"], self.chat_ab.id)

    def test_tete_a_tete_avec_le_portail_refuse(self):
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_open_chat(self.portail.id)

    def test_tete_a_tete_avec_un_archive_refuse(self):
        parti = _usager(self.env, "essai.discuss.parti", "Essai Parti")
        parti.active = False
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_open_chat(parti.id)

    def test_groupe_ampute_refuse_en_entier(self):
        avant = self.Channel.search_count([("channel_type", "=", "group")])
        with self.assertRaises(AccessError):
            self._as(self.alice)._bf_mobile_create_group(
                [self.bruno.id, self.portail.id], name="Mélange")
        self.assertEqual(self.Channel.search_count([("channel_type", "=", "group")]), avant)

    def test_groupe_cree_et_nomme(self):
        carte = self._as(self.alice)._bf_mobile_create_group(
            [self.bruno.id, self.chloe.id], name="Équipe")["conversation"]
        self.assertEqual(carte["type"], "group")
        self.assertEqual(carte["name"], "Équipe")
        self.assertEqual(len(carte["members"]), 3)
        self._as(self.chloe)._bf_mobile_messages(carte["id"])

    # ------------------------------------------------------------------
    # Poussée
    # ------------------------------------------------------------------

    def _message(self, channel, author, body="Salut", partner_ids=None):
        return channel.with_user(author).message_post(
            body=Markup("<p>%s</p>") % body, message_type="comment",
            subtype_xmlid="mail.mt_comment", partner_ids=partner_ids or [])

    def test_plan_exclut_l_auteur(self):
        msg = self._message(self.chat_ab, self.alice)
        plan = self.chat_ab._bf_mobile_push_plan(msg)
        self.assertEqual([uid for uid, _p in plan], [self.bruno.id])
        payload = plan[0][1]
        self.assertEqual(payload["type"], "discuss")
        self.assertEqual(payload["title"], "Essai Alice")
        self.assertEqual(payload["body"], "Salut")

    def test_plan_respecte_la_sourdine_de_la_conversation(self):
        membre = self.chat_ab.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id)
        membre.mute_until_dt = fields.Datetime.now() + timedelta(hours=1)
        self.assertEqual(self.chat_ab._bf_mobile_push_plan(self._message(self.chat_ab, self.alice)), [])
        membre.mute_until_dt = fields.Datetime.now() - timedelta(hours=1)
        self.assertEqual(len(self.chat_ab._bf_mobile_push_plan(self._message(self.chat_ab, self.alice))), 1)

    def test_plan_respecte_la_sourdine_generale(self):
        reglages = self.env["res.users.settings"]._find_or_create_for_user(self.bruno)
        reglages.mute_until_dt = fields.Datetime.now() + timedelta(hours=1)
        self.assertEqual(self.chat_ab._bf_mobile_push_plan(self._message(self.chat_ab, self.alice)), [])

    def test_plan_mentions_seulement(self):
        groupe = self.Channel.with_user(self.alice).create_group(
            partners_to=(self.bruno.partner_id | self.chloe.partner_id).ids, name="G").with_env(self.env)
        membre = groupe.channel_member_ids.filtered(lambda m: m.partner_id == self.chloe.partner_id)
        membre.custom_notifications = "mentions"
        plan = groupe._bf_mobile_push_plan(self._message(groupe, self.alice))
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id})
        plan = groupe._bf_mobile_push_plan(
            self._message(groupe, self.alice, partner_ids=self.chloe.partner_id.ids))
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id, self.chloe.id})
        titres = {p["title"] for _u, p in plan}
        self.assertEqual(titres, {"G · Essai Alice"})

    def test_plan_d_un_canal_mentions_seulement_par_defaut(self):
        canal = self._canal(membres=self.alice | self.bruno | self.chloe)
        self.assertEqual(canal._bf_mobile_push_plan(self._message(canal, self.alice)), [],
                         "rien de réglé : un canal ne sonne que sur mention")
        plan = canal._bf_mobile_push_plan(self._message(canal, self.alice, partner_ids=self.chloe.partner_id.ids))
        self.assertEqual({uid for uid, _p in plan}, {self.chloe.id})
        self.assertEqual(plan[0][1]["channel_type"], "channel")
        self.assertEqual(plan[0][1]["title"], "Essai canal · Essai Alice")

    def test_everyone_fait_sonner_tout_le_canal(self):
        canal = self._canal(membres=self.alice | self.bruno | self.chloe)
        msg = canal.with_user(self.alice).message_post(
            body=Markup("<p>@everyone réunion</p>"), message_type="comment",
            subtype_xmlid="mail.mt_comment", partner_ids=[], special_mentions=["everyone"])
        plan = canal._bf_mobile_push_plan(msg)
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id, self.chloe.id})

    def test_plan_d_un_canal_suit_le_reglage_du_membre_puis_de_l_usager(self):
        canal = self._canal(membres=self.alice | self.bruno | self.chloe)
        self.env["res.users.settings"]._find_or_create_for_user(self.bruno).channel_notifications = "all"
        membre_c = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.chloe.partner_id)
        membre_c.custom_notifications = "all"
        plan = canal._bf_mobile_push_plan(self._message(canal, self.alice))
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id, self.chloe.id})
        membre_b = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id)
        membre_b.custom_notifications = "no_notif"
        plan = canal._bf_mobile_push_plan(self._message(canal, self.alice, partner_ids=self.bruno.partner_id.ids))
        self.assertEqual({uid for uid, _p in plan}, {self.chloe.id},
                         "« Rien » au membre l'emporte, même sur une mention")

    def test_plan_ignore_un_membre_portail(self):
        groupe = self.Channel.with_user(self.alice).create_group(
            partners_to=(self.bruno.partner_id | self.portail.partner_id).ids, name="G2").with_env(self.env)
        plan = groupe._bf_mobile_push_plan(self._message(groupe, self.alice))
        self.assertEqual({uid for uid, _p in plan}, {self.bruno.id})

    def _appareil(self, user, version, cles=True):
        device = self.env["bf.email.mobile.device"]._issue(user.id, name="Essai %s" % version)
        vals = {
            "push_endpoint": "https://ntfy.example.org/up%s" % uuid.uuid4().hex,
            "app_version": version,
        }
        if cles:
            _prive, p256dh, auth = subscription()
            vals.update(push_p256dh=p256dh, push_auth=auth)
        device.sudo().write(vals)
        return device

    def _file(self, user=None):
        File = self.env["bf.discuss.mobile.push"].sudo()
        return File.search([("user_id", "=", user.id)]) if user else File.search([])

    def test_appareils_aptes_version_et_cles(self):
        neuf = self._appareil(self.bruno, ".".join(map(str, VERSION_MOBILE_DISCUSS)))
        court = self._appareil(self.bruno, "%d.%d" % VERSION_MOBILE_DISCUSS[:2])
        ancien = self._appareil(self.bruno, "3.10.0")
        sans_cle = self._appareil(self.bruno, "9.0.0", cles=False)
        aptes = self.env["bf.discuss.mobile.push"]._appareils(self.bruno)
        self.assertIn(neuf, aptes)
        self.assertIn(court, aptes, "« 3.11 » vaut 3.11.0.")
        self.assertNotIn(ancien, aptes)
        self.assertNotIn(sans_cle, aptes, "Sans clé, l'aperçu partirait EN CLAIR par ntfy.")
        self.assertEqual(version_tuple("3.11"), (3, 11, 0))

    def test_un_avis_de_canal_ne_va_qu_aux_telephones_qui_savent_l_ouvrir(self):
        ancien = self._appareil(self.bruno, "3.37.0")
        neuf = self._appareil(self.bruno, ".".join(map(str, VERSION_MOBILE_CANAUX)))
        File = self.env["bf.discuss.mobile.push"]
        self.assertEqual(File._appareils(self.bruno, VERSION_MOBILE_CANAUX), neuf)
        File._enfiler([(self.bruno.id, {"type": "discuss", "channel_type": "channel", "channel_id": 1})])
        ligne = self._file(self.bruno)
        self.assertEqual(json.loads(ligne.device_ids), neuf.ids)
        File._enfiler([(self.bruno.id, {"type": "discuss", "channel_type": "chat", "channel_id": 1})])
        self.assertEqual(sorted(json.loads(self._file(self.bruno)[-1].device_ids)), sorted((ancien | neuf).ids))
        # Revérifié à l'envoi : un téléphone revenu à une version ancienne ne reçoit rien.
        neuf.sudo().app_version = "3.37.0"
        envoyes = []
        with patch.object(type(self.env["bf.email.unifiedpush"]), "_envoyer_a",
                          lambda s, appareils, payload: envoyes.append((appareils.ids, payload["channel_type"]))):
            File._cron_envoyer()
        self.assertEqual([t for _ids, t in envoyes], ["chat"], "l'avis du canal ne part plus")
        self.assertEqual(set(envoyes[0][0]), set((ancien | neuf).ids))

    def test_l_effacement_d_un_canal_dit_son_type(self):
        canal = self._canal(membres=self.alice | self.bruno)
        msg = self._message(canal, self.bruno, partner_ids=self.alice.partner_id.ids)
        membre = canal.channel_member_ids.filtered(lambda m: m.partner_id == self.alice.partner_id)
        membre._set_last_seen_message(msg, notify=False)
        plan = membre._bf_mobile_clear_plan(0)
        self.assertEqual(plan[0][1]["channel_type"], "channel")

    def test_l_interrupteur_courriel_ne_coupe_pas_les_discussions(self):
        """Un locataire qui a coupé la poussée des courriels garde celle des collègues."""
        self._appareil(self.bruno, "3.11.0")
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_email.push_enabled", "0")
        self.assertFalse(self.env["bf.email.unifiedpush"]._devices(self.bruno))
        self.assertEqual(len(self.env["bf.discuss.mobile.push"]._appareils(self.bruno)), 1)
        self._message(self.chat_ab, self.alice)
        self.assertTrue(self._file(self.bruno))

    def test_l_interrupteur_des_discussions_coupe(self):
        self._appareil(self.bruno, "3.11.0")
        self.env["ir.config_parameter"].sudo().set_param("bf_discuss_mobile.push_enabled", "0")
        self.assertFalse(self.env["bf.discuss.mobile.push"]._appareils(self.bruno))
        self._message(self.chat_ab, self.alice)
        self.assertFalse(self._file(self.bruno))

    def test_un_vrai_message_met_en_file_seulement_qui_a_un_telephone(self):
        """Par le vrai chemin : `message_post` → `_notify_thread` → la file."""
        self._appareil(self.bruno, "3.11.0")
        avant = len(self._file())
        self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="Tu es là?")
        lignes = self._file(self.bruno)
        self.assertEqual(len(lignes), 1)
        self.assertEqual(json.loads(lignes.payload)["type"], "discuss")
        self.assertEqual(len(self._file()) - avant, 1,
                         "Alice n'a pas de téléphone : aucune ligne pour elle.")

    def test_un_second_passage_de_notify_thread_ne_resonne_pas(self):
        """🔴 Notifications différées (mail_post_defer) : `_notify_thread`
        repasse 30 s plus tard pour le même message. Une seule poussée."""
        self._appareil(self.bruno, "3.11.0")
        msg = self._message(self.chat_ab, self.alice)
        self.chat_ab._notify_thread(msg)
        self.chat_ab._notify_thread(msg)
        self.assertEqual(len(self._file(self.bruno)), 1)

    def test_personne_sans_telephone_zero_ecriture(self):
        self._message(self.chat_ab, self.alice)
        self.assertFalse(self._file())

    def test_un_message_annule_n_a_jamais_sonne(self):
        self._appareil(self.bruno, "3.11.0")
        try:
            with self.env.cr.savepoint():
                self._message(self.chat_ab, self.alice)
                self.assertTrue(self._file(self.bruno))
                raise RuntimeError("annulation")
        except RuntimeError:
            pass
        self.env["bf.discuss.mobile.push"].invalidate_model()
        self.assertFalse(self._file(self.bruno))

    def test_la_tache_envoie_aux_appareils_et_vide_la_file(self):
        neuf = self._appareil(self.bruno, "3.11.0")
        self._message(self.chat_ab, self.alice)
        appels = []

        def faux(this, appareils, payload):
            appels.append((appareils, payload))
            return len(appareils)

        with patch.object(type(self.env["bf.email.unifiedpush"]), "_envoyer_a", faux):
            self.env["bf.discuss.mobile.push"]._cron_envoyer()
        self.assertEqual(len(appels), 1)
        self.assertEqual(appels[0][0], neuf)
        self.assertEqual(appels[0][1]["type"], "discuss")
        self.assertFalse(self._file())

    def test_un_telephone_qui_perd_ses_cles_apres_la_file_ne_recoit_rien(self):
        """🔴 La file est revérifiée À L'ENVOI, sinon l'aperçu part en clair."""
        tel = self._appareil(self.bruno, "3.11.0")
        self._message(self.chat_ab, self.alice)
        tel.sudo().write({"push_p256dh": False, "push_auth": False})
        with patch.object(type(self.env["bf.email.unifiedpush"]), "_envoyer_a") as envoi:
            self.env["bf.discuss.mobile.push"]._cron_envoyer()
        envoi.assert_not_called()
        self.assertFalse(self._file())

    def test_le_menage_autonome_retire_le_perime(self):
        """Sans la tâche (copie neutralisée) : l'autovacuum vide quand même la file."""
        self._appareil(self.bruno, "3.11.0")
        self._message(self.chat_ab, self.alice)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_discuss_mobile_push SET create_date = now() at time zone 'utc' - interval '1 hour'")
        self.env["bf.discuss.mobile.push"].invalidate_model()
        self.env["bf.discuss.mobile.push"]._gc_file()
        self.assertFalse(self._file())

    def test_la_tache_retire_le_perime_sans_l_envoyer(self):
        self._appareil(self.bruno, "3.11.0")
        self._message(self.chat_ab, self.alice)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_discuss_mobile_push SET create_date = now() at time zone 'utc' - interval '1 hour'")
        self.env["bf.discuss.mobile.push"].invalidate_model()
        with patch.object(type(self.env["bf.email.unifiedpush"]), "_envoyer_a") as envoi:
            self.env["bf.discuss.mobile.push"]._cron_envoyer()
        envoi.assert_not_called()
        self.assertFalse(self._file())

    def test_lu_au_bureau_efface_le_telephone(self):
        """Par le vrai chemin : `_mark_as_read` → `_set_last_seen_message` → la file."""
        self._appareil(self.bruno, "3.11.0")
        msg = self._message(self.chat_ab, self.alice)
        self._file().unlink()
        membre = self.chat_ab.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id)
        membre.with_user(self.bruno)._mark_as_read(msg.id)
        payloads = [json.loads(ligne.payload) for ligne in self._file(self.bruno)]
        self.assertEqual(payloads, [{"type": "discuss_clear", "channel_id": self.chat_ab.id,
                                     "channel_type": "chat", "message_id": msg.id}])

    def test_son_propre_message_n_efface_rien(self):
        self._appareil(self.alice, "3.11.0")
        self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="à moi")
        self.assertFalse(self._file(self.alice),
                         "Écrire avance le vu de l'auteur : aucun effacement ne doit partir.")

    def test_lu_ailleurs_seulement_si_le_vu_avance(self):
        msg = self._message(self.chat_ab, self.alice)
        membre = self.chat_ab.channel_member_ids.filtered(lambda m: m.partner_id == self.bruno.partner_id)
        membre._set_last_seen_message(msg, notify=False)
        self.assertEqual(membre._bf_mobile_clear_plan(msg.id), [])

    def test_groupe_trop_grand_refuse(self):
        # 🔴 AccessError HÉRITE de UserError : sans le type exact, le refus
        # « collègue inconnu » ferait passer l'essai sans plafond.
        collegues = [_usager(self.env, "essai.discuss.g%d" % i, "Essai G%d" % i).id
                     for i in range(GROUPE_MAX + 1)]
        with self.assertRaises(UserError) as cm:
            self._as(self.alice)._bf_mobile_create_group(collegues)
        self.assertIs(type(cm.exception), UserError)

    def test_piece_non_numerique_refusee_proprement(self):
        with self.assertRaises(UserError):
            self._as(self.alice)._bf_mobile_post(self.chat_ab.id, body="x", attachment_ids=["abc"])

    def test_menage_des_pieces_jamais_envoyees(self):
        oubliee = self._as(self.alice)._bf_mobile_upload(self.chat_ab.id, "oubli.txt", b"o")["attachment"]
        envoyee = self._as(self.alice)._bf_mobile_upload(self.chat_ab.id, "envoi.txt", b"e")["attachment"]
        self._as(self.alice)._bf_mobile_post(self.chat_ab.id, attachment_ids=[envoyee["id"]])
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_attachment SET create_date = now() at time zone 'utc' - interval '2 days' "
            "WHERE id IN %s", ((oubliee["id"], envoyee["id"]),))
        self.env["ir.attachment"].invalidate_model()
        self.env["discuss.channel"]._gc_bf_mobile_uploads()
        restantes = self.env["ir.attachment"].browse([oubliee["id"], envoyee["id"]]).exists()
        self.assertEqual(restantes.ids, [envoyee["id"]])
        self.assertNotEqual(restantes.description, PIECE_EN_ATTENTE)

    def test_svg_depose_n_est_pas_servi_comme_image(self):
        piece = self._as(self.alice)._bf_mobile_upload(
            self.chat_ab.id, "x.svg", b"<svg onload='alert(1)'/>", "image/svg+xml")["attachment"]
        self.assertNotIn("svg", piece["mimetype"])

    def test_types_annonces_a_l_app(self):
        types = self.env["bf.email.unifiedpush"]._webpush_types()
        self.assertIn("discuss", types)
        self.assertIn("discuss_clear", types)
        self.assertIn("mail", types, "Les types du socle doivent rester.")


@tagged("post_install", "-at_install", "bf_discuss_mobile")
class TestDiscussMobileHttp(HttpCase):
    """Ce que les essais du modèle ne voient pas : le jeton, les codes, le rejeu."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = _usager(cls.env, "essai.discuss.http.a", "Essai HTTP A")
        cls.bruno = _usager(cls.env, "essai.discuss.http.b", "Essai HTTP B")
        cls.chloe = _usager(cls.env, "essai.discuss.http.c", "Essai HTTP C")
        cls.portail = _usager(cls.env, "essai.discuss.http.p", "Essai HTTP P", share=True)
        cls.chat = cls.env["discuss.channel"].with_user(cls.alice).channel_get(
            partners_to=cls.bruno.partner_id.ids)
        cls.jeton_a = cls.env["bf.email.mobile.device"]._issue(cls.alice.id, name="A").device_token
        cls.jeton_c = cls.env["bf.email.mobile.device"]._issue(cls.chloe.id, name="C").device_token
        cls.jeton_p = cls.env["bf.email.mobile.device"]._issue(cls.portail.id, name="P").device_token

    def _get(self, chemin, jeton):
        return self.url_open("/bf_discuss/mobile/v1" + chemin, timeout=30,
                             headers={"Authorization": "Bearer %s" % jeton} if jeton else {})

    def _post(self, chemin, jeton, corps):
        import json
        return self.url_open("/bf_discuss/mobile/v1" + chemin, data=json.dumps(corps), timeout=30,
                             headers={"Authorization": "Bearer %s" % jeton,
                                      "Content-Type": "application/json"})

    def test_ping_public(self):
        r = self._get("/ping", None)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["module"], "bf_discuss_mobile")

    def test_sans_jeton_401(self):
        self.assertEqual(self._get("/conversations", None).status_code, 401)

    def test_portail_refuse(self):
        self.assertEqual(self._get("/conversations", self.jeton_p).status_code, 401)

    def test_intrus_403_sans_detail(self):
        r = self._get("/messages?channel_id=%d" % self.chat.id, self.jeton_c)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json(), {"error": "forbidden"})

    def test_envoi_rejoue_ne_double_pas(self):
        cle = str(uuid.uuid4())
        corps = {"channel_id": self.chat.id, "body": "une seule fois", "client_uuid": cle}
        r1 = self._post("/post", self.jeton_a, corps)
        self.assertEqual(r1.status_code, 200, r1.text)
        r2 = self._post("/post", self.jeton_a, corps)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertTrue(r2.json().get("replay"))
        self.assertEqual(r1.json()["message"]["id"], r2.json()["message"]["id"])
        n = self.env["mail.message"].search_count([
            ("model", "=", "discuss.channel"), ("res_id", "=", self.chat.id),
            ("body", "ilike", "une seule fois")])
        self.assertEqual(n, 1)
        recu = self.env["bf.discuss.mobile.receipt"].sudo().search([("client_uuid", "=", cle)])
        self.assertNotIn("une seule fois", recu.response,
                         "L'accusé ne garde que l'identifiant, pas le corps (Loi 25).")

    def test_televersement_par_un_non_membre_refuse(self):
        r = self.url_open(
            "/bf_discuss/mobile/v1/upload", timeout=30,
            data={"channel_id": str(self.chat.id)},
            files={"file": ("x.txt", b"x", "text/plain")},
            headers={"Authorization": "Bearer %s" % self.jeton_c})
        self.assertEqual(r.status_code, 403)

    def test_la_liste_par_http_montre_les_canaux_sur_demande(self):
        canal = self.env["discuss.channel"].create({"name": "Essai HTTP canal", "channel_type": "channel"})
        canal.channel_member_ids.unlink()
        canal.add_members(partner_ids=self.alice.partner_id.ids)
        ids = [c["id"] for c in self._get("/conversations", self.jeton_a).json()["conversations"]]
        self.assertNotIn(canal.id, ids)
        ids = [c["id"] for c in self._get("/conversations?canaux=1", self.jeton_a).json()["conversations"]]
        self.assertIn(canal.id, ids)
        self.assertTrue(self._get("/config", self.jeton_a).json()["features"]["channels"])

    def test_televersement_puis_envoi(self):
        r = self.url_open(
            "/bf_discuss/mobile/v1/upload", timeout=30,
            data={"channel_id": str(self.chat.id)},
            files={"file": ("note.txt", b"bonjour", "text/plain")},
            headers={"Authorization": "Bearer %s" % self.jeton_a})
        self.assertEqual(r.status_code, 200, r.text)
        piece = r.json()["attachment"]["id"]
        r = self._post("/post", self.jeton_a, {"channel_id": self.chat.id, "attachment_ids": [piece]})
        self.assertEqual(r.status_code, 200, r.text)
        msg = r.json()["message"]
        r = self._get("/attachment?message_id=%d&attachment_id=%d" % (msg["id"], piece), self.jeton_a)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"bonjour")
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        r = self._get("/attachment?message_id=%d&attachment_id=%d" % (msg["id"], piece), self.jeton_c)
        self.assertEqual(r.status_code, 403)

    def test_une_erreur_apres_l_envoi_n_ecrit_rien(self):
        """🔴 Sans point de sauvegarde, le 500 laissait le message écrit, sans accusé :
        l'app rejouait et le collègue le recevait deux fois."""
        Channel = type(self.env["discuss.channel"])
        with patch.object(Channel, "_bf_mobile_serialize", side_effect=RuntimeError("boum")):
            r = self._post("/post", self.jeton_a, {"channel_id": self.chat.id, "body": "fantôme",
                                                   "client_uuid": str(uuid.uuid4())})
        self.assertEqual(r.status_code, 500)
        n = self.env["mail.message"].search_count([
            ("model", "=", "discuss.channel"), ("res_id", "=", self.chat.id),
            ("body", "ilike", "fantôme")])
        self.assertEqual(n, 0)
