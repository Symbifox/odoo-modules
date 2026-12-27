"""Balados internes : audience, reprise, et la Loi 25 sur la position d'écoute."""

import base64
import json

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

SON = base64.b64encode(b"OggS" + b"\0" * 2000)
MDP = "Balado-essai!"


def episode(balado, nom, **vals):
    return balado.env["bf.media.podcast.episode"].create(dict(
        {"podcast_id": balado.id, "name": nom, "fichier": SON, "fichier_nom": f"{nom}.ogg"}, **vals))


@tagged("post_install", "-at_install")
class TestBalados(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.groupe = cls.env["res.groups"].create({"name": "Accueil (essai balados)"})
        cls.hote = new_test_user(cls.env, login="balado_hote", groups="base.group_user")
        cls.b = new_test_user(cls.env, login="balado_b", groups="base.group_user")
        cls.c = new_test_user(cls.env, login="balado_c", groups="base.group_user")
        cls.d = new_test_user(cls.env, login="balado_d", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="balado_admin", groups="base.group_user,base.group_system")
        (cls.b | cls.c).groups_id = [(4, cls.groupe.id)]
        Balado = cls.env["bf.media.podcast"].with_user(cls.hote)
        cls.balado = Balado.create({"name": "Nouvelles du bureau", "partage_societe": False,
                                    "group_ids": [(6, 0, cls.groupe.ids)], "suivi_ecoute": True})
        cls.e1 = episode(cls.balado, "Épisode 1", date_publication="2026-11-01 10:00:00")
        cls.e2 = episode(cls.balado, "Épisode 2", date_publication="2026-11-15 10:00:00")
        cls.e3 = episode(cls.balado, "Épisode 3", date_publication="2026-12-01 10:00:00")

    def Position(self, user):
        return self.env["bf.media.position"].with_user(user)

    def resoudre(self, user, *episodes):
        return self.env["bf.media.player.reference"].with_user(user)._resoudre(
            [{"source": "episode", "id": e.id} for e in episodes])

    # ------------------------------------------------------------------ audience et fichier

    def test_seule_l_audience_lit_le_balado_et_ses_episodes(self):
        for user in (self.b, self.c):
            self.assertEqual(self.env["bf.media.podcast.episode"].with_user(user).search_count(
                [("podcast_id", "=", self.balado.id)]), 3)
        self.assertFalse(self.env["bf.media.podcast"].with_user(self.d).search([("id", "=", self.balado.id)]))
        self.assertFalse(self.env["bf.media.podcast.episode"].with_user(self.d).search([("id", "=", self.e1.id)]))
        self.assertEqual(self.resoudre(self.d, self.e1), [None])
        with self.assertRaises(AccessError):
            self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).write({"name": "À moi"})
        with self.assertRaises(AccessError):
            episode(self.balado.with_user(self.b), "Intrus")

    def test_un_episode_est_un_son_au_bon_type(self):
        # Un balado à personnes seules : rien ne l'annonce au babillard, donc la contrainte du
        # module se juge seule (le pont refuserait aussi un fichier qu'il ne peut pas jouer).
        prive = self.env["bf.media.podcast"].with_user(self.hote).create(
            {"name": "Privé", "partage_societe": False, "user_ids": [(6, 0, self.b.ids)]})
        with self.assertRaises(ValidationError):
            episode(prive, "Pas un son", fichier_nom="notes.txt")
        piece = self.e1._piece()
        self.assertEqual(piece.mimetype, "audio/ogg")
        self.e1.write({"fichier_nom": "Épisode 1.mp3"})
        self.assertEqual(self.e1._piece().mimetype, "audio/mpeg")

    # ------------------------------------------------------------------ écouter, reprendre

    def test_l_episode_se_resout_pour_l_audience_et_reprend(self):
        (piste,) = self.resoudre(self.b, self.e2)
        self.assertEqual(piste["ref"], {"source": "episode", "id": self.e2.id})
        self.assertEqual(piste["url"], f"/web/content/bf.media.podcast.episode/{self.e2.id}/fichier")
        self.assertEqual(piste["titre"], "Nouvelles du bureau — Épisode 2")
        self.assertNotIn("reprise", piste)
        self.assertTrue(self.Position(self.b).garder({"source": "episode", "id": self.e2.id}, 125.5, 900))
        self.assertEqual(self.resoudre(self.b, self.e2)[0]["reprise"], 125.5)
        # La reprise de B n'est pas celle de C.
        self.assertNotIn("reprise", self.resoudre(self.c, self.e2)[0])

    def test_garder_une_position(self):
        ref = {"source": "episode", "id": self.e1.id}
        P = self.Position(self.b)
        self.assertFalse(P.garder(ref, 3, 900), "un début d'écoute ne se garde pas")
        # Une autre source au même numéro qu'un épisode ne garde rien.
        self.assertFalse(P.garder({"source": "piece", "id": self.e1.id}, 300, 900))
        self.assertFalse(P.search([]))
        self.assertFalse(P.garder({"source": "episode", "id": True}, 300, 900))
        P.garder(ref, 300, 900)
        P.garder(ref, "beaucoup", 900)
        self.assertEqual(P.search([]).mapped("position"), [300.0], "une position fausse ne remplace rien")
        P.garder(ref, 890, 900)
        self.assertTrue(P.search([]).fini, "à moins de 15 s de la fin, l'épisode est terminé")
        P.garder(ref, 60, 900)
        self.assertTrue(P.search([]).fini, "réécouter le début ne défait pas « terminé »")
        self.assertNotIn("reprise", self.resoudre(self.b, self.e1)[0])
        with self.assertRaises(AccessError):
            self.Position(self.d).garder(ref, 300, 900)

    def test_ecouter_la_suite_saute_les_episodes_termines_du_plus_ancien(self):
        self.Position(self.b).garder({"source": "episode", "id": self.e1.id}, 0, 900, True)
        action = self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).action_ecouter_suite()
        self.assertEqual(action["tag"], "bf_media_player_ecouter_references")
        self.assertEqual(action["params"]["references"],
                         [{"source": "episode", "id": self.e2.id}, {"source": "episode", "id": self.e3.id}])
        # C n'a rien terminé : les trois, du plus ancien.
        action = self.env["bf.media.podcast"].with_user(self.c).browse(self.balado.id).action_ecouter_suite()
        self.assertEqual([r["id"] for r in action["params"]["references"]], [self.e1.id, self.e2.id, self.e3.id])

    # ------------------------------------------------------------------ Loi 25

    def test_la_position_n_est_lue_que_par_sa_personne(self):
        self.Position(self.b).garder({"source": "episode", "id": self.e1.id}, 300, 900)
        position_b = self.env["bf.media.position"].sudo().search([("user_id", "=", self.b.id)])
        self.assertTrue(position_b)
        for user in (self.c, self.hote, self.admin):
            self.assertFalse(self.Position(user).search([]), user.login)
            with self.assertRaises(AccessError, msg=user.login):
                self.Position(user).browse(position_b.id).read(["position"])
            with self.assertRaises(AccessError, msg=user.login):
                self.Position(user).browse(position_b.id).unlink()
        # La progression affichée sur l'épisode est celle de qui regarde.
        self.assertTrue(self.e1.with_user(self.b).ma_progression)
        self.assertFalse(self.e1.with_user(self.c).ma_progression)

    def test_la_personne_efface_sa_progression(self):
        autre = self.env["bf.media.podcast"].with_user(self.hote).create({"name": "Autre", "partage_societe": True})
        ailleurs = episode(autre, "Ailleurs")
        self.Position(self.b).garder({"source": "episode", "id": ailleurs.id}, 300, 900)
        for user in (self.b, self.c):
            self.Position(user).garder({"source": "episode", "id": self.e1.id}, 300, 900)
            self.Position(user).garder({"source": "episode", "id": self.e2.id}, 300, 900)
        self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).action_effacer_ma_progression()
        self.assertEqual(self.Position(self.b).search([]).episode_id, ailleurs, "seulement ce balado-là")
        self.assertEqual(len(self.Position(self.c).search([])), 2, "celle des autres reste")
        self.Position(self.c).search([], limit=1).unlink()
        self.assertEqual(len(self.Position(self.c).search([])), 1)

    def test_le_responsable_ne_voit_que_qui_a_consenti(self):
        for user in (self.b, self.c):
            self.Position(user).garder({"source": "episode", "id": self.e1.id}, 0, 900, True)
        vu = self.balado.with_user(self.hote)
        self.assertNotIn("balado_b", vu.suivi_html or "")
        self.assertNotIn(self.b.name, vu.suivi_html or "")
        self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).action_consentir()
        self.assertTrue(self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).mon_consentement)
        vu.invalidate_recordset(["suivi_html"])
        self.assertIn(self.b.name, vu.suivi_html)
        self.assertNotIn(self.c.name, vu.suivi_html)
        # Un auditeur ne voit pas le suivi.
        self.assertFalse(self.balado.with_user(self.c).suivi_html)
        # Retirer son consentement retire son nom aussitôt.
        self.env["bf.media.podcast"].with_user(self.b).browse(self.balado.id).action_retirer_consentement()
        vu.invalidate_recordset(["suivi_html"])
        self.assertNotIn(self.b.name, vu.suivi_html or "")

    def test_le_consentement_est_a_soi_et_suit_la_declaration(self):
        Consentement = self.env["bf.media.podcast.consentement"]
        c_b = Consentement.with_user(self.b).create({"podcast_id": self.balado.id, "user_id": self.c.id})
        self.assertEqual(c_b.user_id, self.b, "on ne consent que pour soi")
        self.assertFalse(Consentement.with_user(self.hote).search([]))
        with self.assertRaises(AccessError):
            Consentement.with_user(self.d).create({"podcast_id": self.balado.id})
        sans_suivi = self.env["bf.media.podcast"].with_user(self.hote).create(
            {"name": "Sans suivi", "partage_societe": True})
        with self.assertRaises(ValidationError):
            Consentement.with_user(self.b).create({"podcast_id": sans_suivi.id})
        # Le responsable cesse de suivre : les consentements tombent, il faudra les redonner.
        self.Position(self.b).garder({"source": "episode", "id": self.e1.id}, 0, 900, True)
        self.balado.with_user(self.hote).suivi_ecoute = False
        self.assertFalse(Consentement.sudo().search([("podcast_id", "=", self.balado.id)]))
        # Sans déclaration, pas de suivi du tout, même pour le responsable.
        vu = self.balado.with_user(self.hote)
        vu.invalidate_recordset(["suivi_html"])
        self.assertFalse(vu.suivi_html)


