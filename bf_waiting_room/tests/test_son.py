"""Le son à l'écran, et la clé qui ne doit jamais y apparaître.

Ces essais lisent l'état que l'ÉCRAN reçoit, par de vraies requêtes : la garde
qui compte est celle du point où l'adresse sort, pas seulement celle du
formulaire.
"""

import base64
import json

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.addons.bf_waiting_room.models.waiting_media import adresse_publiable

# Un MP3 n'a pas besoin d'être jouable ici : la route sert des octets, et
# l'essai vérifie QU'ELLE les sert, et quand elle refuse.
PISTE = base64.b64encode(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 64)


@tagged("post_install", "-at_install")
class TestGardeDesAdresses(TransactionCase):

    def test_les_adresses_a_cle_sont_reconnues(self):
        for url in (
            "https://media.exemple.test/Videos/abc/stream?static=true&api_key=0123",
            "https://media.exemple.test/Videos/abc/stream?ApiKey=0123",
            "https://plex.exemple.test:32400/library/parts/1/file.mp4?X-Plex-Token=xyz",
            "https://plex.exemple.test/file.mp4?x_plex_token=xyz",
            "https://compte.s3.amazonaws.com/a.mp4?X-Amz-Credential=a&X-Amz-Signature=b",
            "https://compte.blob.core.windows.net/c/a.mp4?sv=2022&sig=abc",
            "https://usager:motdepasse@media.exemple.test/a.mp4",
            "https://media.exemple.test/a.mp4#access_token=abc",
            "https://media.exemple.test/a.mp4?token=",
            # Formes que `parse_qsl` laissait passer.
            "https://media.exemple.test/web/#?api_key=K",
            "https://media.exemple.test/index.html#/video?api_key=K",
            "https://media.exemple.test/a.mp4?x=1&amp;api_key=K",
            "https://media.exemple.test/a.mp4?x=1;api_key=K",
            "https:\\\\usager:mdp@media.exemple.test/a.mp4",
            "https://usager@media.exemple.test/a.mp4",
            "https://media.exemple.test/a.mp4?%61pi_key=K",
            "https://media.exemple.test/a.mp4?X-Emby-Authorization=x",
            "https://s3.exemple.test/a.mp4?X-Amz-Security-Token=x",
            "https://media.exemple.test/a.mp4?jwt=x",
            # Barres après le schéma, identifiants imbriqués.
            "https:///usager:mdp@media.exemple.test/a.mp4",
            "http:/usager:mdp@media.exemple.test/a.mp4",
            "http:usager:mdp@media.exemple.test/a.mp4",
            "https://www.exemple.test/lecteur?src=https://usager:mdp@media.exemple.test/a.mp4",
        ):
            self.assertFalse(adresse_publiable(url), url)

    def test_les_adresses_publiques_passent(self):
        for url in (
            "",
            None,
            "https://nuage.exemple.test/s/AbCdEf123/download",
            "https://nuage.exemple.test/s/AbCdEf123/download?path=%2F&files=a.mp4",
            "https://www.exemple.test/accueil.mp4?v=3",
            "https://www.youtube-nocookie.com/embed/abc?autoplay=1",
            "/web/image/42",
            "https://www.exemple.test/tokens/page.mp4",
            "https://www.exemple.test/a.mp4?keyframe=1",
            "https://www.exemple.test/a.mp4?next=/auth/login",
            "https://www.exemple.test/a.mp4?contact=accueil@exemple.test",
        ):
            self.assertTrue(adresse_publiable(url), url)

    def test_le_formulaire_refuse_une_adresse_a_cle(self):
        salle = self.env["bf.waiting.room"].create({"name": "Garde"})
        with self.assertRaisesRegex(ValidationError, "porte une clé"):
            self.env["bf.waiting.media"].create({
                "name": "Flux copié", "room_id": salle.id, "media_type": "video",
                "url": "https://media.exemple.test/Videos/a/stream?api_key=0123",
            })
        media = self.env["bf.waiting.media"].create({
            "name": "Propre", "room_id": salle.id, "media_type": "video",
            "url": "https://media.exemple.test/a.mp4",
        })
        with self.assertRaisesRegex(ValidationError, "porte une clé"):
            media.url = "https://media.exemple.test/a.mp4?X-Plex-Token=abc"

    def test_une_piste_porte_toujours_du_son(self):
        salle = self.env["bf.waiting.room"].create({"name": "Piste"})
        media = self.env["bf.waiting.media"].create({
            "name": "Ambiance", "room_id": salle.id, "media_type": "audio",
            "content": PISTE, "filename": "a.mp3",
        })
        self.assertTrue(media.has_audio)
        self.assertTrue(salle.audio_notice)
        media.has_audio = False
        self.assertTrue(media.has_audio, "une piste d'ambiance ne peut pas dire qu'elle est muette")
        image = self.env["bf.waiting.media"].create({
            "name": "Image", "room_id": salle.id, "media_type": "texte", "text": "x",
        })
        image.write({"media_type": "audio", "content": PISTE, "filename": "b.mp3"})
        self.assertTrue(image.has_audio)

    def test_une_piste_demande_un_fichier_ou_une_adresse(self):
        salle = self.env["bf.waiting.room"].create({"name": "Vide"})
        with self.assertRaises(ValidationError):
            self.env["bf.waiting.media"].create({
                "name": "Rien", "room_id": salle.id, "media_type": "audio",
            })

    def test_une_piste_porte_du_son_quoi_qu_on_ecrive(self):
        """RPC `has_audio: 0` ou `None`, type posé par `default_media_type` : forcé."""
        salle = self.env["bf.waiting.room"].create({"name": "Pistes"})
        piste = self.env["bf.waiting.media"].with_context(default_media_type="audio").create({
            "name": "Ambiance", "room_id": salle.id, "url": "https://www.exemple.test/a.ogg",
        })
        self.assertEqual(piste.media_type, "audio")
        self.assertTrue(piste.has_audio)
        for faux in (0, None, False):
            piste.write({"has_audio": faux})
            self.assertTrue(piste.has_audio, repr(faux))
        image = self.env["bf.waiting.media"].create({
            "name": "Image", "room_id": salle.id, "media_type": "image",
            "url": "https://www.exemple.test/a.png",
        })
        image.write({"media_type": "audio", "has_audio": 0})
        self.assertTrue(image.has_audio)


