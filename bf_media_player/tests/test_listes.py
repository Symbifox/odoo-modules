"""Listes d'écoute et radio d'équipe."""

import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

SON = base64.b64encode(b"OggS" + b"\0" * 60)


@tagged("post_install", "-at_install")
class TestListes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.groupe = cls.env["res.groups"].create({"name": "Équipe musique (essai)"})
        cls.a = new_test_user(cls.env, login="liste_a", groups="base.group_user")
        cls.b = new_test_user(cls.env, login="liste_b", groups="base.group_user")
        cls.c = new_test_user(cls.env, login="liste_c", groups="base.group_user")
        cls.c.groups_id = [(4, cls.groupe.id)]
        cls.d = new_test_user(cls.env, login="liste_d", groups="base.group_user")
        Piece = cls.env["ir.attachment"]
        fiche = cls.env["res.partner"].create({"name": "Fiche des listes"})
        cls.commune = [Piece.create({"name": f"commune-{i}.ogg", "datas": SON, "mimetype": "audio/ogg",
                                     "res_model": "res.partner", "res_id": fiche.id}) for i in range(4)]
        cls.privee_a = Piece.with_user(cls.a).create({"name": "secret-de-a.ogg", "datas": SON,
                                                      "mimetype": "audio/ogg"})
        cls.privee_b = Piece.with_user(cls.b).create({"name": "secret-de-b.ogg", "datas": SON,
                                                      "mimetype": "audio/ogg"})

    @staticmethod
    def ref(piece):
        return {"source": "piece", "id": piece.id}

    def Liste(self, user):
        return self.env["bf.media.playlist"].with_user(user)

    def _liste_de_a(self, **vals):
        bilan = self.Liste(self.a).creer_depuis_file(
            [self.ref(self.commune[0]), self.ref(self.privee_a), self.ref(self.commune[1])], "Vendredi")
        liste = self.Liste(self.a).browse(bilan["id"])
        if vals:
            liste.write(vals)
        return liste

    # ------------------------------------------------------------------ création et partage

    def test_creer_depuis_la_file_ne_garde_que_ce_qu_on_peut_ecouter(self):
        bilan = self.Liste(self.a).creer_depuis_file([
            self.ref(self.commune[0]), dict(self.ref(self.commune[0]), bruit=1), self.ref(self.privee_b),
            {"source": "inconnue", "id": 1}, "pas une référence", self.ref(self.privee_a)], "  Ma liste  ")
        self.assertEqual((bilan["ajoutees"], bilan["refusees"]), (2, 4))
        liste = self.env["bf.media.playlist"].browse(bilan["id"])
        self.assertEqual(liste.name, "Ma liste")
        self.assertEqual(liste.owner_id, self.a)
        self.assertEqual(liste.item_ids.mapped("ref"), [self.ref(self.commune[0]), self.ref(self.privee_a)])
        self.assertEqual(liste.item_ids.mapped("proposer_id"), self.a)
        self.assertTrue(self.Liste(self.a).creer_depuis_file([])["id"])

    def test_une_liste_se_lit_seulement_par_qui_elle_est_partagee(self):
        liste = self._liste_de_a()
        Item = self.env["bf.media.playlist.item"]
        for user in (self.b, self.c, self.d):
            self.assertFalse(self.Liste(user).search([("id", "=", liste.id)]), user.login)
            # Ni ses pistes, cherchées directement (qui l'a ajoutée, combien de votes).
            self.assertFalse(Item.with_user(user).search([("playlist_id", "=", liste.id)]), user.login)
            with self.assertRaises(AccessError):
                Item.with_user(user).browse(liste.item_ids[0].id).read(["proposer_id"])
            with self.assertRaises(AccessError):
                self.Liste(user).browse(liste.id).pistes_pour_moi()
        liste.write({"user_ids": [(4, self.b.id)], "group_ids": [(4, self.groupe.id)]})
        self.assertTrue(self.Liste(self.b).search([("id", "=", liste.id)]))
        self.assertTrue(self.Liste(self.c).search([("id", "=", liste.id)]))
        self.assertFalse(self.Liste(self.d).search([("id", "=", liste.id)]))
        liste.write({"partage_societe": True})
        self.assertTrue(self.Liste(self.d).search([("id", "=", liste.id)]))
        self.assertTrue(self.env["bf.media.playlist.item"].with_user(self.d).search([("playlist_id", "=", liste.id)]))

    def test_seul_le_proprietaire_ecrit_la_liste(self):
        liste = self._liste_de_a(partage_societe=True)
        with self.assertRaises(AccessError):
            self.Liste(self.b).browse(liste.id).write({"name": "À moi"})
        with self.assertRaises(AccessError):
            self.Liste(self.b).browse(liste.id).write({"user_ids": [(4, self.b.id)]})
        with self.assertRaises(AccessError):
            self.Liste(self.b).browse(liste.id).unlink()
        with self.assertRaises(AccessError):
            self.Liste(self.b).create({"name": "Usurpée", "owner_id": self.a.id})
        with self.assertRaises(AccessError):
            self.Liste(self.b).browse(liste.id).ajouter_references([self.ref(self.commune[2])])
        item = self.env["bf.media.playlist.item"].with_user(self.b).browse(liste.item_ids[0].id)
        with self.assertRaises(AccessError):
            item.write({"sequence": 1})
        with self.assertRaises(AccessError):
            item.action_retirer()
        self.Liste(self.a).browse(liste.id).write({"name": "Renommée"})
        self.assertEqual(liste.name, "Renommée")

    # ------------------------------------------------------------------ écouter sous ses droits

    def test_chacun_entend_ce_qu_il_peut_ouvrir_et_ne_voit_pas_le_reste(self):
        liste = self._liste_de_a(partage_societe=True)
        pour_a = self.Liste(self.a).browse(liste.id).pistes_pour_moi()
        self.assertEqual(([p["titre"] for p in pour_a["pistes"]], pour_a["sautees"]),
                         (["commune-0.ogg", "secret-de-a.ogg", "commune-1.ogg"], 0))
        pour_b = self.Liste(self.b).browse(liste.id).pistes_pour_moi()
        self.assertEqual(([p["titre"] for p in pour_b["pistes"]], pour_b["sautees"]),
                         (["commune-0.ogg", "commune-1.ogg"], 1))
        items_b = self.env["bf.media.playlist.item"].with_user(self.b).search([("playlist_id", "=", liste.id)])
        titres = items_b.mapped("titre_pour_moi")
        self.assertEqual(titres[::2], ["commune-0.ogg", "commune-1.ogg"])
        # La mention suit la langue de la personne (fr_CA au banc) ; jamais le titre gardé.
        self.assertIn(titres[1], ("Not available to you", "Non accessible pour vous"))
        self.assertEqual(items_b.mapped("jouable"), [True, False, True])
        for champ in ("ref", "titre"):
            with self.assertRaises(AccessError, msg=champ):
                items_b.read([champ])
        self.assertNotIn("secret-de-a", str(items_b.read(["titre_pour_moi", "proposer_id", "nb_votes"])))

    def test_une_liste_garde_son_ordre_et_ne_double_pas(self):
        liste = self._liste_de_a()
        self.assertEqual(liste.ajouter_references([self.ref(self.commune[0]), self.ref(self.commune[2])]),
                         {"ajoutees": 1, "refusees": 1})
        liste.item_ids[-1].sequence = 1
        self.assertEqual(liste.pistes_pour_moi()["pistes"][0]["titre"], "commune-2.ogg")
        with self.assertRaises(UserError):
            liste.ajouter_references("pas une liste")

    # ------------------------------------------------------------------ radio

    def _radio(self):
        radio = self.Liste(self.a).create({"name": "Radio du vendredi", "type_liste": "radio",
                                           "partage_societe": True, "max_propositions": 2})
        return radio

    def test_radio_chacun_propose_dans_sa_limite(self):
        radio = self._radio()
        de_b = self.Liste(self.b).browse(radio.id)
        self.assertEqual(de_b.ajouter_references([self.ref(p) for p in self.commune[:3]]),
                         {"ajoutees": 2, "refusees": 1})
        self.assertEqual(de_b.ajouter_references([self.ref(self.commune[3])])["ajoutees"], 0)
        self.assertEqual(self.Liste(self.c).browse(radio.id).ajouter_references(
            [self.ref(self.commune[3]), self.ref(self.privee_b)]), {"ajoutees": 1, "refusees": 1})
        # Une piste de B qui a joué libère une place à B.
        radio.action_suivante()
        self.assertEqual(de_b.ajouter_references([self.ref(self.privee_b)])["ajoutees"], 1)
        self.assertEqual(radio.with_user(self.d).search([("id", "=", radio.id)]).nb_pistes, 3)
        # Une radio qui ne lui est pas partagée : D ne propose ni ne vote.
        fermee = self.Liste(self.a).create({"name": "Radio fermée", "type_liste": "radio"})
        fermee.ajouter_references([self.ref(self.commune[0])])
        with self.assertRaises(AccessError):
            self.Liste(self.d).browse(fermee.id).ajouter_references([self.ref(self.commune[1])])
        with self.assertRaises(AccessError):
            self.env["bf.media.playlist.item"].with_user(self.d).browse(fermee.item_ids.id).action_voter()
        self.assertEqual(len(fermee.item_ids), 1)

    def test_radio_suit_les_votes_puis_l_anciennete(self):
        radio = self._radio()
        self.Liste(self.b).browse(radio.id).ajouter_references([self.ref(p) for p in self.commune[:2]])
        self.Liste(self.c).browse(radio.id).ajouter_references([self.ref(self.commune[2])])
        Item = self.env["bf.media.playlist.item"]
        troisieme = Item.search([("playlist_id", "=", radio.id)])[-1]
        for user in (self.c, self.d):
            Item.with_user(user).browse(troisieme.id).action_voter()
        self.assertEqual([p["titre"] for p in radio.pistes_pour_moi()["pistes"]],
                         ["commune-2.ogg", "commune-0.ogg", "commune-1.ogg"])
        vu_par_d = Item.with_user(self.d).browse(troisieme.id)
        self.assertEqual((vu_par_d.nb_votes, vu_par_d.a_vote), (2, True))
        vu_par_d.action_voter()
        self.assertEqual((vu_par_d.nb_votes, vu_par_d.a_vote), (1, False))
        self.assertFalse(Item.with_user(self.b).browse(troisieme.id).a_vote)
        with self.assertRaises(AccessError):
            Item.with_user(self.d).browse(troisieme.id).read(["vote_ids"])

    def test_radio_seul_le_proprietaire_anime_et_la_piste_jouee_sort(self):
        radio = self._radio()
        self.Liste(self.b).browse(radio.id).ajouter_references([self.ref(p) for p in self.commune[:2]])
        with self.assertRaises(AccessError):
            self.Liste(self.b).browse(radio.id).action_suivante()
        radio.action_suivante()
        self.assertEqual([p["titre"] for p in self.Liste(self.d).browse(radio.id).pistes_pour_moi()["pistes"]],
                         ["commune-1.ogg"])
        liste = self._liste_de_a()
        with self.assertRaises(UserError):
            liste.action_suivante()
        with self.assertRaises(UserError):
            liste.item_ids[0].action_voter()

    def test_radio_on_retire_sa_proposition_pas_celle_des_autres(self):
        radio = self._radio()
        self.Liste(self.b).browse(radio.id).ajouter_references([self.ref(self.commune[0])])
        self.Liste(self.c).browse(radio.id).ajouter_references([self.ref(self.commune[1])])
        Item = self.env["bf.media.playlist.item"]
        de_b, de_c = Item.search([("playlist_id", "=", radio.id)], order="id")
        with self.assertRaises(AccessError):
            Item.with_user(self.b).browse(de_c.id).action_retirer()
        Item.with_user(self.b).browse(de_b.id).action_retirer()
        self.assertFalse(de_b.exists())
        Item.with_user(self.a).browse(de_c.id).action_retirer()
        self.assertFalse(de_c.exists())

    def test_les_actions_client_portent_la_liste(self):
        liste = self._liste_de_a()
        self.assertEqual(liste.action_ecouter()["params"], {"playlist_id": liste.id})
        self.assertEqual(liste.action_ajouter_courante()["params"], {"playlist_id": liste.id, "quoi": "courante"})
        self.assertEqual(liste.action_ajouter_file()["tag"], "bf_media_player_ajouter_a_liste")
        with self.assertRaises(AccessError):
            self.Liste(self.d).browse(liste.id).action_ecouter()
