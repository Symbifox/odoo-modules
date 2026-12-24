# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""18.0.2.2.8 : une réservation répétée dans un même appel se
synchronise une fois, et toute forme de lien fait accepter d'office l'usager
d'une combinaison choisie à la main (7.1)."""

import warnings
from datetime import timedelta
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .common import CoeurCase


@tagged("post_install", "-at_install", "bf_booking")
class TestRepetitionEtFormesDeLien(CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.type_u = cls._type("Type usager répétition", cls.horaire, [cls.combi_u])

    def _manuelle(self, debut=None, combinaison=None):
        return self._reservation(
            debut,
            type_id=self.type_u.id,
            combination_auto_assign=False,
            combination_id=(combinaison or self.combi_u).id,
        )

    def _evenements_de(self, reservations):
        return self.env["calendar.event"].search(
            [("resource_booking_ids", "in", reservations.ids)]
        )

    def test_une_reservation_repetee_se_planifie_une_fois(self):
        booking = self._manuelle()
        self.Booking.browse([booking.id, booking.id]).write({"start": self.lundi})
        self.assertTrue(booking.meeting_id)
        self.assertEqual(self._evenements_de(booking), booking.meeting_id)
        # Deux réservations, dont une répétée : un événement chacune.
        b1 = self._reservation()
        b2 = self._reservation()
        self.Booking.browse([b1.id, b2.id, b1.id]).write(
            {"start": self.lundi + timedelta(hours=3)}
        )
        self.assertTrue(b1.meeting_id)
        self.assertTrue(b2.meeting_id)
        self.assertNotEqual(b1.meeting_id, b2.meeting_id)
        self.assertEqual(self._evenements_de(b1 | b2), b1.meeting_id | b2.meeting_id)

    def test_une_reservation_repetee_reecrit_son_heure_une_fois(self):
        # Écrire `start` sur l'événement fait partir l'avis « date modifiée »,
        # même quand l'heure ne change pas : on compte ces écritures-là. Une
        # couche (bf_appointment) peut écrire la réservation une fois par id,
        # la seconde sans heure : elle ne compte pas.
        Evenement = type(self.env["calendar.event"])
        original = Evenement.write
        appels = []

        def espion(evenements, vals):
            if "start" in vals:
                appels.append(tuple(evenements.ids))
            return original(evenements, vals)

        seule = self._manuelle(self.lundi)
        repetee = self._manuelle(self.lundi + timedelta(days=1))
        with patch.object(Evenement, "write", espion):
            seule.write({"start": self.lundi + timedelta(hours=2)})
            temoin = len(appels)
            appels.clear()
            self.Booking.browse([repetee.id, repetee.id]).write(
                {"start": self.lundi + timedelta(days=1, hours=2)}
            )
        self.assertTrue(temoin)
        self.assertEqual(len(appels), temoin)
        self.assertEqual(
            repetee.meeting_id.start, self.lundi + timedelta(days=1, hours=2)
        )

    def test_7_1_toute_forme_de_lien_accepte_la_combinaison_manuelle(self):
        usager = self.usager.partner_id
        formes = {
            "set": lambda b: [Command.set(b.ids)],
            "link": lambda b: [Command.link(b.id)],
            "ids": lambda b: b.ids,
            "tuple": lambda b: tuple(b.ids),
            "recordset": lambda b: b,
        }
        for rang, (nom, forme) in enumerate(formes.items()):
            for manuelle in (True, False):
                with self.subTest(forme=nom, manuelle=manuelle):
                    booking = (
                        self._manuelle()
                        if manuelle
                        else self._reservation(type_id=self.type_u.id)
                    )
                    heures = 0 if manuelle else 3
                    debut = self.lundi + timedelta(days=rang, hours=heures)
                    with warnings.catch_warnings(record=True) as avertissements:
                        warnings.simplefilter("always")
                        evenement = self._evenement(
                            debut,
                            partner_ids=[Command.link(usager.id)],
                            resource_booking_ids=forme(booking),
                        )
                    # La valeur brute au contexte (un recordset) faisait
                    # comparer un recordset à des commandes, à chaque lecture.
                    self.assertFalse(
                        [
                            a
                            for a in avertissements
                            if "unsupported operand" in str(a.message)
                        ]
                    )
                    self.assertEqual(evenement.resource_booking_ids, booking)
                    participant = evenement.attendee_ids.filtered(
                        lambda a: a.partner_id == usager
                    )
                    self.assertEqual(
                        participant.state, "accepted" if manuelle else "needsAction"
                    )

    def test_7_1_un_retrait_ne_fait_pas_accepter(self):
        # `unlink` (3) nomme la réservation sans la lier : personne n'est
        # accepté d'office.
        manuelle = self._manuelle()
        self.assertFalse(
            self.env["calendar.event"]
            .with_context(resource_booking_ids=[Command.unlink(manuelle.id)])
            ._participants_acceptes_d_office()
        )

    def test_un_demandeur_vide_sur_une_reservation_repetee_est_comble_une_fois(self):
        Booking = type(self.Booking)
        original = Booking._bf_demandeur_par_defaut
        appels = []

        def espion(reservation):
            appels.append(reservation.id)
            return original(reservation)

        booking = self._manuelle(self.lundi)
        with patch.object(Booking, "_bf_demandeur_par_defaut", espion):
            self.Booking.browse([booking.id, booking.id]).write({"partner_id": False})
        self.assertEqual(appels, [booking.id])
        self.assertEqual(booking.partner_id, self.demandeur)

    def test_7_1_contexte_en_liste_d_ids(self):
        # Un appelant qui pose lui-même le contexte, en liste d'ids.
        manuelle = self._manuelle()
        automatique = self._reservation(type_id=self.type_u.id)
        Evenement = self.env["calendar.event"]
        self.assertEqual(
            Evenement.with_context(
                resource_booking_ids=manuelle.ids
            )._participants_acceptes_d_office(),
            self.usager.partner_id,
        )
        self.assertFalse(
            Evenement.with_context(
                resource_booking_ids=automatique.ids
            )._participants_acceptes_d_office()
        )
