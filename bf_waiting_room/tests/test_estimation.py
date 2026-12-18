"""Le moteur d'estimation, éprouvé sur ce qu'il refuse d'affirmer.

La moitié de ces essais portent sur le cas où le module ne sait pas : c'est
celui qui se casse en silence, parce qu'une estimation fausse ressemble
exactement à une estimation juste.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEstimation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({"name": "Salle Essai"})
        cls.poste = cls.env["bf.waiting.station"].create(
            {"name": "Poste 1", "room_id": cls.salle.id}
        )

    def _attendre(self, combien, salle=None):
        salle = salle or self.salle
        return self.env["bf.waiting.entry"].create([
            {"room_id": salle.id, "label": f"X-{i:02d}"} for i in range(combien)
        ])

    def _mesurer(self, combien, service_min, heure=None, jour=None):
        """Poser des passages mesurés sans passer par la file.

        On écrit la mesure agrégée directement : c'est elle que le moteur lit,
        et un essai qui passerait par les boutons mesurerait les boutons.
        """
        maintenant = self.salle._maintenant()  # heure du LIEU, comme le moteur
        stat = self.env["bf.waiting.stat"].create({
            "room_id": self.salle.id,
            "day": jour or maintenant.date(),
            "hour": maintenant.hour if heure is None else heure,
            "served_count": combien,
            "service_total": combien * service_min,
            "wait_total": combien * service_min,
        })
        return stat

    # --- Ce que le module refuse d'affirmer ---------------------------------

    def test_sans_base_ne_rend_pas_zero(self):
        """Aucune mesure, aucune durée déclarée : la réponse est « je ne sais pas ».

        ⚠️ C'est l'essai qui compte le plus. Rendre 0 serait indiscernable
        d'une salle vide, et l'écran annoncerait « sans attente » à quelqu'un
        qui a trois personnes devant lui.
        """
        self._attendre(3)
        resultat = self.salle._estimation()
        self.assertIsNone(resultat["minutes"])
        self.assertEqual(resultat["source"], "aucune")
        self.assertEqual(resultat["devant"], 3)

    def test_echantillon_trop_mince_retombe_sur_la_declaration(self):
        self.salle.service_minutes_declared = 10
        self._mesurer(4, 60)
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "declaree_salle")
        self.assertEqual(resultat["minutes"], 0)  # personne n'attend

    def test_echantillon_suffisant_prend_la_mesure(self):
        self.salle.service_minutes_declared = 10
        self._mesurer(5, 60)
        self._attendre(1)
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "mesuree_salle")
        self.assertEqual(resultat["echantillon"], 5)
        self.assertEqual(resultat["minutes"], 60)

    def test_sans_mesure_mais_avec_declaration(self):
        self.salle.service_minutes_declared = 12
        self._attendre(2)
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "declaree_salle")
        self.assertEqual(resultat["minutes"], 25)  # 24 arrondi à la tranche de 5

    # --- Le calcul lui-même -------------------------------------------------

    def test_les_postes_partagent_la_file(self):
        """Trois personnes devant, deux bureaux libres : on attend DIX minutes.

        🔴 Les deux formules courtes se trompent ici, et l'essai les tue toutes
        les deux. « ceil(3/2) × 10 » annonce 20. « 3 × 10 ÷ 2 » annonce 15. En
        vrai, les deux bureaux prennent les deux premières personnes, et à la
        dixième minute un bureau se libère pour la troisième pendant que
        l'autre prend celle qui arrive : dix minutes.
        """
        self.salle.service_minutes_declared = 10
        self.env["bf.waiting.station"].create({"name": "Poste 2", "room_id": self.salle.id})
        self._attendre(3)
        self.assertEqual(self.salle._estimation()["minutes"], 10)

    def test_un_passage_en_cours_retient_son_poste(self):
        """Un bureau occupé ne se libère pas tout de suite.

        Sans le reste du passage en cours, une salle dont les deux bureaux
        viennent de commencer annoncerait « sans attente » à qui arrive.
        """
        self.salle.service_minutes_declared = 30
        en_cours = self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        en_cours.station_id = self.poste
        en_cours.action_commencer()
        self.assertEqual(self.salle._estimation()["minutes"], 30)
        # Vingt minutes plus tard, il ne reste que dix minutes à ce passage.
        en_cours.started_at = fields.Datetime.now() - timedelta(minutes=20)
        self.salle.invalidate_recordset()
        self.assertEqual(self.salle._estimation()["minutes"], 10)

    def test_les_motifs_ne_durent_pas_tous_pareil(self):
        """Deux motifs, deux durées : la file se chiffre motif par motif.

        C'est le coeur du lot : trois renouvellements de cinq minutes ne
        valent pas trois consultations de quarante, et une moyenne unique
        donnerait la même réponse aux deux files.
        """
        court = self.env["bf.waiting.service"].create({
            "name": "Renouvellement", "room_id": self.salle.id,
            "service_minutes_declared": 5,
        })
        long = self.env["bf.waiting.service"].create({
            "name": "Consultation", "room_id": self.salle.id,
            "service_minutes_declared": 40,
        })
        Entree = self.env["bf.waiting.entry"]
        Entree.create([
            {"room_id": self.salle.id, "service_id": court.id} for _ in range(3)
        ])
        self.assertEqual(self.salle._estimation()["minutes"], 15)
        self.salle.entry_ids.unlink()
        Entree.create([
            {"room_id": self.salle.id, "service_id": long.id} for _ in range(3)
        ])
        self.assertEqual(self.salle._estimation()["minutes"], 120)

    def test_la_source_rendue_est_la_moins_precise_employee(self):
        """Une file mixte n'est pas une estimation par motif, et le dit.

        Si un seul motif de la file retombe sur la moyenne de la salle,
        l'ensemble n'est plus mesuré par motif : l'écran n'a pas à laisser
        croire le contraire.
        """
        self.salle.service_minutes_declared = 10
        motif = self.env["bf.waiting.service"].create({
            "name": "Précis", "room_id": self.salle.id, "service_minutes_declared": 8,
        })
        self.env["bf.waiting.entry"].create({"room_id": self.salle.id, "service_id": motif.id})
        self.assertEqual(self.salle._estimation()["source"], "declaree_motif")
        self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.assertEqual(self.salle._estimation()["source"], "declaree_salle")

    def test_le_motif_mesure_bat_la_declaration_du_motif(self):
        motif = self.env["bf.waiting.service"].create({
            "name": "Mesuré", "room_id": self.salle.id, "service_minutes_declared": 45,
        })
        maintenant = self.salle._maintenant()  # heure du LIEU, comme le moteur
        self.env["bf.waiting.stat"].create({
            "room_id": self.salle.id, "service_id": motif.id,
            "day": maintenant.date(), "hour": maintenant.hour,
            "served_count": 6, "service_total": 6 * 12,
        })
        self.env["bf.waiting.entry"].create({"room_id": self.salle.id, "service_id": motif.id})
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "mesuree_motif")
        self.assertEqual(resultat["minutes"], 15)

    def test_un_poste_ferme_rallonge_l_attente(self):
        self.salle.service_minutes_declared = 10
        second = self.env["bf.waiting.station"].create(
            {"name": "Poste 2", "room_id": self.salle.id}
        )
        self._attendre(4)
        self.assertEqual(self.salle._estimation()["minutes"], 20)
        second.active = False
        self.assertEqual(self.salle._estimation()["minutes"], 40)

    def test_salle_sans_poste_declare_compte_un_poste(self):
        """Une salle qui n'a déclaré aucun poste sert quand même.

        Compter zéro poste diviserait par zéro ; l'ancienne version annonçait
        une attente infinie à une salle qui fonctionnait.
        """
        salle = self.env["bf.waiting.room"].create(
            {"name": "Sans poste", "service_minutes_declared": 10}
        )
        self._attendre(2, salle=salle)
        self.assertEqual(salle._estimation()["minutes"], 20)

    def test_l_arrondi_monte_par_tranche_de_cinq(self):
        self.salle.service_minutes_declared = 7
        self._attendre(1)
        self.assertEqual(self.salle._estimation()["minutes"], 10)

    def test_file_vide_rend_zero_et_non_l_inconnu(self):
        self.salle.service_minutes_declared = 10
        resultat = self.salle._estimation()
        self.assertEqual(resultat["minutes"], 0)
        self.assertEqual(resultat["source"], "declaree_salle")

    def test_l_heure_du_jour_prime_sur_la_moyenne_generale(self):
        """Une salle ne tourne pas au même rythme à 8 h et à 16 h.

        On pose une grosse moyenne à une autre heure et une petite à l'heure
        courante : le moteur doit lire celle de l'heure courante, même si
        l'autre pèse quatre fois plus lourd.
        """
        maintenant = self.salle._maintenant()  # heure du LIEU, comme le moteur
        autre_heure = (maintenant.hour + 3) % 24
        self._mesurer(20, 60, heure=autre_heure)
        self._mesurer(5, 6)
        self._attendre(1)
        self.assertEqual(self.salle._estimation()["minutes"], 10)  # 6 arrondi

    def test_une_mesure_trop_vieille_ne_compte_plus(self):
        self.salle.service_minutes_declared = 10
        vieux = (fields.Datetime.now() - timedelta(days=45)).date()
        self._mesurer(40, 90, jour=vieux)
        self._attendre(1)
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "declaree_salle")
        self.assertEqual(resultat["minutes"], 10)

    def test_toutes_heures_confondues_en_second_recours(self):
        """Faute d'assez de passages à cette heure-ci, on élargit avant d'abandonner."""
        maintenant = self.salle._maintenant()  # heure du LIEU, comme le moteur
        for decalage in (1, 2, 3, 4, 5):
            self._mesurer(2, 20, heure=(maintenant.hour + decalage) % 24)
        self._attendre(1)
        resultat = self.salle._estimation()
        self.assertEqual(resultat["source"], "mesuree_salle")
        self.assertEqual(resultat["minutes"], 20)
