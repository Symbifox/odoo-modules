"""Le jeu répondu depuis le billet : ce qui s'écrit, ce qui sort, ce qui s'efface."""

import json
import re
from datetime import timedelta

from odoo import fields
from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.addons.bf_waiting_room_survey.models.waiting_game import etat_billet, ouvrir_manche
from odoo.modules.module import get_manifest
from odoo.tests import HttpCase, TransactionCase, tagged

from .test_jeu_sondage import _question, _sondage

CLES_OUVERTE = {"id", "genre", "question", "choix", "ouverte", "reste_ms", "repondu"}


class _Monture:

    def _monter(self, label_mode="ticket"):
        self.salle = self.env["bf.waiting.room"].create({"name": "Salle du jeu", "label_mode": label_mode,
                                                         "self_checkin": True})
        self.sondage = _sondage(self.env, titre="Jeu répondu")
        self.quiz = _question(self.sondage, "Capitale ?", ["Toronto", "Ottawa", "Québec"], bonnes={1},
                              description="<p>Depuis 1857.</p>")
        self.avis = _question(self.sondage, "Café ou thé ?", ["Café", "Thé", "Tisane"])
        self.devinette = _question(self.sondage, "Qui suis-je ?", ["Une horloge", "Un sapin"], bonnes={0},
                                   waiting_hints="J'ai des aiguilles.\nJe donne l'heure.\nOn me remonte.")
        self.media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu", "survey_id": self.sondage.id,
            "game_question_seconds": 15,
        })
        self.paires = self.media._questions_jouees()
        self.rang = {q: m["n"] for q, m in self.paires}

    def _billet(self, salle=None):
        return self.env["bf.waiting.entry"].create({"room_id": (salle or self.salle).id})

    def _ouvrir(self, question):
        return ouvrir_manche(self.media, self.rang[question])

    def _vieillir(self, manches):
        """Faire passer des manches, et leurs réponses, à hier."""
        hier = self.salle._maintenant().date() - timedelta(days=1)
        manches.write({"day": hier})
        manches.answer_ids.write({"day": hier})

    def _fermer(self, manche):
        manche.closes_at = fields.Datetime.now() - timedelta(seconds=1)


