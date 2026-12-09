"""L'UID qu'un autre module impose au `.ics` d'un événement.

Une réservation de `bf_appointment` envoie ses `.ics` sous son propre UID. Quand
l'avis de changement de ce module partait sous celui de l'événement, l'agenda de
la personne gardait l'ancienne entrée et en ajoutait une deuxième. Ce module ne
connaît pas les réservations : il lit `_bf_ics_identite_imposee` quand elle
existe. Ces essais la simulent, pour ne pas dépendre de `bf_appointment`.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from .test_calendar_ics_identity import _ics, _prop


@tagged("post_install", "-at_install")
class TestIdentiteImposee(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.guest = cls.env["res.partner"].create({
            "name": "Invitée essai",
            "email": "invitee@example.invalid",
        })
        cls.start = fields.Datetime.now().replace(microsecond=0) + timedelta(days=7)

    def _event(self):
        return self.env["calendar.event"].with_context(
            no_mail_to_attendees=True
        ).create({
            "name": "Rencontre essai",
            "start": self.start,
            "stop": self.start + timedelta(hours=1),
            "partner_ids": [Command.set([self.guest.id])],
        })

    def _imposer(self, valeur):
        return patch.object(
            type(self.env["calendar.event"]),
            "_bf_ics_identite_imposee",
            lambda event: valeur,
            create=True,
        )

    def test_l_uid_impose_l_emporte_et_son_plancher_aussi(self):
        event = self._event()
        with self._imposer(("bf-appointment-7@exemple.invalid", 9)):
            ics = _ics(event)
        self.assertEqual(_prop(ics, "UID"), "bf-appointment-7@exemple.invalid")
        self.assertEqual(_prop(ics, "SEQUENCE"), "9")

    def test_le_sequence_de_l_evenement_ne_recule_pas_devant_le_plancher(self):
        event = self._event()
        event.write({"start": self.start + timedelta(hours=2)})
        propre = event.bf_ics_sequence
        self.assertGreater(propre, 0)
        with self._imposer(("bf-appointment-7@exemple.invalid", 0)):
            ics = _ics(event)
        self.assertEqual(_prop(ics, "SEQUENCE"), str(propre))

    def test_rien_d_impose_l_evenement_garde_son_uid(self):
        event = self._event()
        with self._imposer(None):
            ics = _ics(event)
        self.assertEqual(_prop(ics, "UID"), event._bf_ics_uid_get())
        self.assertFalse(_prop(ics, "UID").startswith("bf-appointment-"))
