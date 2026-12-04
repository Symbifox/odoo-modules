# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Disponibilité : R13 à R15, R24, R26, R27, sections 6 et 7.2, et le piège
de ``_leave_intervals_batch``."""

from datetime import date, time, timedelta
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.bf_booking.models.resource_booking import _availability_is_fitting
from odoo.addons.bf_booking.models.resource_booking_combination import (
    ResourceBookingCombination as CombinaisonCoeur,
)
from odoo.addons.bf_booking.models.resource_calendar import (
    ResourceCalendar as HoraireCoeur,
)
from odoo.addons.bf_booking.models.resource_calendar import (
    ResourceResource as RessourceCoeur,
)

from .common import Coeur, CoeurCase, aware


@tagged("post_install", "-at_install", "bf_booking")
class TestDisponibilite(CoeurCase):
    # -- R13 ----------------------------------------------------------------

    def test_r13_le_creneau_tient_dans_un_bloc_soude(self):
        rien = self.env["resource.calendar.attendance"]
        bloc = [
            (aware(2030, 1, 7, 9), aware(2030, 1, 7, 10), rien),
            (aware(2030, 1, 7, 10), aware(2030, 1, 7, 11), rien),
        ]
        self.assertTrue(
            _availability_is_fitting(
                bloc, aware(2030, 1, 7, 9, 30), aware(2030, 1, 7, 10, 30)
            )
        )
        trou = [bloc[0], (aware(2030, 1, 7, 10, 5), aware(2030, 1, 7, 11), rien)]
        self.assertFalse(
            _availability_is_fitting(
                trou, aware(2030, 1, 7, 9, 30), aware(2030, 1, 7, 10, 30)
            )
        )
        fin_de_jour = aware(2030, 1, 7, 0).replace(
            hour=23, minute=59, second=59, microsecond=999999
        )
        nuit = [
            (aware(2030, 1, 7, 20), fin_de_jour, rien),
            (aware(2030, 1, 8, 0), aware(2030, 1, 8, 2), rien),
        ]
        self.assertTrue(
            _availability_is_fitting(nuit, aware(2030, 1, 7, 23), aware(2030, 1, 8, 1))
        )

    # -- R14 ----------------------------------------------------------------

    def _espionner_combinaisons(self):
        vus = []
        original = CombinaisonCoeur._get_intervals
        modele = type(self.env["resource.booking.combination"])
        appel_courant = modele._get_intervals

        def espion(records, start_dt, end_dt):
            vus.append((records, dict(records.env.context)))
            return appel_courant(records, start_dt, end_dt)

        self.assertTrue(original)
        return vus, patch.object(modele, "_get_intervals", espion)

    def test_r14_contexte_et_combinaisons_analysees(self):
        booking = self._reservation(self.lundi)
        debut, fin = aware(2030, 1, 7, 8), aware(2030, 1, 7, 18)
        vus, espion = self._espionner_combinaisons()
        with espion:
            booking._get_intervals(debut, fin)
            self.assertEqual(vus[-1][0], booking.combination_id)
            self.assertEqual(vus[-1][1]["analyzing_booking"], booking.id)
            self.assertTrue(vus[-1][1]["exclude_public_holidays"])
            booking._get_intervals(debut, fin, combination=self.combi_b)
            self.assertEqual(vus[-1][0], self.combi_b)
            # Sans combinaison : l'union de celles du type, archivées comprises.
            self.combi_b.active = False
            neuve = self.Booking.new({"type_id": self.type.id})
            neuve._get_intervals(debut, fin)
            self.assertEqual(vus[-1][0], self.combi_a | self.combi_b)
            self.assertEqual(vus[-1][1]["analyzing_booking"], -1)
            en_saisie = self.Booking.new({"duration": 2.0}, origin=booking)
            en_saisie._get_intervals(debut, fin)
            self.assertEqual(vus[-1][1]["analyzing_booking"], booking.id)

    def test_r14_le_contexte_voyage_jusqu_aux_heures_du_type(self):
        vus = []
        modele = type(self.env["resource.calendar"])
        original = modele._work_intervals_batch

        def espion(records, *args, **kwargs):
            vus.append((records, dict(records.env.context)))
            return original(records, *args, **kwargs)

        neuve = self.Booking.new({"type_id": self.type.id})
        with patch.object(modele, "_work_intervals_batch", espion):
            neuve._get_intervals(aware(2030, 1, 7, 8), aware(2030, 1, 7, 18))
        du_type = [c for r, c in vus if r == self.horaire]
        self.assertTrue(du_type)
        self.assertEqual(du_type[0]["analyzing_booking"], -1)

    def test_r14_heures_du_type_et_sans_type(self):
        type_bureau = self._type("Type bureau R14", self.horaire_bureau, [self.combi_a])
        neuve = self.Booking.new({"type_id": type_bureau.id})
        dispo = neuve._get_intervals(aware(2030, 1, 7, 0), aware(2030, 1, 8, 0))
        self.assertTrue(
            _availability_is_fitting(dispo, aware(2030, 1, 7, 9), aware(2030, 1, 7, 17))
        )
        self.assertFalse(
            _availability_is_fitting(
                dispo, aware(2030, 1, 7, 17), aware(2030, 1, 7, 18)
            )
        )
        sans_type = self.Booking.new({})
        self.assertFalse(
            list(sans_type._get_intervals(aware(2030, 1, 7, 0), aware(2030, 1, 8, 0)))
        )

    # -- R15 ----------------------------------------------------------------

    def test_r15_creneaux_offerts(self):
        type_bureau = self._type("Type bureau R15", self.horaire_bureau, [self.combi_a])
        neuve = self.Booking.new({"type_id": type_bureau.id, "duration": 1.0})
        creneaux = Coeur._get_available_slots(
            neuve, aware(2030, 1, 7, 0), aware(2030, 1, 8, 0)
        )
        lundi = date(2030, 1, 7)
        self.assertEqual(list(creneaux), [lundi])
        self.assertEqual([d.hour for d in creneaux[lundi]], list(range(9, 17)))
        self.assertTrue(all(d.tzinfo for d in creneaux[lundi]))
        # Le plancher : on avance depuis le début du bloc, on garde ce qui le suit.
        creneaux = Coeur._get_available_slots(
            neuve, aware(2030, 1, 7, 10, 30), aware(2030, 1, 8, 0)
        )
        self.assertEqual([d.hour for d in creneaux[lundi]], list(range(11, 17)))
        # Un pas d'une demi-heure, une durée de deux heures.
        type_bureau.slot_duration = 0.5
        neuve = self.Booking.new({"type_id": type_bureau.id, "duration": 2.0})
        creneaux = Coeur._get_available_slots(
            neuve, aware(2030, 1, 7, 0), aware(2030, 1, 8, 0)
        )
        self.assertEqual(len(creneaux[lundi]), 13)
        self.assertEqual(creneaux[lundi][-1].time(), time(15, 0))

    def test_r15_le_preavis_releve_le_plancher(self):
        self.type.modifications_deadline = 48
        neuve = self.Booking.new({"type_id": self.type.id, "duration": 1.0})
        maintenant = self.maintenant()
        creneaux = Coeur._get_available_slots(
            neuve,
            aware(*maintenant.timetuple()[:6]) - timedelta(days=1),
            aware(*maintenant.timetuple()[:6]) + timedelta(days=4),
        )
        premier = min(d for jour in creneaux.values() for d in jour)
        self.assertGreaterEqual(
            premier.replace(tzinfo=None), maintenant + timedelta(hours=48)
        )

    # -- R24 ----------------------------------------------------------------

    def test_r24_base_de_la_disponibilite_des_combinaisons(self):
        debut, fin = aware(2030, 1, 7, 0), aware(2030, 1, 8, 0)
        deux = self.combi_a | self.combi_b
        intervalles = list(CombinaisonCoeur._get_intervals(deux, debut, fin))
        self.assertTrue(intervalles)
        self.assertTrue(all(i[2] == deux for i in intervalles), "le jeu entier")
        imposee = self.env["resource.booking.combination"].create(
            {
                "resource_ids": [Command.set(self.ressource_a.ids)],
                "forced_calendar_id": self.horaire_bureau.id,
            }
        )
        dispo = CombinaisonCoeur._get_intervals(imposee, debut, fin)
        self.assertTrue(
            _availability_is_fitting(dispo, aware(2030, 1, 7, 9), aware(2030, 1, 7, 17))
        )
        self.assertFalse(
            _availability_is_fitting(
                dispo, aware(2030, 1, 7, 18), aware(2030, 1, 7, 19)
            )
        )
        sans_horaire = self.env["resource.resource"].create(
            {
                "name": "Sans horaire R24",
                "resource_type": "material",
                "calendar_id": False,
            }
        )
        vide = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(sans_horaire.ids)]}
        )
        self.assertFalse(list(CombinaisonCoeur._get_intervals(vide, debut, fin)))
        vus = []
        modele = type(self.env["resource.calendar"])
        original = modele._work_intervals_batch

        def espion(records, *args, **kwargs):
            vus.append(dict(records.env.context))
            return original(records, *args, **kwargs)

        with patch.object(modele, "_work_intervals_batch", espion):
            CombinaisonCoeur._get_intervals(self.combi_a, debut, fin)
        self.assertTrue(vus and vus[0].get("exclude_public_holidays"))

    # -- R26, R27 -------------------------------------------------------------

    def test_r26_priorite_des_combinaisons(self):
        combis = self.type._get_combinations_priorized()
        self.assertEqual(combis, self.combi_a | self.combi_b)
        self.assertEqual(combis[0], self.combi_a)
        self.type.combination_rel_ids.filtered(
            lambda r: r.combination_id == self.combi_b
        ).sequence = 0
        self.assertEqual(self.type._get_combinations_priorized()[0], self.combi_b)
        self.combi_a.active = False
        self.assertIn(
            self.combi_a, self.type._get_combinations_priorized(), "archivée comprise"
        )
        self.type.combination_assignment = "random"
        tirages = []

        def melanger(liste):
            tirages.append(list(liste))
            liste.reverse()

        with patch("random.shuffle", melanger):
            premier = self.type._get_combinations_priorized()
            self.type._get_combinations_priorized()
        self.assertEqual(len(tirages), 2, "un tirage à chaque appel")
        self.assertEqual(premier.ids, list(reversed(tirages[0])))
        self.assertEqual(set(premier.ids), set((self.combi_a | self.combi_b).ids))

    def test_r27_le_type_repasse_le_controle(self):
        self._reservation(self.lundi.replace(hour=20))
        with self.assertRaises(ValidationError):
            self.type.resource_calendar_id = self.horaire_bureau

    def test_r5_type_sans_relation_d_horaire_par_defaut(self):
        type_neuf = self.env["resource.booking.type"].create({"name": "Défauts essai"})
        self.assertEqual(
            type_neuf.resource_calendar_id, self.env.company.resource_calendar_id
        )
        self.assertEqual(type_neuf.combination_assignment, "random")
        self.assertEqual((type_neuf.duration, type_neuf.slot_duration), (0.5, 0.5))
        self.assertEqual(type_neuf.modifications_deadline, 24)
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            type_neuf.duration = 0
            type_neuf.flush_recordset()

    def test_type_action_reservations(self):
        self.type.write({"slot_duration": 0.25, "requester_advice": "Conseil essai"})
        contexte = self.type.action_open_bookings()["context"]
        self.assertEqual(contexte["default_type_id"], self.type.id)
        self.assertEqual(contexte["default_duration"], self.type.duration)
        self.assertEqual(contexte["default_description"], "Conseil essai")
        self.assertEqual(contexte["calendar_slot_duration"], "00:15")
        self._reservation()
        self.type.invalidate_recordset(["booking_count"])
        self.assertEqual(self.type.booking_count, 1)

    # -- 6.1, 6.3 ----------------------------------------------------------

    def test_6_1_combinaison(self):
        deux = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set((self.ressource_b | self.ressource_a).ids)]}
        )
        self.assertEqual(
            deux.name, f"{self.ressource_a.name} + {self.ressource_b.name}"
        )
        deux.forced_calendar_id = self.horaire_bureau
        self.assertIn(self.horaire_bureau.name, deux.name)
        self.assertNotEqual(
            deux.name, f"{self.ressource_a.name} + {self.ressource_b.name}"
        )
        self.assertEqual(self.combi_a.type_count, 1)
        self._reservation(self.lundi.replace(hour=20))
        self.combi_a.invalidate_recordset(["booking_count"])
        self.assertEqual(self.combi_a.booking_count, 1)
        with self.assertRaises(ValidationError):
            self.combi_a.forced_calendar_id = self.horaire_bureau
        action = self.combi_a.action_open_bookings()
        self.assertEqual(action["context"]["default_combination_id"], self.combi_a.id)
        self.assertIn(("combination_id", "=", self.combi_a.id), action["domain"])
        types = self.combi_a.action_open_resource_booking_types()
        self.assertEqual(types["res_model"], "resource.booking.type")
        champ = self.env["resource.booking.combination"]._fields["resource_ids"]
        self.assertTrue(champ.required)

    def test_6_3_relation_type_combinaison(self):
        rel = self.env["resource.booking.type.combination.rel"].create(
            {"type_id": self.type.id, "combination_id": self.combi_u.id}
        )
        self.assertEqual(rel.sequence, 100)
        self.assertEqual(rel.type_name, self.type.name)
        self.assertEqual(rel.display_name, self.combi_u.name)
        self.assertEqual(self.type.combination_rel_ids[-1], rel, "ordre par séquence")
        self.combi_u.unlink()
        self.assertFalse(rel.exists(), "suppression en cascade")

    # -- 7.2 -----------------------------------------------------------------

    def test_7_2_horaire_repasse_le_controle_des_confirmees(self):
        booking = self._reservation(self.lundi.replace(hour=20))
        booking.meeting_id.attendee_ids.write({"state": "accepted"})
        self.assertEqual(booking.state, "confirmed")
        lundi = self.horaire.attendance_ids.filtered(lambda a: a.dayofweek == "0")
        with self.assertRaises(ValidationError):
            self.horaire.attendance_ids = [Command.update(lundi.id, {"hour_to": 18})]

    def test_7_2_ressource_repasse_le_controle(self):
        self._reservation(self.lundi.replace(hour=20))
        with self.assertRaises(ValidationError):
            self.ressource_a.calendar_id = self.horaire_bureau

    def test_7_2_intervalles_occupes_de_base(self):
        Horaire = self.env["resource.calendar"]
        booking = self._reservation(self.lundi)
        debut, fin = aware(2030, 1, 7, 0), aware(2030, 1, 8, 0)
        occupe = HoraireCoeur._calendar_event_busy_intervals(
            Horaire, debut, fin, self.ressource_a, -1
        )
        self.assertTrue(
            _availability_is_fitting(
                occupe, aware(2030, 1, 7, 10), aware(2030, 1, 7, 11)
            )
        )
        soi = HoraireCoeur._calendar_event_busy_intervals(
            Horaire, debut, fin, self.ressource_a, booking.id
        )
        self.assertFalse(list(soi), "la réservation analysée n'occupe rien")
        # Un usager : ses rendez-vous « occupé » non déclinés.
        evenement = self._evenement(
            self.lundi.replace(hour=14),
            partner_ids=[Command.set(self.usager.partner_id.ids)],
        )
        occupe = HoraireCoeur._calendar_event_busy_intervals(
            Horaire, debut, fin, self.ressource_usager, -1
        )
        self.assertTrue(
            _availability_is_fitting(
                occupe, aware(2030, 1, 7, 14), aware(2030, 1, 7, 15)
            )
        )
        evenement.attendee_ids.filtered(
            lambda a: a.partner_id == self.usager.partner_id
        ).state = "declined"
        occupe = HoraireCoeur._calendar_event_busy_intervals(
            Horaire, debut, fin, self.ressource_usager, -1
        )
        self.assertFalse(list(occupe))

    def test_7_2_piege_un_rendez_vous_existant_bloque_le_creneau(self):
        """Le branchement de ``_leave_intervals_batch`` : sans lui, rien ne bloque."""
        booking = self._reservation(self.lundi)
        debut, fin = aware(2030, 1, 7, 10), aware(2030, 1, 7, 11)
        sans_analyse = self.horaire._leave_intervals_batch(
            debut, fin, resources=self.ressource_a
        )
        self.assertFalse(list(sans_analyse[self.ressource_a.id]))
        en_analyse = self.horaire.with_context(
            analyzing_booking=-1
        )._leave_intervals_batch(debut, fin, resources=self.ressource_a)
        self.assertTrue(
            _availability_is_fitting(en_analyse[self.ressource_a.id], debut, fin),
            "le rendez-vous existant devient une absence",
        )
        elle_meme = self.horaire.with_context(
            analyzing_booking=booking.id
        )._leave_intervals_batch(debut, fin, resources=self.ressource_a)
        self.assertFalse(list(elle_meme[self.ressource_a.id]))
        # De bout en bout : un type qui n'a que A ne trouve plus rien à 10 h.
        type_a = self._type("Type A seul piège", self.horaire, [self.combi_a])
        seconde = self.Booking.new({"type_id": type_a.id, "start": self.lundi})
        self.assertFalse(Coeur._get_best_combination(seconde))
        with self.assertRaises(ValidationError):
            self._reservation(
                self.lundi,
                type_id=type_a.id,
                combination_auto_assign=False,
                combination_id=self.combi_a.id,
            )

    def test_7_2_ressource_disponible(self):
        debut, fin = aware(2030, 1, 7, 10), aware(2030, 1, 7, 11)
        self.assertTrue(RessourceCoeur.is_available(self.ressource_a, debut, fin))
        self._reservation(self.lundi)
        self.assertFalse(RessourceCoeur.is_available(self.ressource_a, debut, fin))
        self.assertTrue(RessourceCoeur.is_available(self.ressource_b, debut, fin))
        sans_horaire = self.env["resource.resource"].create(
            {
                "name": "Sans horaire 7.2",
                "resource_type": "material",
                "calendar_id": False,
            }
        )
        self.assertFalse(RessourceCoeur.is_available(sans_horaire, debut, fin))
