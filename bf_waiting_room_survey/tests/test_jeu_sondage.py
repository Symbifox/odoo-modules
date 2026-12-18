"""Le jeu tiré d'un sondage : ce qui part à l'écran, et ce qui n'y part jamais."""

import json
import uuid
from datetime import date, datetime, timedelta

from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

CLES_MANCHE = {"genre", "question", "choix", "bonne", "indices", "explication", "n"}


def _sondage(env, titre="Quiz Essai", **valeurs):
    valeurs.setdefault("waiting_room_playable", True)
    # Sondages tire un code de séance de quatre chiffres au hasard : dans une
    # base qui a déjà des sondages, deux tirages se croisent (essai rouge sur
    # une base réelle, `survey_survey_session_code_unique`). Un code unique, d'office.
    valeurs.setdefault("session_code", uuid.uuid4().hex[:12])
    return env["survey.survey"].create({"title": titre, "scoring_type": "scoring_without_answers", **valeurs})


def _question(sondage, titre, choix, bonnes=(), **valeurs):
    return sondage.env["survey.question"].create({
        "survey_id": sondage.id,
        "title": titre,
        "question_type": valeurs.pop("question_type", "simple_choice"),
        "suggested_answer_ids": [
            (0, 0, {"value": valeur, "sequence": rang, "is_correct": rang in bonnes,
                    "answer_score": 1 if rang in bonnes else 0})
            for rang, valeur in enumerate(choix)
        ],
        **valeurs,
    })