@tagged("post_install", "-at_install")
class TestRepondre(_Monture, TransactionCase):

    def setUp(self):
        super().setUp()
        self._monter()

    def test_la_case_est_cochee_d_office(self):
        self.assertTrue(self.media.game_phone_answers)
        jeu = self.media._jeu_public()
        self.assertTrue(jeu["repondre"])
        self.assertTrue(jeu["palmares"])
        self.assertIn("opinion", [m["genre"] for m in jeu["manches"]])

    def test_sans_inscription_libre_le_jeu_reste_celui_du_lot_1(self):
        """Personne n'aurait la page de son billet : pas d'invitation, pas d'opinion, pas de manche."""
        self.salle.self_checkin = False
        jeu = self.media._jeu_public()
        self.assertFalse(jeu["repondre"] or jeu["palmares"])
        self.assertNotIn("opinion", [m["genre"] for m in jeu["manches"]])
        self.assertFalse(ouvrir_manche(self.media, 0))
        self.salle.self_checkin = True
        manche = ouvrir_manche(self.media, 0)
        self.salle.self_checkin = False
        self.assertEqual(manche._repondre(self._billet(), 0), "fermee")

    def test_les_opinions_se_repartissent_dans_le_jeu(self):
        sondage = _sondage(self.env, titre="Répartition")
        for i in range(6):
            _question(sondage, f"Quiz {i}", ["A", "B"], bonnes={0})
        for i in range(2):
            _question(sondage, f"Avis {i}", ["A", "B"])
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu", "survey_id": sondage.id,
        })
        manches = media._jeu_public()["manches"]
        self.assertEqual([m["genre"][0] for m in manches], list("qqoqqqoq"))
        self.assertEqual([m["n"] for m in manches], list(range(8)))
        # Case décochée : les opinions dorment, la salle regarde.
        media.game_phone_answers = False
        jeu = media._jeu_public()
        self.assertEqual([m["genre"] for m in jeu["manches"]], ["quiz"] * 6)
        self.assertFalse(jeu["repondre"])
        self.assertFalse(jeu["palmares"])
        self.assertEqual(jeu["mots"], {})

    def test_ouvrir_une_manche(self):
        avant = fields.Datetime.now()
        manche = self._ouvrir(self.quiz)
        self.assertEqual(manche.question_id, self.quiz)
        # La durée vient du MÉDIA (15 s), plus la marge réseau : jamais de l'écran.
        duree = (manche.closes_at - avant).total_seconds()
        # La durée vient du MÉDIA, sans marge : l'écran attend la fin serveur pour révéler.
        self.assertTrue(15 <= duree <= 16, duree)
        # Le même écran (ou un second) qui rouvre la même manche la reprend.
        self.assertEqual(self._ouvrir(self.quiz), manche)
        # Une autre question (un second écran désynchronisé) ne ferme PAS la première.
        autre = self._ouvrir(self.avis)
        self.assertNotEqual(autre, manche)
        self.assertTrue(manche._ouverte() and autre._ouverte())
        # À la seconde même de sa fin, une manche est close (l'heure d'Odoo est tronquée à la seconde).
        self.assertFalse(manche._ouverte(manche.closes_at))
        self.assertTrue(manche._ouverte(manche.closes_at - timedelta(seconds=1)))
        # Le billet voit la plus récente.
        self.assertEqual(etat_billet(self._billet())["manche"]["id"], autre.id)

    def test_la_question_vue_doit_etre_celle_du_rang(self):
        """Le sondage a changé entre deux lectures : le rang désigne une autre question."""
        rang = self.rang[self.quiz]
        self.assertFalse(ouvrir_manche(self.media, rang, "Une autre question ?"))
        self.assertTrue(ouvrir_manche(self.media, rang, "Capitale ?"))

    def test_une_devinette_dure_ce_que_ses_indices_durent(self):
        self.media.game_question_seconds = 6
        avant = fields.Datetime.now()
        manche = self._ouvrir(self.devinette)
        # Trois indices, trois secondes au moins chacun : 9 s, pas 6.
        duree = (manche.closes_at - avant).total_seconds()
        self.assertTrue(9 <= duree <= 10, duree)

    def test_ce_qui_n_ouvre_rien(self):
        for rang in (-1, 99, "0", True, None, 1.0):
            self.assertFalse(ouvrir_manche(self.media, rang), rang)
        self.media.game_phone_answers = False
        self.assertFalse(ouvrir_manche(self.media, 0))
        self.media.game_phone_answers = True
        self.sondage.waiting_room_playable = False
        self.assertFalse(ouvrir_manche(self.media, 0))

    def test_les_gardes_de_la_reponse(self):
        manche = self._ouvrir(self.quiz)
        billet = self._billet()
        ailleurs = self._billet(self.env["bf.waiting.room"].create({"name": "Autre salle"}))
        # Même refus qu'une manche inconnue : rien n'est appris des autres salles.
        self.assertEqual(manche._repondre(ailleurs, 1), "manche")
        for rang in (-1, 3, "1", True, None):
            self.assertEqual(manche._repondre(billet, rang), "choix", rang)
        clos = self._billet()
        clos.action_terminer()
        self.assertEqual(manche._repondre(clos, 1), "close")
        self.assertIsNone(manche._repondre(billet, 1))
        self.assertEqual(manche._repondre(billet, 0), "deja")
        reponse = manche.answer_ids
        self.assertEqual(len(reponse), 1)
        self.assertTrue(reponse.is_correct and reponse.scored)
        self.assertEqual(reponse.answer_id.value, "Ottawa")
        tard = self._billet()
        self._fermer(manche)
        self.assertEqual(manche._repondre(tard, 1), "fermee")
        # Un écran EN RETARD repose la question qu'on vient de révéler : il reçoit
        # la manche close, où l'on ne répond plus en ayant vu la réponse.
        retard = self._ouvrir(self.quiz)
        self.assertEqual(retard, manche)
        self.assertEqual(retard._repondre(tard, 1), "fermee")
        # La même question revient bien plus tard (passage suivant) : pas de second point.
        manche.closes_at = fields.Datetime.now() - timedelta(minutes=5)
        encore = self._ouvrir(self.quiz)
        self.assertNotEqual(encore, manche)
        self.assertEqual(encore._repondre(billet, 1), "deja")
        self.assertEqual(etat_billet(billet)["manche"]["repondu"], 1)
        self.assertIsNone(encore._repondre(tard, 1))

    def test_une_case_decochee_ferme_la_manche_en_cours(self):
        manche = self._ouvrir(self.quiz)
        self.media.game_phone_answers = False
        self.assertEqual(manche._repondre(self._billet(), 1), "fermee")

    def test_le_billet_ne_voit_pas_la_reponse_avant_la_fin(self):
        manche = self._ouvrir(self.quiz)
        billet = self._billet()
        etat = etat_billet(billet)
        self.assertEqual(set(etat["manche"]), CLES_OUVERTE)
        self.assertEqual(etat["manche"]["choix"], ["Toronto", "Ottawa", "Québec"])
        self.assertIsNone(etat["manche"]["repondu"])
        manche._repondre(billet, 0)
        etat = etat_billet(billet)
        self.assertEqual(set(etat["manche"]), CLES_OUVERTE)
        self.assertEqual(etat["manche"]["repondu"], 0)
        # 🔴 Ni le score : il monterait (ou non) et dirait le verdict avant la fin.
        self.assertEqual(etat["score"], "")
        self._fermer(manche)
        self.assertEqual(etat_billet(billet)["score"], "Score : 0 sur 1")
        etat = etat_billet(billet)["manche"]
        self.assertEqual((etat["bonne"], etat["juste"]), ([1], False))
        self.assertEqual(etat["explication"], "Depuis 1857.")
        # Qui n'a pas répondu ne reçoit rien d'une manche close.
        self.assertIsNone(etat_billet(self._billet())["manche"])

    def test_une_visite_close_ne_recoit_plus_rien(self):
        self._ouvrir(self.quiz)
        billet = self._billet()
        billet.action_terminer()
        self.assertEqual(etat_billet(billet), {"manche": None, "score": "", "jeu": False, "fin": True})

    def test_le_billet_sait_s_il_y_a_un_jeu(self):
        billet = self._billet()
        self.assertTrue(etat_billet(billet)["jeu"])
        self.salle.self_checkin = False
        self.assertFalse(etat_billet(billet)["jeu"])

    def test_le_score_ne_compte_pas_les_opinions(self):
        billet = self._billet()
        self._ouvrir(self.quiz)._repondre(billet, 1)
        self._ouvrir(self.devinette)._repondre(billet, 1)
        self._ouvrir(self.avis)._repondre(billet, 0)
        self._fermer(self.env["bf.waiting.game.round"].search([("room_id", "=", self.salle.id)]))
        self.assertEqual(etat_billet(billet)["score"], "Score : 1 sur 2")

    def test_la_repartition_attend_trois_votes(self):
        manche = self._ouvrir(self.avis)
        self.assertEqual(manche._resultat_ecran(), {"merci": False})
        manche._repondre(self._billet(), 0)
        manche._repondre(self._billet(), 0)
        self.assertEqual(manche._resultat_ecran(), {"merci": True})
        billet = self._billet()
        manche._repondre(billet, 1)
        self.assertEqual(manche._resultat_ecran(), {"repartition": [67, 33, 0]})
        # Le billet la voit aussi, mais seulement une fois la manche close.
        self.assertNotIn("repartition", etat_billet(billet)["manche"])
        self._fermer(manche)
        self.assertEqual(etat_billet(billet)["manche"]["repartition"], [67, 33, 0])
        # Un quiz ne publie aucun compte : la salle verrait qui s'est trompé.
        quiz = self._ouvrir(self.quiz)
        for _i in range(4):
            quiz._repondre(self._billet(), 0)
        self.assertEqual(quiz._resultat_ecran(), {})

    def test_le_palmares(self):
        a, b, c, d = (self._billet() for _i in range(4))
        for question in (self.quiz, self.devinette):
            manche = self._ouvrir(question)
            bonne = 1 if question == self.quiz else 0
            manche._repondre(a, bonne)
            manche._repondre(d, bonne)
        # La devinette est ouverte : le quiz qui revient est une NOUVELLE manche.
        manche = self._ouvrir(self.quiz)
        manche._repondre(b, 1)
        manche._repondre(c, 0)
        d.action_terminer()
        # Une manche encore ouverte ne compte pas : le palmarès dirait le verdict.
        self.assertNotIn({"etiquette": b.label, "points": 1}, self.salle._palmares())
        self._fermer(self.env["bf.waiting.game.round"].search([("room_id", "=", self.salle.id)]))
        self.assertEqual(self.salle._palmares(), [
            {"etiquette": a.label, "points": 2},
            {"etiquette": b.label, "points": 1},
        ])
        # Les réponses d'hier ne comptent pas aujourd'hui.
        self._vieillir(self.env["bf.waiting.game.round"].search([("room_id", "=", self.salle.id)]))
        self.assertEqual(self.salle._palmares(), [])

    def test_pas_de_palmares_en_etiquette_libre(self):
        self.salle.label_mode = "libre"
        billet = self._billet()
        manche = self._ouvrir(self.quiz)
        manche._repondre(billet, 1)
        self._fermer(manche)
        self.assertEqual(self.salle._palmares(), [])
        self.assertFalse(self.media._jeu_public()["palmares"])

    def test_le_lendemain_les_reponses_deviennent_anonymes(self):
        a, b, c = (self._billet() for _i in range(3))
        hier = self._ouvrir(self.quiz)
        for billet, rang in ((a, 1), (b, 0), (c, 1)):
            hier._repondre(billet, rang)
        hier2 = self._ouvrir(self.avis)
        hier2._repondre(a, 2)
        self._vieillir(hier | hier2)
        c.unlink()  # purgé avant le repli : sa réponse reste, isolée
        aujourdhui = self._ouvrir(self.devinette)  # l'ouverture déclenche le repli
        aujourdhui._repondre(b, 0)
        participations = self.env["survey.user_input"].search([("survey_id", "=", self.sondage.id)])
        # UNE participation par réponse : l'ensemble des questions d'un billet
        # dirait quand la personne était là. L'opinion d'un seul votant (Tisane)
        # ne va pas dans Sondages : elle se rattacherait à son billet.
        self.assertEqual(len(participations), 3)
        self.assertFalse(participations.partner_id)
        self.assertFalse(any(participations.mapped("email")))
        self.assertEqual(set(participations.mapped("state")), {"done"})
        for participation in participations:
            self.assertEqual(len(participation.user_input_line_ids), 1)
            # Seule la question répondue est « posée » : pas les 250 de la banque.
            self.assertEqual(participation.predefined_question_ids,
                             participation.user_input_line_ids.question_id)
        self.assertFalse(self.env["mail.message"].search_count([
            ("model", "=", "survey.user_input"), ("res_id", "in", participations.ids)]))
        # Pas `mapped` : deux lignes sur le même choix n'y feraient qu'une valeur.
        valeurs = sorted(ligne.suggested_answer_id.value for ligne in participations.user_input_line_ids)
        self.assertEqual(valeurs, ["Ottawa", "Ottawa", "Toronto"])
        # Plus rien d'hier ne relie un billet à une réponse ; aujourd'hui reste.
        reste = self.env["bf.waiting.game.answer"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(reste.round_id, aujourdhui)
        self.assertFalse((hier | hier2).exists())

    def test_une_opinion_a_trois_votes_va_dans_sondages(self):
        manche = self._ouvrir(self.avis)
        for rang in (0, 0, 1):
            manche._repondre(self._billet(), rang)
        deux = self._ouvrir(self.devinette)  # une autre question, pour le second jour
        self._vieillir(manche | deux)
        self.salle._replier_jeux()
        participations = self.env["survey.user_input"].search([("survey_id", "=", self.sondage.id)])
        self.assertEqual(sorted(p.user_input_line_ids.suggested_answer_id.value for p in participations),
                         ["Café", "Café", "Thé"])
        self.assertFalse(self.env["bf.waiting.game.answer"].search([("room_id", "=", self.salle.id)]))

    def test_la_tache_planifiee_replie_toutes_les_salles(self):
        manche = self._ouvrir(self.quiz)
        manche._repondre(self._billet(), 1)
        self._vieillir(manche)
        self.env["bf.waiting.room"]._cron_replier_jeux()
        self.assertFalse(manche.exists())
        self.assertEqual(self.env["survey.user_input"].search_count([("survey_id", "=", self.sondage.id)]), 1)


@tagged("post_install", "-at_install")
class TestRoutesDuJeu(_Monture, HttpCase):

    def setUp(self):
        super().setUp()
        reinitialiser_plafonds()
        self._monter()
        self.env.flush_all()

    def _poster(self, adresse, corps, type_="application/json"):
        return self.url_open(adresse, data=json.dumps(corps) if type_ == "application/json" else corps,
                             headers={"Content-Type": type_})

    def test_l_ecran_ouvre_et_lit(self):
        jeton = self.salle.access_token
        adresse = f"/attente/{jeton}/jeu/ouvrir"
        self.assertEqual(self._poster(adresse, {"cle": "jeu-%d" % self.media.id, "n": 0},
                                      "application/x-www-form-urlencoded").status_code, 415)
        self.assertEqual(self._poster(f"/attente/{'z' * 24}/jeu/ouvrir", {"cle": "x", "n": 0}).status_code, 404)
        # Un corps envoyé par morceaux n'annonce pas sa taille : refusé AVANT
        # d'être lu, sinon on le lisait en entier pour le mesurer.
        bon = json.dumps({"cle": "jeu-%d" % self.media.id, "n": 0}).encode()
        reponse = self.url_open(adresse, data=iter([bon]), headers={"Content-Type": "application/json"})
        self.assertEqual(reponse.status_code, 415)
        # Le média d'une AUTRE salle ne s'ouvre pas par ce jeton-ci.
        # Une salle qui JOUE elle aussi (inscription libre) : sinon elle refuserait pour une autre raison.
        autre = self.env["bf.waiting.room"].create({"name": "Autre", "self_checkin": True})
        etranger = self.media.copy({"room_id": autre.id})
        self.env.flush_all()
        reponse = self._poster(adresse, {"cle": "jeu-%d" % etranger.id, "n": 0})
        self.assertEqual(reponse.json(), {"manche": None})
        reponse = self._poster(adresse, {"cle": "jeu-%d" % self.media.id, "n": self.rang[self.avis],
                                         "question": "Café ou thé ?"}).json()
        manche_id = reponse["manche"]
        self.assertTrue(manche_id)
        self.assertTrue(0 < reponse["reste_ms"] <= 15000, reponse)
        # Une question qui n'est plus celle du rang : rien ne s'ouvre.
        self.assertEqual(self._poster(adresse, {"cle": "jeu-%d" % self.media.id, "n": self.rang[self.avis],
                                                "question": "Autre ?"}).json(), {"manche": None})
        # Tant que la manche est ouverte, l'écran ne lit rien : deux lectures
        # diraient le choix de chaque nouveau votant.
        self.assertEqual(self.url_open(f"/attente/{jeton}/jeu/resultat/{manche_id}").json(), {})
        self._fermer(self.env["bf.waiting.game.round"].browse(manche_id))
        self.env.flush_all()
        self.assertEqual(self.url_open(f"/attente/{jeton}/jeu/resultat/{manche_id}").json(), {"merci": False})
        self.assertEqual(self.url_open(f"/attente/{autre.access_token}/jeu/resultat/{manche_id}").status_code, 404)
        self.assertEqual(self.url_open(f"/attente/{jeton}/jeu/palmares").json(), {"rangs": []})

    def test_le_billet_repond(self):
        manche = self._ouvrir(self.quiz)
        billet = self._billet()
        self.env.flush_all()
        jeton = billet.access_token
        etat = self.url_open(f"/attente/billet/{jeton}/jeu").json()
        self.assertEqual(set(etat), {"manche", "score", "jeu", "fin", "mots"})
        self.assertEqual(set(etat["manche"]), CLES_OUVERTE)
        adresse = f"/attente/billet/{jeton}/jeu/repondre"
        self.assertEqual(self._poster(adresse, "manche=%d&choix=1" % manche.id,
                                      "application/x-www-form-urlencoded").status_code, 415)
        # Un numéro en texte, même celui de la vraie manche, est refusé.
        for faux in (str(manche.id), True, None, [manche.id]):
            self.assertEqual(self._poster(adresse, {"manche": faux, "choix": 1}).status_code, 400, faux)
        self.assertEqual(self._poster(adresse, {"manche": manche.id, "choix": 1}).json(), {"ok": True})
        self.assertEqual(self._poster(adresse, {"manche": manche.id, "choix": 0}).status_code, 409)
        self.assertEqual(self._poster(f"/attente/billet/{'z' * 24}/jeu/repondre",
                                      {"manche": manche.id, "choix": 1}).status_code, 404)

    def test_la_page_du_billet_charge_le_jeu_a_la_version_du_pont(self):
        billet = self._billet()
        self.env.flush_all()
        page = self.url_open(f"/attente/billet/{billet.access_token}").text
        version = get_manifest("bf_waiting_room_survey")["version"]
        trouvees = set(re.findall(r"jeu_billet\.(?:js|css)\?v=([\w.]+)", page))
        self.assertEqual(trouvees, {version})
        self.assertIn('data-champ="jeu"', page)
