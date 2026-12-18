"""L'inscription libre et le billet personnel : deux surfaces publiques.

L'une ÉCRIT dans la base sans que personne ne soit authentifié. C'est la
surface la plus exposée du module, et ces essais portent surtout sur ce
qu'elle refuse.
"""

import json
from datetime import timedelta

from odoo import fields
from odoo.addons.bf_waiting_room.controllers.main import reinitialiser_plafonds
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestBillet(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({
            "name": "Clinique libre",
            "service_minutes_declared": 10,
            "self_checkin": True,
        })
        cls.motif = cls.env["bf.waiting.service"].create({
            "name": "Consultation", "room_id": cls.salle.id,
            "service_minutes_declared": 20,
        })
        cls.motif_interne = cls.env["bf.waiting.service"].create({
            "name": "Réservé au comptoir", "room_id": cls.salle.id,
            "self_service": False,
        })
        cls.env.flush_all()

    def setUp(self):
        super().setUp()
        # ⚠️ Les compteurs de débit sont des GLOBALES du module : sans ce
        # vidage, une classe d'essais consomme le plafond de la suivante et la
        # suite rougit pour une raison qu'aucun nom d'essai ne laisse deviner.
        reinitialiser_plafonds()

    def _prendre(self, motif_id=None, jeton=None):
        jeton = jeton or self.salle.checkin_token
        page = self.url_open(f"/attente/inscription/{jeton}")
        # ⚠️ `web.layout` pose AUSSI un `csrf_token` dans un script d'entête.
        # C'est celui du FORMULAIRE qu'il faut, d'où le filtre sur `name=`.
        jetons = [l for l in page.content.decode().splitlines()
                  if 'name="csrf_token"' in l]
        self.assertTrue(jetons, "le formulaire porte un jeton anti-rejeu")
        csrf = jetons[0].split('value="')[1].split('"')[0]
        donnees = {"csrf_token": csrf}
        if motif_id:
            donnees["motif_id"] = str(motif_id)
        return self.url_open(f"/attente/inscription/{jeton}", data=donnees,
                             allow_redirects=False)

    # --- La porte -----------------------------------------------------------

    def test_une_salle_qui_n_ouvre_pas_l_inscription_libre_ne_sert_rien(self):
        salle = self.env["bf.waiting.room"].create({"name": "Fermée au public"})
        self.env.flush_all()
        self.assertFalse(salle.self_checkin, "le réglage sûr est DÉCOCHÉ")
        self.assertEqual(
            self.url_open(f"/attente/inscription/{salle.checkin_token}").status_code, 404
        )

    def test_une_salle_sans_inscription_libre_refuse_aussi_l_envoi(self):
        """🔴 Survivante de la passe de mutations : la garde n'était éprouvée
        qu'au GET.

        Retirer `self_checkin` du POST ne tuait aucun essai. Or c'est le POST
        qui écrit : quelqu'un qui connaît l'adresse pouvait inscrire dans une
        salle qui n'a jamais ouvert l'inscription libre. Le jeton anti-rejeu
        vit dans la SESSION, pas dans le formulaire, donc il se prend ailleurs.
        """
        fermee = self.env["bf.waiting.room"].create({"name": "Sans inscription"})
        self.env.flush_all()
        page = self.url_open(f"/attente/inscription/{self.salle.checkin_token}")
        lignes = [l for l in page.content.decode().splitlines()
                  if 'name="csrf_token"' in l]
        csrf = lignes[0].split('value="')[1].split('"')[0]

        avant = self.env["bf.waiting.entry"].search_count([("room_id", "=", fermee.id)])
        reponse = self.url_open(
            f"/attente/inscription/{fermee.checkin_token}",
            data={"csrf_token": csrf},
            allow_redirects=False,
        )
        self.assertEqual(reponse.status_code, 404)
        self.assertEqual(
            self.env["bf.waiting.entry"].search_count([("room_id", "=", fermee.id)]),
            avant, "rien n'a été écrit",
        )

    def test_la_page_propose_les_motifs_offerts_seulement(self):
        page = self.url_open(f"/attente/inscription/{self.salle.checkin_token}").content.decode()
        self.assertIn("Consultation", page)
        self.assertNotIn("Réservé au comptoir", page)

    def test_prendre_un_billet_cree_la_presence_et_mene_a_son_billet(self):
        avant = self.env["bf.waiting.entry"].search_count([("room_id", "=", self.salle.id)])
        reponse = self._prendre(self.motif.id)
        self.assertEqual(reponse.status_code, 303)
        self.assertIn("/attente/billet/", reponse.headers["Location"])
        entrees = self.env["bf.waiting.entry"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(len(entrees), avant + 1)
        neuve = entrees.sorted("id")[-1]
        self.assertEqual(neuve.service_id, self.motif)
        self.assertEqual(neuve.source, "libre")
        self.assertTrue(neuve.label.startswith("A-"),
                        "personne ne choisit ce qui s'affiche sur l'écran public")

    def test_un_motif_reserve_au_comptoir_est_refuse(self):
        reponse = self._prendre(self.motif_interne.id)
        self.assertEqual(reponse.status_code, 303)
        self.assertIn("erreur=motif", reponse.headers["Location"])

    def test_un_motif_d_une_autre_salle_est_refuse(self):
        ailleurs = self.env["bf.waiting.room"].create({"name": "Ailleurs"})
        motif = self.env["bf.waiting.service"].create(
            {"name": "Chez eux", "room_id": ailleurs.id}
        )
        self.env.flush_all()
        reponse = self._prendre(motif.id)
        self.assertIn("erreur=motif", reponse.headers["Location"])

    def test_une_salle_fermee_n_affiche_pas_le_formulaire(self):
        self.env["bf.waiting.hours"].create({
            "room_id": self.salle.id, "dayofweek": "0",
            "hour_from": 3.0, "hour_to": 3.5,
        })
        self.env.flush_all()
        page = self.url_open(f"/attente/inscription/{self.salle.checkin_token}")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('name="csrf_token"', page.content.decode())

    def test_une_salle_qui_ferme_entre_temps_refuse_l_envoi(self):
        """La vraie garde est au SERVEUR, pas dans le gabarit.

        Quelqu'un qui a ouvert la page pendant l'ouverture et qui envoie son
        formulaire après la fermeture ne doit pas entrer dans la file.
        """
        jeton = self.salle.checkin_token
        page = self.url_open(f"/attente/inscription/{jeton}")
        lignes = [l for l in page.content.decode().splitlines()
                  if 'name="csrf_token"' in l]
        csrf = lignes[0].split('value="')[1].split('"')[0]

        self.env["bf.waiting.hours"].create({
            "room_id": self.salle.id, "dayofweek": "0",
            "hour_from": 3.0, "hour_to": 3.5,
        })
        self.env.flush_all()
        avant = self.env["bf.waiting.entry"].search_count([("room_id", "=", self.salle.id)])
        reponse = self.url_open(
            f"/attente/inscription/{jeton}",
            data={"csrf_token": csrf, "motif_id": str(self.motif.id)},
            allow_redirects=False,
        )
        self.assertIn("erreur=fermee", reponse.headers["Location"])
        self.assertEqual(
            self.env["bf.waiting.entry"].search_count([("room_id", "=", self.salle.id)]),
            avant, "rien n'a été écrit",
        )

    # --- Le billet personnel ------------------------------------------------

    def test_le_billet_ne_montre_que_sa_propre_place(self):
        """⚠️ L'essai met vraiment quelqu'un À L'ÉTAT APPELÉ.

        La première version ne le faisait pas : elle prouvait l'absence de
        fuite dans le seul cas où il n'y avait rien à faire fuir. Une
        lecture hostile du code l'a relevé.
        """
        devant = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        mienne = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        devant.action_appeler()
        self.env.flush_all()
        reponse = self.url_open(f"/attente/billet/{mienne.access_token}/etat")
        self.assertEqual(reponse.status_code, 200)
        etat = json.loads(reponse.content)
        self.assertEqual(etat["etiquette"], mienne.label)
        self.assertEqual(etat["rang"], 1)
        self.assertEqual(etat["appel"], devant.label,
                         "en mode billet, l'appel se dit : un billet ne désigne personne")

    def test_en_etiquette_libre_le_billet_ne_dit_aucune_autre_etiquette(self):
        """🔴 Le défaut le plus grave de ce module.

        En étiquette libre, une étiquette peut être un nom. Servir l'appel en
        cours sur une page à jeton, c'est servir le nom d'une personne à un
        porteur distant que rien n'authentifie — alors que l'écran de la salle,
        lui, est dans la pièce.
        """
        salle = self.env["bf.waiting.room"].create(
            {"name": "Salle nominative", "label_mode": "libre"}
        )
        # Des étiquettes qui ressemblent à des noms sans en être : le dépôt
        # est public et son historique permanent.
        autre = self.env["bf.waiting.entry"].create(
            {"room_id": salle.id, "label": "Nom Complet"}
        )
        mienne = self.env["bf.waiting.entry"].create(
            {"room_id": salle.id, "label": "Autre Nom"}
        )
        autre.action_appeler()
        self.env.flush_all()
        etat = json.loads(
            self.url_open(f"/attente/billet/{mienne.access_token}/etat").content
        )
        self.assertEqual(etat["etiquette"], "Autre Nom")
        self.assertEqual(etat["appel"], "", "aucune autre étiquette ne sort")
        self.assertNotIn("Nom Complet", json.dumps(etat, ensure_ascii=False))

    def test_un_billet_clos_ne_sert_plus_l_etat_vivant(self):
        """Un jeton survit jusqu'à la purge. Il n'a plus rien à dire pour autant."""
        autre = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        mienne = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        mienne.action_terminer()
        autre.action_appeler()
        self.env.flush_all()
        etat = json.loads(
            self.url_open(f"/attente/billet/{mienne.access_token}/etat").content
        )
        self.assertEqual(etat["etat"], "done")
        self.assertEqual(etat["appel"], "", "une visite close ne suit plus la salle")
        self.assertFalse(etat["attente"]["affichee"])
        self.assertNotIn(autre.label, json.dumps(etat))

    def test_l_inscription_libre_attribue_un_billet_meme_en_etiquette_libre(self):
        """🔴 Sans ça, la route publique tombait en erreur serveur.

        `label` est obligatoire ; en étiquette libre, rien ne l'attribuait, et
        l'inscription libre n'a personne à qui demander. Personne ne doit non
        plus pouvoir choisir ce qui s'affichera sur un écran public.
        """
        salle = self.env["bf.waiting.room"].create({
            "name": "Libre et nominative",
            "label_mode": "libre",
            "self_checkin": True,
        })
        self.env.flush_all()
        reponse = self._prendre(jeton=salle.checkin_token)
        self.assertEqual(reponse.status_code, 303)
        entree = self.env["bf.waiting.entry"].search([("room_id", "=", salle.id)])
        self.assertEqual(len(entree), 1)
        self.assertTrue(entree.label.startswith("A-"), entree.label)

    def test_l_etat_ne_porte_aucun_identifiant_de_personne(self):
        """⚠️ On regarde le média FICHIER, celui dont l'adresse porte un numéro.

        La première version n'employait qu'un média texte, dont l'adresse est
        vide : elle prouvait la garantie dans le seul cas où il n'y avait rien
        à montrer. Ce qui doit être vrai, c'est qu'aucun identifiant de
        PERSONNE ne sort — le numéro d'un média n'en est pas un.
        """
        self.env["bf.waiting.media"].create({
            "name": "Affiche", "room_id": self.salle.id, "media_type": "image",
            "content": b"iVBORw0KGgo=", "filename": "a.png",
        })
        entree = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.env.flush_all()
        brut = self.url_open(f"/attente/{self.salle.access_token}/etat").content.decode()
        etat = json.loads(brut)
        self.assertEqual(len(etat["medias"]), 1)
        self.assertNotIn("id", etat["medias"][0])
        self.assertNotIn(str(entree.id), [str(v) for v in etat["medias"][0].values()])
        self.assertNotIn("arrived_at", brut)
        self.assertNotIn(entree.access_token, brut,
                         "le jeton d'un billet ne sort jamais par l'écran")

    def test_un_jeton_de_billet_inconnu_ne_dit_rien(self):
        self.assertEqual(self.url_open("/attente/billet/" + "z" * 24).status_code, 404)

    def test_le_billet_annonce_quand_c_est_a_vous(self):
        mienne = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        poste = self.env["bf.waiting.station"].create(
            {"name": "Bureau 1", "room_id": self.salle.id, "public_name": "Bureau bleu"}
        )
        mienne.station_id = poste
        mienne.action_appeler()
        self.env.flush_all()
        etat = json.loads(self.url_open(f"/attente/billet/{mienne.access_token}/etat").content)
        self.assertEqual(etat["etat"], "called")
        self.assertEqual(etat["poste"], "Bureau bleu")

    def test_le_billet_dit_que_la_visite_est_close(self):
        mienne = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        mienne.action_terminer()
        self.env.flush_all()
        etat = json.loads(self.url_open(f"/attente/billet/{mienne.access_token}/etat").content)
        self.assertEqual(etat["etat"], "done")

    def test_aucun_des_deux_jetons_ne_voyage_dans_l_etat(self):
        """🔴 Deux fuites de jeton, réunies en un essai.

        Le QR affiché dans la salle se photographie du trottoir : s'il portait
        le jeton de l'écran, celui qui le scanne emporterait la file. Et si
        l'état de l'écran portait l'adresse du QR, quiconque a le lien de
        l'écran y lirait le jeton d'ÉCRITURE. L'image est donc servie par une
        route bornée au jeton de l'écran, et aucun des deux jetons ne sort.
        """
        self.env.flush_all()
        brut = self.url_open(f"/attente/{self.salle.access_token}/etat").content.decode()
        etat = json.loads(brut)
        self.assertEqual(etat["qr"], f"/attente/{self.salle.access_token}/qr")
        self.assertNotIn(self.salle.checkin_token, brut,
                         "le jeton d'écriture ne quitte jamais le serveur")

    def test_la_route_du_QR_rend_une_image_et_rien_d_autre(self):
        self.env.flush_all()
        reponse = self.url_open(f"/attente/{self.salle.access_token}/qr")
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.headers["Content-Type"], "image/png")
        self.assertEqual(reponse.content[:8], b"\x89PNG\r\n\x1a\n")
        self.assertNotIn(self.salle.checkin_token.encode(), reponse.content[:2048])

    def test_sans_inscription_libre_il_n_y_a_pas_de_QR(self):
        salle = self.env["bf.waiting.room"].create({"name": "Sans QR du tout"})
        self.env.flush_all()
        self.assertEqual(
            self.url_open(f"/attente/{salle.access_token}/qr").status_code, 404)

    def test_le_jeton_de_l_ecran_n_ouvre_pas_l_inscription(self):
        self.env.flush_all()
        self.assertEqual(
            self.url_open(f"/attente/inscription/{self.salle.access_token}").status_code,
            404,
        )

    def test_le_jeton_d_inscription_n_ouvre_pas_l_ecran(self):
        self.env.flush_all()
        self.assertEqual(
            self.url_open(f"/attente/{self.salle.checkin_token}").status_code, 404
        )

    def test_les_deux_jetons_se_regenerent_separement(self):
        ecran, qr = self.salle.access_token, self.salle.checkin_token
        self.salle.action_regenerer_jeton_inscription()
        self.assertEqual(self.salle.access_token, ecran, "l'écran ne tombe pas")
        self.assertNotEqual(self.salle.checkin_token, qr)

    def test_un_double_appui_ne_prend_pas_deux_billets(self):
        """Un téléphone renvoie souvent le formulaire deux fois."""
        avant = self.env["bf.waiting.entry"].search_count([("room_id", "=", self.salle.id)])
        premiere = self._prendre(self.motif.id)
        seconde = self._prendre(self.motif.id)
        self.assertEqual(premiere.headers["Location"], seconde.headers["Location"],
                         "le second envoi retombe sur le billet déjà pris")
        self.assertEqual(
            self.env["bf.waiting.entry"].search_count([("room_id", "=", self.salle.id)]),
            avant + 1, "une seule présence créée",
        )

    def test_une_salle_archivee_eteint_aussi_ses_billets(self):
        salle = self.env["bf.waiting.room"].create({"name": "À fermer"})
        entree = self.env["bf.waiting.entry"].create({"room_id": salle.id})
        jeton = entree.access_token
        self.env.flush_all()
        self.assertEqual(self.url_open(f"/attente/billet/{jeton}").status_code, 200)
        salle.active = False
        self.env.flush_all()
        self.assertEqual(self.url_open(f"/attente/billet/{jeton}").status_code, 404,
                         "un écran éteint n'a pas de billets vivants")

    def test_le_billet_annonce_SON_poste_et_pas_celui_du_dernier_appel(self):
        """🔴 Un défaut fonctionnel.

        `poste` venait de la personne appelée le plus récemment dans la salle.
        Dès qu'un second appel suivait le sien, la page envoyait la personne au
        bureau de quelqu'un d'autre.
        """
        bureau1 = self.env["bf.waiting.station"].create(
            {"name": "B1", "room_id": self.salle.id, "public_name": "Bureau 1"})
        bureau2 = self.env["bf.waiting.station"].create(
            {"name": "B2", "room_id": self.salle.id, "public_name": "Bureau 2"})
        mienne = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        autre = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        mienne.station_id = bureau1
        mienne.action_appeler()
        autre.station_id = bureau2
        autre.action_appeler()
        # Deux appels dans la même seconde : on écarte les dates pour que
        # l'essai porte sur le comportement, pas sur l'ordre d'insertion.
        mienne.called_at = fields.Datetime.now() - timedelta(minutes=2)
        self.env.flush_all()
        etat = json.loads(
            self.url_open(f"/attente/billet/{mienne.access_token}/etat").content
        )
        self.assertEqual(etat["poste"], "Bureau 1", "SON poste, pas le dernier appelé")
        self.assertEqual(etat["poste_appel"], "Bureau 2")

    def test_le_plafond_d_ecriture_finit_par_refuser(self):
        """Le plafond existe : encore faut-il qu'un essai le touche."""
        derniere = None
        for _ in range(8):
            derniere = self._prendre(self.motif.id)
            # On force un nouveau billet à chaque tour : sans ça, c'est la
            # garde du double appui qui répondrait, pas le plafond.
            self.env["bf.waiting.entry"].search(
                [("room_id", "=", self.salle.id)]).write({"state": "done"})
            try:
                del self.opener.cookies["session_id"]
            except Exception:  # noqa: BLE001
                pass
        self.assertIn("erreur=plafond", derniere.headers["Location"])

    def test_le_plafond_de_lecture_separe_vraiment_les_salles(self):
        """⚠️ L'essai SATURE la première salle avant d'interroger la seconde.

        La première version se contentait d'ouvrir deux salles et de vérifier
        un 200 : elle serait passée à l'identique si le plafond avait ignoré le
        jeton. Un essai qui ne met rien en situation ne prouve rien.
        """
        autre = self.env["bf.waiting.room"].create({"name": "Salle voisine"})
        self.env.flush_all()
        for _ in range(245):
            self.url_open(f"/attente/{self.salle.access_token}/etat")
        sature = self.url_open(f"/attente/{self.salle.access_token}/etat")
        self.assertEqual(sature.status_code, 429, "la première salle est saturée")
        voisine = self.url_open(f"/attente/{autre.access_token}/etat")
        self.assertEqual(voisine.status_code, 200,
                         "la salle d'à côté n'a pas à s'éteindre avec elle")

    def test_des_jetons_invalides_n_eteignent_pas_les_ecrans_valides(self):
        """🔴 Le garde-fou qui éteignait le produit qu'il protégeait.

        Une version comptait les échecs par adresse et refusait ENSUITE toute
        requête de cette adresse, jeton valide compris. « Régénérer le lien »
        le déclenchait à coup sûr : un écran resté ouvert sur l'ancien jeton
        sonde toutes les cinq secondes, soit douze échecs par minute, et
        derrière un mandataire inverse toutes les salles partagent une adresse.
        Ce qui borne le tâtonnement, c'est l'entropie du jeton, pas un compteur.
        """
        for i in range(40):
            self.url_open("/attente/" + f"z{i:031d}")
        self.assertEqual(
            self.url_open(f"/attente/{self.salle.access_token}").status_code, 200,
            "un jeton valide ne paie jamais pour les échecs d'un autre")
        self.assertEqual(
            self.url_open(f"/attente/{self.salle.access_token}/etat").status_code, 200)

    def test_regenerer_le_lien_n_eteint_pas_les_autres_salles(self):
        """Le geste que la fiche promeut ne doit pas casser le voisinage."""
        voisine = self.env["bf.waiting.room"].create({"name": "Voisine"})
        ancien = self.salle.access_token
        self.salle.action_regenerer_jeton()
        self.env.flush_all()
        for _ in range(30):
            self.url_open(f"/attente/{ancien}/etat")
        self.assertEqual(
            self.url_open(f"/attente/{voisine.access_token}/etat").status_code, 200,
            "l'écran d'à côté continue de tourner")
        self.assertEqual(
            self.url_open(f"/attente/{self.salle.access_token}/etat").status_code, 200,
            "et le nouvel écran de la salle aussi")

    # --- Le QR sur l'écran --------------------------------------------------

    def test_l_ecran_porte_le_QR_quand_l_inscription_est_ouverte(self):
        self.env.flush_all()
        etat = json.loads(
            self.url_open(f"/attente/{self.salle.access_token}/etat").content
        )
        self.assertEqual(etat["qr"], f"/attente/{self.salle.access_token}/qr")

    def test_l_ecran_ne_porte_pas_de_QR_sans_inscription_libre(self):
        salle = self.env["bf.waiting.room"].create({"name": "Sans QR"})
        self.env.flush_all()
        etat = json.loads(self.url_open(f"/attente/{salle.access_token}/etat").content)
        self.assertEqual(etat["qr"], "")