@tagged("post_install", "-at_install")
class TestManches(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({"name": "Salle Essai"})
        cls.sondage = _sondage(cls.env)

    def _jeu(self, sondage=None, **valeurs):
        # Case décochée : sans réponses, une opinion ne joue pas.
        # Les réponses depuis le billet ont leurs essais (test_jeu_billet.py).
        valeurs.setdefault("game_phone_answers", False)
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu",
            "survey_id": (sondage or self.sondage).id, **valeurs,
        })
        return media._jeu_public()

    def test_les_genres(self):
        _question(self.sondage, "Capitale ?", ["Toronto", "Ottawa"], bonnes={1})
        _question(self.sondage, "La Lune brille seule.", ["Vrai", "Faux"], bonnes={1})
        _question(self.sondage, "Vrai ou faux, en anglais", ["True", "false."], bonnes={0})
        _question(self.sondage, "Qui suis-je ?", ["Une horloge", "Un sapin"], bonnes={0},
                  waiting_hints="J'ai des aiguilles.\n\n  Je donne l'heure.  ")
        jeu = self._jeu(game_rounds=2, game_question_seconds=20, game_answer_seconds=5)
        self.assertEqual([m["genre"] for m in jeu["manches"]],
                         ["quiz", "vrai_faux", "vrai_faux", "devinette"])
        self.assertEqual(jeu["manches"][3]["indices"], ["J'ai des aiguilles.", "Je donne l'heure."])
        self.assertEqual(jeu["manches"][0]["bonne"], [1])
        self.assertEqual((jeu["par_passage"], jeu["question_s"], jeu["reponse_s"]), (2, 20, 5))
        for manche in jeu["manches"]:
            self.assertEqual(set(manche), CLES_MANCHE)

    def test_ce_qui_ne_joue_pas(self):
        """Opinion, question ouverte, choix sans texte, section : rien à révéler."""
        _question(self.sondage, "Saison préférée ?", ["Été", "Hiver"])
        _question(self.sondage, "Votre avis", [], question_type="text_box")
        _question(self.sondage, "Un seul choix", ["Seul"], bonnes={0})
        self.env["survey.question"].create({
            "survey_id": self.sondage.id, "title": "Une section", "is_page": True,
        })
        # Une matrice dont une colonne serait marquée correcte (par import ou par RPC) :
        # ses colonnes ne sont pas des choix, elle ne joue pas.
        _question(self.sondage, "Une matrice", ["Oui", "Non"], bonnes={0}, question_type="matrix",
                  matrix_row_ids=[(0, 0, {"value": "Ligne 1"})])
        # Un choix fait d'une image seule : l'écran ne reçoit pas d'image, il montrerait une case vide.
        image = _question(self.sondage, "Avec une image", ["A", "B"], bonnes={0})
        image.suggested_answer_ids[1].write({"value": False, "value_image_filename": "b.png"})
        joue = _question(self.sondage, "Celle-ci joue", ["A", "B"], bonnes={0})
        jeu = self._jeu()
        self.assertEqual([m["question"] for m in jeu["manches"]], [joue.title])

    def test_l_explication_est_du_texte_borne(self):
        _question(self.sondage, "Q", ["A", "B"], bonnes={0},
                  description="<p>Une <b>explication</b> avec <a href='https://x.test'>un lien</a>.</p>")
        _question(self.sondage, "Q2", ["A", "B"], bonnes={0}, description="<p>" + "x" * 900 + "</p>")
        manches = self._jeu()["manches"]
        self.assertEqual(manches[0]["explication"], "Une explication avec un lien.")
        self.assertEqual(len(manches[1]["explication"]), 400)
        self.assertTrue(manches[1]["explication"].endswith("…"))

    def test_une_certification_ne_joue_jamais(self):
        examen = _sondage(self.env, "Examen", certification=True)
        _question(examen, "Q", ["A", "B"], bonnes={0})
        with self.assertRaisesRegex(ValidationError, "certification"):
            self._jeu(sondage=examen)
        # Posée avant la garde (ou devenue certification après coup) : rien ne sort.
        _question(self.sondage, "Q", ["A", "B"], bonnes={0})
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu", "survey_id": self.sondage.id,
        })
        self.assertTrue(media._jeu_public()["manches"])
        self.sondage.certification = True
        self.assertIsNone(media._jeu_public())

    def test_un_sondage_archive_se_tait(self):
        _question(self.sondage, "Q", ["A", "B"], bonnes={0})
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu", "survey_id": self.sondage.id,
        })
        self.sondage.active = False
        self.assertIsNone(media._jeu_public())

    def test_un_jeu_demande_un_sondage(self):
        with self.assertRaisesRegex(ValidationError, "demande un sondage"):
            self.env["bf.waiting.media"].create({
                "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu",
            })
        # Une page qu'on change en jeu sans lui donner de sondage.
        page = self.env["bf.waiting.media"].create({
            "name": "Page", "room_id": self.salle.id, "media_type": "page",
            "url": "https://exemple.test/p",
        })
        with self.assertRaisesRegex(ValidationError, "demande un sondage"):
            page.media_type = "jeu"

    def test_l_adhesion_est_explicite(self):
        """Un sondage noté, lisible, sans certification, mais NON marqué : refusé."""
        test_interne = _sondage(self.env, "Test de formation", waiting_room_playable=False)
        _question(test_interne, "Q", ["A", "B"], bonnes={0})
        with self.assertRaisesRegex(ValidationError, "Jouable en salle d'attente"):
            self._jeu(sondage=test_interne)

    def test_restreint_ou_en_seance_refuse_des_l_entree(self):
        autre = new_test_user(self.env, login="restreint_entree", groups="base.group_user")
        reserve = _sondage(self.env, "Réservé", restrict_user_ids=[(6, 0, [autre.id])])
        with self.assertRaisesRegex(ValidationError, "séance en direct"):
            self._jeu(sondage=reserve)
        seance = _sondage(self.env, "Séance")
        seance.session_state = "ready"
        with self.assertRaisesRegex(ValidationError, "séance en direct"):
            self._jeu(sondage=seance)

    def test_ce_qui_change_apres_la_liaison_fait_taire_le_jeu(self):
        _question(self.sondage, "Q", ["A", "B"], bonnes={0})
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu", "survey_id": self.sondage.id,
        })
        self.assertTrue(media._jeu_public()["manches"])
        autre = new_test_user(self.env, login="restreint_apres", groups="base.group_user")
        for champ, valeur, remise in (
            ("waiting_room_playable", False, True),
            ("restrict_user_ids", [(6, 0, [autre.id])], [(5, 0, 0)]),
            ("session_state", "ready", False),
            ("session_state", "in_progress", False),
        ):
            self.sondage.write({champ: valeur})
            self.assertIsNone(media._jeu_public(), champ)
            self.sondage.write({champ: remise})
            self.assertTrue(media._jeu_public(), champ)

    def test_les_plafonds_d_affichage(self):
        _question(self.sondage, "Q" * 500, ["A" * 300, "B"], bonnes={0},
                  waiting_hints="\n".join("indice %d " % i + "x" * 300 for i in range(9)))
        manche = self._jeu()["manches"][0]
        self.assertEqual(len(manche["question"]), 200)
        self.assertEqual(len(manche["choix"][0]), 80)
        self.assertEqual(len(manche["indices"]), 5)
        self.assertTrue(all(len(i) <= 120 and i.endswith("…") for i in manche["indices"]))
        for rang in range(70):
            _question(self.sondage, "Q%d" % rang, ["A", "B"], bonnes={0})
        self.assertEqual(len(self._jeu()["manches"]), 60)

    def test_une_longue_banque_tourne_d_heure_en_heure(self):
        """60 manches à la fois, les suivantes
        l'heure d'après, à l'heure de la SALLE ; la fin de la liste reprend au début."""
        media = self.env["bf.waiting.media"].create({
            "room_id": self.salle.id, "name": "Jeu", "media_type": "jeu", "survey_id": self.sondage.id})
        manches = [{"question": "Q%d" % i} for i in range(150)]
        self.salle.tz = "America/Toronto"
        # 2026-12-16 15 h UTC = 10 h à Montréal : l'heure locale, pas celle d'UTC, fixe la fenêtre.
        quand = datetime(2026, 12, 16, 15, 0)  # noqa: DTZ001 (Odoo : UTC naïf)
        rang = date(2026, 12, 16).toordinal() * 24 + 10
        depart = rang * 60 % 150
        vue = media._fenetre(manches, quand)
        self.assertEqual(len(vue), 60)
        self.assertEqual(vue[0]["question"], "Q%d" % depart)
        attendu = [manches[(depart + k) % 150]["question"] for k in range(60)]
        self.assertEqual([m["question"] for m in vue], attendu)
        # Même heure, même fenêtre ; l'heure suivante enchaîne sur la suite.
        self.assertEqual(media._fenetre(manches, quand + timedelta(minutes=59)), vue)
        suite = media._fenetre(manches, quand + timedelta(hours=1))
        self.assertEqual(suite[0]["question"], "Q%d" % ((depart + 60) % 150))
        # En deux heures et demie, toute la banque est passée.
        vues = {m["question"] for h in range(3) for m in media._fenetre(manches, quand + timedelta(hours=h))}
        self.assertEqual(len(vues), 150)
        # Une banque courte joue entière, dans l'ordre.
        self.assertEqual(media._fenetre(manches[:60], quand), manches[:60])

    def test_un_sondage_restreint_ne_se_publie_pas_par_qui_ne_le_voit_pas(self):
        """Le responsable de salle écrit par RPC un sondage qu'il ne peut pas lire."""
        responsable = new_test_user(
            self.env, login="resp_salle_jeu",
            groups="base.group_user,bf_waiting_room.group_bf_waiting_manager,survey.group_survey_user",
        )
        autre = new_test_user(self.env, login="autre_jeu", groups="base.group_user,survey.group_survey_user")
        restreint = _sondage(self.env, "Réservé", restrict_user_ids=[(6, 0, [autre.id])])
        _question(restreint, "Q", ["A", "B"], bonnes={0})
        Media = self.env["bf.waiting.media"].with_user(responsable)
        with self.assertRaisesRegex(ValidationError, "pas accès"):
            Media.create({"name": "Jeu", "room_id": self.salle.id, "media_type": "jeu",
                          "survey_id": restreint.id})
        # Par le chemin de l'écriture aussi : un média existant qu'on repointe.
        media = Media.create({"name": "Jeu 2", "room_id": self.salle.id, "media_type": "jeu",
                              "survey_id": self.sondage.id})
        with self.assertRaisesRegex(ValidationError, "pas accès"):
            media.write({"survey_id": restreint.id})
        # Un sondage qu'il voit passe : la garde ne refuse pas tout.
        Media.create({"name": "Jeu", "room_id": self.salle.id, "media_type": "jeu",
                      "survey_id": self.sondage.id})

    def test_un_jeu_n_a_pas_d_adresse(self):
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": self.salle.id, "media_type": "jeu",
            "survey_id": self.sondage.id, "url": "https://exemple.test/page",
        })
        self.assertEqual(media._src_public(self.salle.access_token), "")