@tagged("post_install", "-at_install")
class TestFichierDEpisode(HttpCase):
    """Le fichier d'un épisode se télécharge par l'audience seule : /web/content vérifie le droit de lire."""

    def test_le_fichier_suit_l_audience(self):
        groupe = self.env["res.groups"].create({"name": "Auditeurs (essai http)"})
        hote = new_test_user(self.env, login="balado_http_hote", password=MDP, groups="base.group_user")
        membre = new_test_user(self.env, login="balado_http_membre", password=MDP, groups="base.group_user")
        new_test_user(self.env, login="balado_http_dehors", password=MDP, groups="base.group_user")
        membre.groups_id = [(4, groupe.id)]
        balado = self.env["bf.media.podcast"].with_user(hote).create(
            {"name": "Balado http", "partage_societe": False, "group_ids": [(6, 0, groupe.ids)]})
        ep = episode(balado, "Un")
        adresse = f"/web/content/bf.media.podcast.episode/{ep.id}/fichier"
        self.authenticate("balado_http_membre", MDP)
        reponse = self.url_open(adresse)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.headers["Content-Type"], "audio/ogg")
        self.assertTrue(reponse.content.startswith(b"OggS"))
        self.authenticate("balado_http_dehors", MDP)
        self.assertIn(self.url_open(adresse).status_code, (403, 404))

    def test_la_route_garde_la_position_de_qui_ecoute(self):
        hote = new_test_user(self.env, login="balado_route_hote", password=MDP, groups="base.group_user")
        new_test_user(self.env, login="balado_route_b", password=MDP, groups="base.group_user")
        balado = self.env["bf.media.podcast"].with_user(hote).create({"name": "Balado route", "partage_societe": True})
        ep = episode(balado, "Un")
        ref = {"source": "episode", "id": ep.id}

        def garder(**params):
            return self.url_open("/bf_media_player/position", data=json.dumps(
                {"jsonrpc": "2.0", "method": "call", "params": dict(ref=ref, **params)}),
                headers={"Content-Type": "application/json"}).json()

        self.authenticate("balado_route_b", MDP)
        self.assertTrue(garder(position=120, duree=900)["result"])
        Position = self.env["bf.media.position"].sudo()
        p = Position.search([("episode_id", "=", ep.id)])
        self.assertEqual((p.user_id.login, p.position, p.fini), ("balado_route_b", 120.0, False))
        # La fin envoyée par le lecteur compte, même quand la durée n'est pas connue.
        self.assertTrue(garder(position=0, duree=0, fini=True)["result"])
        p.invalidate_recordset()
        self.assertTrue(p.fini)
        self.authenticate(None, None)
        self.assertIn("error", garder(position=300, duree=900))
