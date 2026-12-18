"""Le jeu entre les vidéos, côté salle.

La salle ne connaît aucune source de questions : on remplace donc le crochet
`_jeu_public()` le temps d'un essai, et on lit ce que l'écran reçoit par la
vraie route publique.
"""

import json

from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.tests import HttpCase, tagged

JEU = {
    "manches": [{
        "genre": "quiz", "question": "Combien de provinces compte le Canada ?",
        "choix": ["8", "10", "12"], "bonne": [1], "indices": [], "explication": "",
    }],
    "par_passage": 1, "question_s": 15, "reponse_s": 8,
}


@tagged("post_install", "-at_install")
class TestJeuSalle(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({"name": "Salle du jeu"})
        cls.texte = cls.env["bf.waiting.media"].create({
            "name": "Bienvenue", "room_id": cls.salle.id, "media_type": "texte",
            "text": "Bonjour", "sequence": 1,
        })
        cls.page = cls.env["bf.waiting.media"].create({
            "name": "Le jeu", "room_id": cls.salle.id, "media_type": "page",
            "url": "https://exemple.test/jeu", "sequence": 2,
        })
        cls.env.flush_all()

    def setUp(self):
        super().setUp()
        reinitialiser_plafonds()

    def _medias(self):
        reponse = self.url_open(f"/attente/{self.salle.access_token}/etat")
        self.assertEqual(reponse.status_code, 200)
        return json.loads(reponse.text)

    def test_sans_compagnon_aucun_jeu(self):
        """Le crochet de la salle rend None : aucun média ne porte de jeu."""
        self.assertIsNone(self.page._jeu_public())
        etat = self._medias()
        self.assertEqual([m["titre"] for m in etat["medias"]], ["Bienvenue", "Le jeu"])
        self.assertTrue(all(m["jeu"] is None for m in etat["medias"]))
        for mot in ("jeu_quiz", "jeu_vrai_faux", "jeu_devinette", "jeu_reponse"):
            self.assertTrue(etat["mots"][mot], mot)

    def test_un_jeu_part_avec_ses_manches(self):
        Media = type(self.env["bf.waiting.media"])
        page_id = self.page.id

        def jeu(media):
            return JEU if media.id == page_id else None

        self.patch(Media, "_jeu_public", jeu)
        self.patch(Media, "_src_public", lambda media, token: "")
        etat = self._medias()
        jeux = [m for m in etat["medias"] if m["jeu"]]
        self.assertEqual(len(jeux), 1)
        self.assertEqual(jeux[0]["titre"], "Le jeu")
        self.assertEqual(jeux[0]["jeu"]["manches"][0]["bonne"], [1])

    def test_un_jeu_vide_ne_part_pas(self):
        """Sans manche ni adresse, le média n'atteint pas l'écran."""
        Media = type(self.env["bf.waiting.media"])
        self.patch(Media, "_jeu_public", lambda media: {"manches": []})
        self.patch(Media, "_src_public", lambda media, token: "")
        etat = self._medias()
        self.assertEqual([m["titre"] for m in etat["medias"]], ["Bienvenue"])