@tagged("post_install", "-at_install")
class TestSonALEcran(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({
            "name": "Salle sonore", "tz": "America/Toronto",
        })
        # Toute la journée, tous les jours : le son exige des heures DÉCLARÉES.
        for jour in range(7):
            cls.env["bf.waiting.hours"].create({
                "room_id": cls.salle.id, "dayofweek": str(jour), "hour_from": 0.0, "hour_to": 24.0,
            })
        cls.video = cls.env["bf.waiting.media"].create({
            "name": "Vidéo", "room_id": cls.salle.id, "media_type": "video",
            "url": "https://www.exemple.test/accueil.mp4", "has_audio": True, "sequence": 1,
        })
        cls.muette = cls.env["bf.waiting.media"].create({
            "name": "Vidéo muette", "room_id": cls.salle.id, "media_type": "video",
            "url": "https://www.exemple.test/muette.mp4", "sequence": 2,
        })
        cls.piste = cls.env["bf.waiting.media"].create({
            "name": "Ambiance", "room_id": cls.salle.id, "media_type": "audio",
            "content": PISTE, "filename": "ambiance.mp3", "sequence": 3,
        })
        cls.env.flush_all()

    def setUp(self):
        super().setUp()
        reinitialiser_plafonds()

    def _etat(self):
        reponse = self.url_open(f"/attente/{self.salle.access_token}/etat")
        self.assertEqual(reponse.status_code, 200)
        return json.loads(reponse.content)

    def _route_piste(self):
        return self.url_open(f"/attente/{self.salle.access_token}/media/{self.piste.id}")

    def _fermer_maintenant(self):
        """Une seule plage, un AUTRE jour que celui d'aujourd'hui au lieu."""
        aujourd_hui = self.salle._maintenant().weekday()
        self.salle.hours_ids.unlink()
        self.env["bf.waiting.hours"].create({
            "room_id": self.salle.id, "dayofweek": str((aujourd_hui + 3) % 7),
            "hour_from": 9.0, "hour_to": 17.0,
        })
        self.env.flush_all()

    def test_sans_autorisation_tout_reste_muet(self):
        self.salle.allow_sound = False
        self.env.flush_all()
        etat = self._etat()
        self.assertFalse(etat["son_autorise"])
        self.assertEqual(etat["ambiance"], [])
        self.assertTrue(all(not m["son"] for m in etat["medias"]))
        self.assertNotIn("audio", [m["type"] for m in etat["medias"]],
                         "une piste ne doit jamais entrer dans la rotation d'images")
        self.assertEqual(self._route_piste().status_code, 404)

    def test_son_autorise_et_salle_ouverte(self):
        self.salle.allow_sound = True
        self.env.flush_all()
        etat = self._etat()
        self.assertTrue(etat["son_autorise"])
        sons = {m["titre"]: m["son"] for m in etat["medias"]}
        self.assertEqual(sons, {"Vidéo": True, "Vidéo muette": False})
        self.assertEqual(
            etat["ambiance"],
            [{"titre": "Ambiance",
              "src": f"/attente/{self.salle.access_token}/media/{self.piste.id}"}],
        )
        reponse = self._route_piste()
        self.assertEqual(reponse.status_code, 200)
        self.assertTrue(reponse.content.startswith(b"ID3"))

    def test_salle_fermee_aucun_son(self):
        self.salle.allow_sound = True
        self._fermer_maintenant()
        self.assertFalse(self.salle._ouverte())
        etat = self._etat()
        self.assertFalse(etat["son_autorise"])
        self.assertEqual(etat["ambiance"], [])
        self.assertTrue(all(not m["son"] for m in etat["medias"]))
        self.assertEqual(self._route_piste().status_code, 404)

    def test_une_adresse_a_cle_posee_avant_la_garde_ne_sort_pas(self):
        # Posée par SQL, comme une donnée d'avant la garde (ou une écriture
        # qui la contourne) : l'écran ne doit pas la recevoir.
        self.env.cr.execute(
            "UPDATE bf_waiting_media SET url = %s WHERE id = %s",
            ("https://media.exemple.test/Videos/a/stream?api_key=SECRET0123", self.muette.id),
        )
        self.env.invalidate_all()
        brut = self.url_open(f"/attente/{self.salle.access_token}/etat").content
        self.assertNotIn(b"SECRET0123", brut)
        titres = [m["titre"] for m in json.loads(brut)["medias"]]
        self.assertNotIn("Vidéo muette", titres, "un média sans adresse publiable ne tourne pas")

    def test_les_ressources_de_l_ecran_portent_la_version(self):
        # Odoo sert /static/ une semaine en cache : sans la version dans
        # l'adresse, un écran rechargé garderait l'ancien JavaScript.
        from odoo.addons.bf_waiting_room.controllers.main import VERSION_RESSOURCES
        self.assertTrue(VERSION_RESSOURCES)
        page = self.url_open(f"/attente/{self.salle.access_token}").text
        self.assertIn(f"affichage.js?v={VERSION_RESSOURCES}", page)
        self.assertIn(f"affichage.css?v={VERSION_RESSOURCES}", page)

    def test_sans_heures_declarees_l_ecran_reste_muet(self):
        self.salle.allow_sound = True
        self.salle.hours_ids.unlink()
        self.env.flush_all()
        self.assertTrue(self.salle._ouverte(), "sans plage, la salle reste ouverte (état d'avant)")
        self.assertTrue(self.salle.sound_without_hours)
        etat = self._etat()
        self.assertFalse(etat["son_autorise"])
        self.assertEqual(etat["ambiance"], [])
        self.assertEqual(self._route_piste().status_code, 404)

    def test_une_adresse_refusee_se_signale_au_formulaire(self):
        self.env.cr.execute(
            "UPDATE bf_waiting_media SET url = %s WHERE id = %s",
            ("https://cdn.exemple.test/a.mp4?sig=abc", self.muette.id),
        )
        self.env.invalidate_all()
        self.assertTrue(self.muette.adresse_refusee)
        self.assertTrue(self.salle.media_refused)
