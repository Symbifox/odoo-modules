"""Les gestes du comptoir : appeler le suivant, rappeler, clore la journée.

Ce sont les trois gestes répétés des dizaines de fois par jour. Ils touchent
tous la mesure, et c'est là qu'ils se cassent : un rappel qui oublie de
déplier la mesure compte la même personne deux fois.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestComptoir(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({
            "name": "Comptoir", "service_minutes_declared": 10,
        })
        cls.poste = cls.env["bf.waiting.station"].create(
            {"name": "Guichet 1", "room_id": cls.salle.id}
        )

    def _entree(self, **vals):
        vals.setdefault("room_id", self.salle.id)
        return self.env["bf.waiting.entry"].create(vals)

    # --- Appeler le suivant -------------------------------------------------

    def test_appeler_le_suivant_prend_le_premier_de_la_file(self):
        premiere = self._entree(label="A-01")
        seconde = self._entree(label="A-02")
        self.poste.action_appeler_suivant()
        self.assertEqual(premiere.state, "called")
        self.assertEqual(premiere.station_id, self.poste)
        self.assertTrue(premiere.called_at, "l'appel écrit son heure")
        self.assertEqual(seconde.state, "waiting")

    def test_le_poste_nomme_la_presence_qu_il_sert_par_son_etiquette(self):
        entree = self._entree()
        self.poste.action_appeler_suivant()
        self.assertTrue(entree.label)
        self.assertEqual(self.poste.entry_id.display_name, entree.label,
                         "un poste nomme sa présence par l'étiquette, jamais « modèle,id »")

    def test_appeler_le_suivant_respecte_l_urgence(self):
        self._entree(label="A-01")
        urgente = self._entree(label="A-02", priority="1")
        self.poste.action_appeler_suivant()
        self.assertEqual(urgente.state, "called")

    def test_un_poste_occupe_refuse_d_appeler(self):
        """🔴 Survivante de la passe de mutations : la garde doit refuser AVANT
        d'écrire.

        Retirer la garde ne tuait aucun essai, parce que la contrainte de base
        rattrapait le coup — et `ValidationError` étant une sorte de
        `UserError` en Odoo 18, l'essai passait sans rien distinguer. Sauf que
        la contrainte ne se déclenche qu'au vidage, après que la présence a
        déjà changé de poste. On exige donc le refus de la GARDE.
        """
        self._entree()
        self.poste.action_appeler_suivant()
        self._entree()
        self.poste.invalidate_recordset()
        with self.assertRaises(UserError) as capture:
            self.poste.action_appeler_suivant()
        self.assertNotIsInstance(
            capture.exception, ValidationError,
            "c'est la garde du poste qui doit refuser, pas la contrainte après coup",
        )

    def test_un_poste_ferme_refuse_d_appeler(self):
        self._entree()
        self.poste.active = False
        with self.assertRaises(UserError):
            self.poste.action_appeler_suivant()

    def test_appeler_dans_une_salle_vide_le_dit(self):
        with self.assertRaises(UserError):
            self.poste.action_appeler_suivant()

    # --- Remettre en file ---------------------------------------------------

    def test_un_absent_rappele_reprend_sa_place_a_son_heure_d_arrivee(self):
        arrivee = fields.Datetime.now() - timedelta(minutes=40)
        entree = self._entree(arrived_at=arrivee)
        entree.action_appeler()
        entree.action_absente()
        self.assertEqual(entree.state, "no_show")
        entree.action_remettre_en_file()
        self.assertEqual(entree.state, "waiting")
        self.assertEqual(entree.arrived_at, arrivee,
                         "elle a vraiment attendu tout ce temps")
        self.assertFalse(entree.called_at)
        self.assertEqual(entree.recall_count, 1)

    def test_un_rappel_ne_compte_pas_la_personne_deux_fois(self):
        """🔴 Sans déplier la mesure, le taux d'abandon grossit à chaque rappel."""
        entree = self._entree()
        entree.action_absente()
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(stat.left_count, 1)
        entree.action_remettre_en_file()
        self.assertEqual(stat.left_count, 0, "la mesure a été dépliée")
        self.assertFalse(entree.stat_folded)
        entree.action_terminer()
        self.assertEqual(stat.served_count, 1)
        self.assertEqual(stat.left_count, 0)

    def test_une_presence_terminee_ne_se_remet_pas_en_file(self):
        entree = self._entree()
        entree.action_terminer()
        with self.assertRaises(UserError):
            entree.action_remettre_en_file()

    # --- Clore la journée ---------------------------------------------------

    def test_clore_la_journee_solde_ce_qui_reste_ouvert(self):
        attend = self._entree()
        appelee = self._entree()
        appelee.action_appeler()
        servie = self._entree()
        servie.action_commencer()
        close = self._entree()
        close.action_terminer()

        combien = self.salle.action_clore_la_journee()
        self.assertEqual(combien, 3)
        for entree in (attend, appelee, servie):
            self.assertEqual(entree.state, "left")
        self.assertEqual(close.state, "done")
        stats = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(sum(stats.mapped("left_count")), 3)
        self.assertEqual(sum(stats.mapped("served_count")), 1)

    def test_clore_une_journee_deja_close_ne_compte_rien(self):
        self._entree().action_terminer()
        self.assertEqual(self.salle.action_clore_la_journee(), 0)
