"""Le passe-droit d'un gestionnaire, par lot et après coup.

Deux défauts du même passe-droit, mesurés en 18.0.3.3.3 :

* un gestionnaire (ou l'API sous l'admin) qui fait naître en UN appel deux
  événements à la même heure, pour la même conseillère, la réservait deux fois
  (attribution automatique ; à la main, 3.3.3 refusait par effet de bord). Le
  contrôle de chaque naissance ne voit pas la personne de l'autre événement,
  ajoutée seulement à la synchronisation, et les écritures de la
  synchronisation passaient par la porte « agenda » ;
* une réservation qu'un gestionnaire a placée sur un créneau pris, ce que les
  deux portes lui permettent, refusait ensuite tout enregistrement (ajouter un
  participant), même au gestionnaire : 3.3.3 n'écrit plus l'heure à la
  synchronisation, la porte « agenda » ne posait plus le drapeau, mais
  `resource_booking_ids`, écrit, rejouait le contrôle complet.
"""

from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestLotApiGestionnaire(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 9 h à 17 h tous les jours, en UTC.
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "9-17 essai", "tz": "UTC",
            "attendance_ids": [
                Command.create({
                    "name": f"J{d}", "dayofweek": str(d),
                    "hour_from": 9.0, "hour_to": 17.0, "day_period": "morning",
                })
                for d in range(7)
            ],
        })
        cls.conseillere = new_test_user(
            cls.env, login="conseillere_essai", name="Conseillère essai",
            email="conseillere_essai@essai.invalid", groups="base.group_user",
        )
        cls.resource = cls.env["resource.resource"].create({
            "name": "Conseillère essai", "resource_type": "user",
            "user_id": cls.conseillere.id, "calendar_id": cls.calendar.id, "tz": "UTC",
        })
        cls.combination = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set(cls.resource.ids)],
        })
        cls.booking_type = cls.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendar.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": cls.combination.id}),
            ],
        })
        cls.partner = cls.env["res.partner"].create({
            "name": "Cliente essai", "email": "cliente_essai@essai.invalid",
        })
        cls.invitee = cls.env["res.partner"].create({
            "name": "Invitée essai", "email": "invitee_essai@essai.invalid",
        })
        cls.gestionnaire = new_test_user(
            cls.env, login="gestionnaire_essai",
            groups="base.group_user,bf_booking.group_manager",
        )
        cls.employe = new_test_user(
            cls.env, login="employe_essai",
            groups="base.group_user,bf_booking.group_user",
        )

    def _heure(self, heure):
        return (fields.Datetime.now() + timedelta(days=3)).replace(
            hour=heure, minute=0, second=0, microsecond=0)

    def _reservation(self, env, auto):
        return env["resource.booking"].create({
            "type_id": self.booking_type.id,
            "partner_ids": [Command.set(self.partner.ids)],
            "combination_auto_assign": auto,
            "combination_id": False if auto else self.combination.id,
        })

    def _evenement(self, reservation, heure):
        debut = self._heure(heure)
        return {
            "name": f"Lot essai {heure} h",
            "start": debut, "stop": debut + timedelta(hours=1),
            "resource_booking_ids": [Command.set(reservation.ids)],
        }

    def _lot(self, env, auto, heures):
        Event = env["calendar.event"]
        return Event.create([
            self._evenement(self._reservation(env, auto), heure) for heure in heures
        ])

    # --- Le lot -----------------------------------------------------------

    def test_lot_attribution_automatique_meme_heure_refuse(self):
        with self.assertRaises(ValidationError):
            self._lot(self.env(user=self.gestionnaire), True, (10, 10))

    def test_lot_a_la_main_meme_heure_refuse(self):
        with self.assertRaises(ValidationError):
            self._lot(self.env(user=self.gestionnaire), False, (10, 10))

    def test_lot_api_sous_le_superutilisateur_refuse(self):
        with self.assertRaises(ValidationError):
            self._lot(self.env, True, (10, 10))

    def test_lot_sans_conflit_accepte(self):
        """Le contrôle rejoué ne refuse pas ce qui tient : deux heures distinctes."""
        evenements = self._lot(self.env(user=self.gestionnaire), True, (10, 12))
        self.assertEqual(len(evenements), 2)
        for evenement in evenements:
            self.assertIn(self.conseillere.partner_id, evenement.partner_ids)
            self.assertEqual(
                evenement.resource_booking_ids.combination_id, self.combination)

    def test_porte_fiche_garde_son_passe_droit_sur_un_lot(self):
        """Écrire l'heure de deux réservations d'un coup, sur le même créneau :
        les deux événements naissent dans UN appel, sous le drapeau de la fiche.
        Voulu : le passe-droit de la fiche reste.
        """
        env = self.env(user=self.gestionnaire)
        reservations = self._reservation(env, False) | self._reservation(env, False)
        reservations.write({"start": self._heure(10)})
        self.assertEqual(len(reservations.meeting_id), 2)

    # --- Après coup -------------------------------------------------------

    def _forcee_par_la_fiche(self):
        """Une réservation que le gestionnaire place sur un créneau déjà pris."""
        env = self.env(user=self.gestionnaire)
        premiere = self._reservation(env, False)
        premiere.write({"start": self._heure(10)})
        forcee = self._reservation(env, False)
        forcee.write({"start": self._heure(10)})
        self.assertTrue(forcee.meeting_id)
        return forcee

    def test_reservation_forcee_puis_editee_par_le_gestionnaire(self):
        forcee = self._forcee_par_la_fiche()
        forcee.write({"partner_ids": [Command.link(self.invitee.id)]})
        self.assertIn(self.invitee, forcee.meeting_id.partner_ids)

    def test_reservation_glissee_puis_editee_par_le_gestionnaire(self):
        env = self.env(user=self.gestionnaire)
        self._lot(env, False, (10,))
        glissee = self._lot(env, False, (12,))
        glissee.write({"start": self._heure(10), "stop": self._heure(11)})
        reservation = glissee.resource_booking_ids.with_user(self.gestionnaire)
        reservation.write({"partner_ids": [Command.link(self.invitee.id)]})
        self.assertIn(self.invitee, glissee.partner_ids)

    def test_reservation_forcee_reste_refusee_a_un_employe(self):
        """Le passe-droit de la synchronisation est celui d'un gestionnaire :
        un employé qui enregistre une réservation forcée est refusé, comme en
        18.0.3.3.2.
        """
        forcee = self._forcee_par_la_fiche()
        forcee.message_subscribe(partner_ids=self.employe.partner_id.ids)
        with self.assertRaisesRegex(ValidationError, "créneau non libre"):
            forcee.with_user(self.employe).write(
                {"partner_ids": [Command.link(self.invitee.id)]})
