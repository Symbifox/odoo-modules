"""Les heures d'ouverture, et l'alerte quand l'attente déborde.

Une salle sans plage déclarée est toujours ouverte : c'est l'état d'avant, et
personne ne doit voir son écran s'éteindre pour avoir installé une mise à jour.
"""

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHeures(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({
            "name": "Horaire", "tz": "America/Toronto", "service_minutes_declared": 10,
        })

    def _plage(self, jour, de, a):
        return self.env["bf.waiting.hours"].create({
            "room_id": self.salle.id, "dayofweek": str(jour),
            "hour_from": de, "hour_to": a,
        })

    def _le(self, iso):
        """Un instant UTC choisi pour tomber où l'on veut à Toronto."""
        return fields.Datetime.to_datetime(iso)

    # --- Ouverture ----------------------------------------------------------

    def test_sans_plage_la_salle_est_toujours_ouverte(self):
        self.assertTrue(self.salle._ouverte())
        self.assertIsNone(self.salle._fermeture())
        self.assertIsNone(self.salle._minutes_avant_fermeture())

    def test_une_plage_ouvre_et_ferme_a_l_heure_du_lieu(self):
        # Le lundi 15 juin 2026 : 13 h UTC = 9 h à Toronto.
        self._plage(0, 9.0, 17.0)
        self.assertTrue(self.salle._ouverte(self._le("2026-06-15 13:00:00")))
        self.assertFalse(self.salle._ouverte(self._le("2026-06-15 11:00:00")))  # 7 h
        self.assertFalse(self.salle._ouverte(self._le("2026-06-15 22:00:00")))  # 18 h

    def test_un_autre_jour_reste_ferme(self):
        self._plage(0, 9.0, 17.0)  # lundi seulement
        self.assertFalse(self.salle._ouverte(self._le("2026-06-16 13:00:00")))  # mardi

    def test_la_fermeture_et_le_reste_a_courir(self):
        self._plage(0, 9.0, 17.0)
        quand = self._le("2026-06-15 20:30:00")  # 16 h 30 à Toronto
        self.assertEqual(self.salle._fermeture(quand), 17.0)
        self.assertEqual(self.salle._minutes_avant_fermeture(quand), 30)

    def test_deux_plages_du_meme_jour_ne_se_chevauchent_pas(self):
        self._plage(0, 9.0, 12.0)
        self._plage(0, 13.0, 17.0)
        with self.assertRaises(ValidationError):
            self._plage(0, 11.0, 14.0)

    def test_une_plage_qui_finit_avant_de_commencer_est_refusee(self):
        with self.assertRaises(Exception):
            self._plage(0, 17.0, 9.0)

    # --- L'alerte -----------------------------------------------------------

    def test_sans_seuil_personne_n_est_alerte(self):
        for _ in range(6):
            self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.assertEqual(self.env["bf.waiting.room"]._cron_alerter_attente(), 0)

    def test_le_seuil_franchi_pose_une_activite(self):
        self.salle.write({
            "alert_minutes": 30,
            "alert_user_id": self.env.ref("base.user_admin").id,
        })
        for _ in range(6):
            self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.assertGreaterEqual(self.salle._estimation()["minutes"], 30)
        self.assertEqual(self.env["bf.waiting.room"]._cron_alerter_attente(), 1)
        activite = self.env["mail.activity"].search([
            ("res_model", "=", "bf.waiting.room"), ("res_id", "=", self.salle.id),
        ])
        self.assertEqual(len(activite), 1)
        self.assertIn("min", activite.summary)
        self.assertNotIn("Horaire", activite.summary,
                         "Odoo préfixe déjà le sujet avec le nom de la salle")

    def test_une_seule_alerte_par_jour(self):
        """Une file qui déborde tout l'après-midi ne pose pas vingt activités."""
        self.salle.write({
            "alert_minutes": 10,
            "alert_user_id": self.env.ref("base.user_admin").id,
        })
        for _ in range(4):
            self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.assertEqual(self.env["bf.waiting.room"]._cron_alerter_attente(), 1)
        self.assertEqual(self.env["bf.waiting.room"]._cron_alerter_attente(), 0)

    def test_une_salle_fermee_n_alerte_pas(self):
        """⚠️ La salle est VRAIMENT fermée : on ne fait pas mentir `_ouverte`.

        La première version remplaçait la méthode par un mensonge après avoir
        créé une plage qui ne servait alors à rien. On pose maintenant une
        plage qui ne couvre pas l'instant présent, et c'est le vrai calcul qui
        décide.
        """
        self.salle.write({
            "alert_minutes": 10,
            "alert_user_id": self.env.ref("base.user_admin").id,
        })
        maintenant = self.salle._maintenant()
        jour_ferme = str((maintenant.weekday() + 3) % 7)
        self._plage(int(jour_ferme), 9.0, 17.0)
        self.assertFalse(self.salle._ouverte(), "la salle doit être fermée maintenant")
        for _ in range(4):
            self.env["bf.waiting.entry"].create({"room_id": self.salle.id})
        self.assertEqual(self.env["bf.waiting.room"]._cron_alerter_attente(), 0)

    def test_le_modele_porte_le_mixin_d_activites(self):
        """🔴 Sans `mail.activity.mixin`, UNE activité sur ce modèle fait tomber
        tout le tableau des activités de l'addon OCA."""
        modele = self.env["ir.model"].search([("model", "=", "bf.waiting.room")])
        self.assertTrue(modele.is_mail_activity)