@tagged("post_install", "-at_install")
class TestBanque(TransactionCase):

    def test_la_banque_livree(self):
        banque = self.env.ref("bf_waiting_room_survey.banque_jeux")
        self.assertTrue(banque.active)
        self.assertTrue(banque.waiting_room_playable)
        self.assertFalse(banque.certification)
        salle = self.env["bf.waiting.room"].create({"name": "Salle de la banque"})
        media = self.env["bf.waiting.media"].create({
            "name": "Jeu", "room_id": salle.id, "media_type": "jeu", "survey_id": banque.id,
        })
        manches = [m for m in (media._manche(q) for q in banque.question_ids) if m]
        genres = [m["genre"] for m in manches]
        self.assertEqual(
            {g: genres.count(g) for g in set(genres)},
            {"quiz": 120, "vrai_faux": 75, "devinette": 35},
        )
        # Les vingt questions d'opinion restent dans le sondage, dormantes.
        self.assertEqual(len(banque.question_ids), 250)
        # La banque tient dans les plafonds d'affichage : rien n'est tronqué à l'écran.
        for m in manches:
            textes = [m["question"], m["explication"] or ""] + m["choix"] + m["indices"]
            self.assertFalse([t for t in textes if t.endswith("…")], m["question"])
        # L'écran n'en reçoit qu'une fenêtre de 60, qui tourne d'heure en heure.
        self.assertEqual(len(media._jeu_public()["manches"]), 60)

    def test_la_banque_en_anglais(self):
        self.env["res.lang"]._activate_lang("en_CA")
        self.env["ir.module.module"].search([("name", "=", "bf_waiting_room_survey")])._update_translations(
            filter_lang=["en_CA"], overwrite=True)
        q01 = self.env.ref("bf_waiting_room_survey.q01").with_context(lang="en_CA")
        self.assertEqual(q01.title, "How many provinces does Canada have?")
        # La description se traduit terme à terme : l'explication doit suivre.
        salle = self.env["bf.waiting.room"].create({"name": "Salle anglaise"})
        media = self.env["bf.waiting.media"].create({
            "name": "Game", "room_id": salle.id, "media_type": "jeu",
            "survey_id": self.env.ref("bf_waiting_room_survey.banque_jeux").id,
        })
        premiere = media.with_context(lang="en_CA")._manche(q01)
        self.assertEqual(premiere["explication"], "Ten provinces and three territories.")
        d01 = self.env.ref("bf_waiting_room_survey.d01").with_context(lang="en_CA")
        self.assertEqual(d01.waiting_hints.splitlines()[0], "I have hands, but I cannot clap.")
        v01 = self.env.ref("bf_waiting_room_survey.v01_r1").with_context(lang="en_CA")
        self.assertEqual(v01.value, "True")
        # L'enrichissement à 250 suit la même traduction.
        aq01 = self.env.ref("bf_waiting_room_survey.aq01").with_context(lang="en_CA")
        self.assertEqual(aq01.title, "What is the capital of Saskatchewan?")
        ed04 = self.env.ref("bf_waiting_room_survey.ed04").with_context(lang="en_CA")
        self.assertEqual(ed04.title, "Which fruit am I?")


