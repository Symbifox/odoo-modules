"""L'écran public : ce qu'il montre, et surtout ce qu'il ne montre pas.

Ces essais jouent de vraies requêtes HTTP. Les essais Python du modèle ne
verraient rien de ce qui se passe ici : une fuite de champ, un jeton qui ouvre
une autre salle et une page blanche se ressemblent toutes en base.
"""

import json
from datetime import timedelta

from odoo import fields
from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestAffichage(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({
            "name": "Clinique Essai",
            "service_minutes_declared": 12,
            "message": "Merci de patienter",
        })
        cls.poste = cls.env["bf.waiting.station"].create({
            "name": "Bureau 2", "room_id": cls.salle.id, "public_name": "Bureau bleu",
        })
        cls.autre = cls.env["bf.waiting.room"].create({"name": "Autre salle"})
        cls.env.flush_all()

    def setUp(self):
        super().setUp()
        reinitialiser_plafonds()

    def _etat(self, jeton=None):
        jeton = jeton or self.salle.access_token
        reponse = self.url_open(f"/attente/{jeton}/etat")
        self.assertEqual(reponse.status_code, 200)
        return json.loads(reponse.content)

    # --- Le jeton -----------------------------------------------------------

    def test_un_jeton_inconnu_ne_dit_rien(self):
        reponse = self.url_open("/attente/" + "z" * 32)
        self.assertEqual(reponse.status_code, 404)

    def test_un_jeton_trop_court_est_refuse_sans_chercher(self):
        reponse = self.url_open("/attente/abc")
        self.assertEqual(reponse.status_code, 404)

    def test_le_jeton_regenere_coupe_l_ancien_ecran(self):
        ancien = self.salle.access_token
        self.salle.action_regenerer_jeton()
        self.env.flush_all()
        self.assertNotEqual(self.salle.access_token, ancien)
        self.assertEqual(self.url_open(f"/attente/{ancien}").status_code, 404)
        self.assertEqual(self.url_open(f"/attente/{self.salle.access_token}").status_code, 200)

    def test_une_salle_archivee_ne_sert_plus_son_ecran(self):
        salle = self.env["bf.waiting.room"].create({"name": "Fermée"})
        jeton = salle.access_token
        salle.active = False
        self.env.flush_all()
        self.assertEqual(self.url_open(f"/attente/{jeton}").status_code, 404)

    # --- La page ------------------------------------------------------------

    def test_la_page_rend_sans_porter_de_donnee(self):
        """La page ne porte que le jeton : tout le reste arrive par l'état.

        ⚠️ Sérialiser l'état dans un `<script>` du gabarit ouvrirait une
        évasion par `</script>` que l'échappement de QWeb ne couvre pas.
        """
        entree = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        entree.action_appeler()
        self.env.flush_all()
        page = self.url_open(f"/attente/{self.salle.access_token}").content.decode()
        self.assertIn("bf-attente", page)
        self.assertIn("Clinique Essai", page)
        self.assertNotIn(entree.label, page)

    def test_la_page_ne_s_indexe_pas(self):
        page = self.url_open(f"/attente/{self.salle.access_token}").content.decode()
        self.assertIn("noindex", page)

    # --- L'état -------------------------------------------------------------

    def test_l_etat_ne_porte_que_l_affichage(self):
        entree = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        entree.station_id = self.poste
        entree.action_appeler()
        self.env.flush_all()
        etat = self._etat()
        self.assertEqual(etat["appels"][0]["etiquette"], entree.label)
        self.assertEqual(etat["appels"][0]["poste"], "Bureau bleu")
        brut = json.dumps(etat)
        self.assertNotIn("arrived_at", brut)
        self.assertNotIn("external_ref", brut)
        self.assertNotIn(str(entree.id), [str(v) for v in etat.get("appels", [{}])[0].values()])

    def test_l_etat_borne_la_suite_au_reglage_de_la_salle(self):
        self.salle.next_labels = 2
        for _ in range(5):
            self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.env.flush_all()
        etat = self._etat()
        self.assertEqual(len(etat["suite"]), 2)
        self.assertEqual(etat["en_attente"], 5)

    def test_l_ecran_dit_qu_il_ne_sait_pas(self):
        salle = self.env["bf.waiting.room"].create({"name": "Sans base"})
        self.env["bf.waiting.entry"].create({"room_id": salle.id})
        self.env.flush_all()
        etat = self._etat(salle.access_token)
        self.assertFalse(etat["attente"]["connue"])
        self.assertTrue(etat["attente"]["affichee"])
        self.assertIsNone(etat["attente"]["minutes"])
        self.assertNotIn("0", etat["attente"]["texte"])

    def test_l_ecran_annonce_une_estimation_provisoire(self):
        self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.env.flush_all()
        etat = self._etat()
        self.assertTrue(etat["attente"]["connue"])
        self.assertEqual(etat["attente"]["minutes"], 15)
        self.assertIn("provisoire", etat["attente"]["note"])

    def test_une_salle_sans_personne_dit_sans_attente(self):
        etat = self._etat()
        self.assertEqual(etat["attente"]["minutes"], 0)
        self.assertEqual(etat["en_attente"], 0)

    def test_la_salle_peut_taire_l_estimation(self):
        self.salle.show_estimate = False
        self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.env.flush_all()
        etat = self._etat()
        self.assertFalse(etat["attente"]["affichee"])

    def test_l_etat_ne_montre_pas_la_file_d_une_autre_salle(self):
        chez_nous = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        ailleurs = self.env["bf.waiting.entry"].create({"room_id": self.autre.id})
        self.env.flush_all()
        etat = self._etat()
        brut = json.dumps(etat)
        self.assertIn(chez_nous.label, brut)
        self.assertNotIn("Autre salle", brut)
        etat_autre = self._etat(self.autre.access_token)
        self.assertIn(ailleurs.label, json.dumps(etat_autre))

    def test_une_langue_desinstallee_ne_casse_pas_l_ecran(self):
        """🔴 Une langue qui disparaît ne doit pas casser l'écran.

        La langue d'une salle peut disparaître du locataire longtemps après le
        réglage. `env.lang` lève alors `Invalid language code`, et la route
        d'état répond 400 pendant que la PAGE continue de rendre : l'écran
        reste allumé sur un squelette et rien ne dit qu'il est mort.
        """
        self.env.cr.execute(
            "UPDATE bf_waiting_room SET lang = %s WHERE id = %s",
            ("xx_XX", self.salle.id),
        )
        self.salle.invalidate_recordset(["lang"])
        self.env.flush_all()
        self.assertEqual(self.salle._langue_ecran(), "en_US")
        etat = self._etat()
        self.assertEqual(etat["salle"], "Clinique Essai")
        self.assertEqual(
            self.url_open(f"/attente/{self.salle.access_token}").status_code, 200
        )

    # --- Le média -----------------------------------------------------------

    def test_un_media_hors_fenetre_ne_sort_pas(self):
        media = self.env["bf.waiting.media"].create({
            "name": "Affiche périmée",
            "room_id": self.salle.id,
            "media_type": "texte",
            "text": "Fermé pour les Fêtes",
            "date_stop": fields.Datetime.now() - timedelta(hours=1),
        })
        self.env.flush_all()
        self.assertFalse(media._diffusable())
        self.assertEqual(self._etat()["medias"], [])

    def test_le_media_d_une_autre_salle_est_refuse(self):
        """Un jeton valide ne sert que les médias de SA salle.

        Sans ce filtre, un lien d'écran donnerait les fichiers de toutes les
        salles du locataire.
        """
        media = self.env["bf.waiting.media"].create({
            "name": "Ailleurs",
            "room_id": self.autre.id,
            "media_type": "image",
            "content": b"iVBORw0KGgo=",
            "filename": "a.png",
        })
        self.env.flush_all()
        reponse = self.url_open(f"/attente/{self.salle.access_token}/media/{media.id}")
        self.assertEqual(reponse.status_code, 404)

    def test_un_media_texte_voyage_avec_son_texte(self):
        self.env["bf.waiting.media"].create({
            "name": "Accueil",
            "room_id": self.salle.id,
            "media_type": "texte",
            "text": "Bienvenue",
            "duration_seconds": 8,
        })
        self.env.flush_all()
        medias = self._etat()["medias"]
        self.assertEqual(len(medias), 1)
        self.assertEqual(medias[0]["texte"], "Bienvenue")
        self.assertEqual(medias[0]["duree"], 8)
