# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""R20 : l'échéance d'une activité liée vaut le jour du début chez la personne
ASSIGNÉE, pas chez celle qui écrit.

Deux instants, choisis pour que le jour diffère selon le fuseau :

- 2030-01-08 02:00 UTC : le 7 à Montréal (21 h), le 8 en UTC, le 8 à Auckland ;
- 2030-01-08 12:00 UTC : le 8 à Montréal (7 h), le 8 en UTC, le 9 à Auckland.

Le premier sépare l'assignée d'Auckland de l'écrivain de Montréal, le second
la sépare de l'UTC. La personne qui écrit est un usager à part, et pas root : en
TransactionCase, l'environnement est root, et régler son fuseau réglerait celui
de tout le monde. Elle écrit avec un contexte à Montréal, comme l'API, alors que
sa fiche est à Auckland : le repli « sans fuseau » doit suivre le contexte.

Une activité liée à l'événement est réassignée par Odoo à l'organisateur de
l'événement dès que la réservation réécrit l'événement : les essais qui passent
par là donnent l'organisation à l'usagère d'Auckland.
"""

from contextlib import nullcontext
from datetime import date
from unittest.mock import patch

from odoo import fields
from odoo.tests import new_test_user, tagged

from .common import CoeurCase

MONTREAL = "America/Toronto"
AUCKLAND = "Pacific/Auckland"


@tagged("post_install", "-at_install", "bf_booking")
class TestEcheanceAuFuseauDeLAssignee(CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,base.group_partner_manager,bf_booking.group_manager"
        cls.ecrivain = new_test_user(
            cls.env, login="coeur-ecrivain-mtl", groups=groupes, tz=AUCKLAND
        )
        # Aucun groupe de réservation : il écrit l'agenda et les contacts (donc
        # les activités d'un contact), il ne lit pas les réservations.
        cls.employe = new_test_user(
            cls.env,
            login="coeur-employe-sans-reservation",
            groups="base.group_user,base.group_partner_manager",
        )
        cls.kiwi = new_test_user(
            cls.env, login="coeur-assignee-akl", groups=groupes, tz=AUCKLAND
        )
        cls.quebecoise = new_test_user(
            cls.env, login="coeur-assignee-mtl", groups=groupes, tz=MONTREAL
        )
        cls.sans_fuseau = new_test_user(
            cls.env, login="coeur-assignee-sans-fuseau", groups=groupes
        )
        cls.sans_fuseau.tz = False
        cls.soir = fields.Datetime.to_datetime("2030-01-08 02:00:00")
        cls.matin = fields.Datetime.to_datetime("2030-01-08 12:00:00")

    def _par_l_ecrivain(self, enregistrements, usager=None):
        return enregistrements.with_user(usager or self.ecrivain).with_context(
            tz=MONTREAL
        )

    def _activite(self, booking, usager):
        return self.env["mail.activity"].create(
            {
                "res_model_id": self.env["ir.model"]._get_id("res.partner"),
                "res_id": self.demandeur.id,
                "activity_type_id": self.env.ref(
                    "bf_booking.mail_activity_data_resource_booking"
                ).id,
                "booking_id": booking.id,
                "user_id": usager.id,
            }
        )

    def _sans_le_recalage_de_l_evenement(self):
        """Neutraliser bf_activity_calendar_link 18.0.1.3.0 s'il est installé :
        sur un locataire qui ne l'a pas, seul bf_booking peut recaler."""
        Evenement = type(self.env["calendar.event"])
        if not hasattr(Evenement, "_bf_align_activity_deadlines"):
            return nullcontext()
        return patch.object(
            Evenement,
            "_bf_align_activity_deadlines",
            lambda self, activities=None: None,
        )

    def _liee_a_kiwi(self, debut, organisatrice=None):
        """Une réservation organisée par l'usagère d'Auckland (par défaut), et
        une activité déjà liée à son événement."""
        organisatrice = organisatrice or self.kiwi
        autre = self.quebecoise if organisatrice == self.kiwi else self.kiwi
        booking = self._reservation(debut, user_id=organisatrice.id)
        activite = self._activite(booking, autre)
        booking.write({"meeting_id": booking.meeting_id.id})
        self.assertEqual(activite.calendar_event_id, booking.meeting_id)
        self.assertEqual(activite.user_id, organisatrice)
        return booking, activite

    def test_planifier_date_chaque_activite_chez_son_assignee(self):
        for debut, jour_akl, jour_mtl in (
            (self.soir, date(2030, 1, 8), date(2030, 1, 7)),
            (self.matin, date(2030, 1, 9), date(2030, 1, 8)),
        ):
            with self.subTest(debut=debut):
                booking = self._reservation()
                kiwi = self._activite(booking, self.kiwi)
                quebecoise = self._activite(booking, self.quebecoise)
                self._par_l_ecrivain(booking).write({"start": debut})
                self.assertTrue(booking.meeting_id)
                self.assertEqual(kiwi.date_deadline, jour_akl)
                self.assertEqual(quebecoise.date_deadline, jour_mtl)
                self.assertEqual(kiwi.calendar_event_id, booking.meeting_id)
                self.assertEqual(quebecoise.calendar_event_id, booking.meeting_id)

    def test_sans_fuseau_l_assignee_garde_le_jour_de_l_ecrivain(self):
        booking = self._reservation()
        sans = self._activite(booking, self.sans_fuseau)
        kiwi = self._activite(booking, self.kiwi)
        self._par_l_ecrivain(booking).write({"start": self.soir})
        self.assertEqual(sans.date_deadline, date(2030, 1, 7))
        self.assertEqual(kiwi.date_deadline, date(2030, 1, 8))

    def test_lier_un_evenement_date_chez_l_organisatrice(self):
        booking = self._reservation(self.soir, user_id=self.kiwi.id)
        activite = self._activite(booking, self.quebecoise)
        self._par_l_ecrivain(booking).write({"meeting_id": booking.meeting_id.id})
        self.assertEqual(activite.user_id, self.kiwi)
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))

    def test_deplacer_la_reservation_redate_chez_l_organisatrice(self):
        booking, activite = self._liee_a_kiwi(self.lundi)
        self._par_l_ecrivain(booking).write({"start": self.soir})
        self.assertEqual(activite.user_id, self.kiwi)
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))

    def test_reecrire_la_reservation_garde_le_jour_de_l_organisatrice(self):
        """Toute écriture réécrit ``start`` sur l'événement, et Odoo y redate les
        activités chez l'écrivain."""
        booking, activite = self._liee_a_kiwi(self.soir)
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))
        with self._sans_le_recalage_de_l_evenement():
            self._par_l_ecrivain(booking).write({"name": "Renommée par Montréal"})
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))

    def test_deplacer_l_evenement_dans_l_agenda_redate_chez_l_organisatrice(self):
        booking, activite = self._liee_a_kiwi(self.lundi)
        evenement = booking.meeting_id
        with self._sans_le_recalage_de_l_evenement():
            self._par_l_ecrivain(evenement).write(
                {
                    "start": self.soir,
                    "stop": self.soir + (evenement.stop - evenement.start),
                }
            )
        self.assertEqual(booking.start, self.soir)
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))

    def test_changer_l_organisateur_dans_l_agenda_redate_chez_le_nouveau(self):
        booking, activite = self._liee_a_kiwi(self.soir, self.quebecoise)
        self.assertEqual(activite.date_deadline, date(2030, 1, 7))
        with self._sans_le_recalage_de_l_evenement():
            self._par_l_ecrivain(booking.meeting_id).write({"user_id": self.kiwi.id})
        self.assertEqual(activite.user_id, self.kiwi)
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))

    def test_un_employe_sans_acces_aux_reservations_deplace_l_evenement(self):
        booking, activite = self._liee_a_kiwi(self.lundi)
        evenement = booking.meeting_id
        self.assertFalse(
            booking.with_user(self.employe).has_access("read"),
            "l'essai veut un employé qui ne lit pas la réservation",
        )
        # Comme une requête : cache vide. Odoo 18 ne contrôle l'accès qu'en
        # lisant la base, et la réservation créée plus haut est encore en cache.
        self.env.invalidate_all()
        with self._sans_le_recalage_de_l_evenement():
            self._par_l_ecrivain(evenement, self.employe).write(
                {
                    "start": self.soir,
                    "stop": self.soir + (evenement.stop - evenement.start),
                }
            )
        self.assertEqual(activite.date_deadline, date(2030, 1, 8))