@tagged("post_install", "-at_install")
class TestEcran(HttpCase):

    def setUp(self):
        super().setUp()
        reinitialiser_plafonds()

    def test_l_ecran_recoit_le_jeu_et_rien_d_autre(self):
        salle = self.env["bf.waiting.room"].create({"name": "Salle écran", "self_checkin": True})
        sondage = _sondage(self.env)
        _question(sondage, "Capitale ?", ["Toronto", "Ottawa"], bonnes={1})
        media = self.env["bf.waiting.media"].create({
            "name": "Le jeu", "room_id": salle.id, "media_type": "jeu", "survey_id": sondage.id,
        })
        self.env.flush_all()
        reponse = self.url_open(f"/attente/{salle.access_token}/etat")
        self.assertEqual(reponse.status_code, 200)
        etat = json.loads(reponse.text)
        jeu = etat["medias"][0]["jeu"]
        # Liste blanche EXACTE de ce qui sort : rien d'autre ne peut fuir.
        self.assertEqual(set(jeu), {"cle", "manches", "par_passage", "question_s", "reponse_s",
                                    "repondre", "palmares", "mots"})
        self.assertEqual(set(jeu["mots"]), {"opinion", "repondre", "merci", "palmares", "bonnes"})
        self.assertEqual(jeu["cle"], "jeu-%d" % media.id)
        for manche in jeu["manches"]:
            self.assertEqual(set(manche), CLES_MANCHE)
        self.assertEqual(jeu["manches"][0]["choix"], ["Toronto", "Ottawa"])
        self.assertEqual(etat["medias"][0]["src"], "")
