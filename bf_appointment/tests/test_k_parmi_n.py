"""K parmi N : une combinaison qui ne demande que K de ses ressources.

Deux salles aux horaires différents le même lundi : la première de 8 h à 12 h,
la seconde de 10 h à 16 h. Avec K = 1, la combinaison est libre sur la réunion
des deux horaires ; avec K = 2, elle rend ce qu'une combinaison sans
`min_required` rend.
"""

from datetime import datetime

import pytz

from odoo import Command
from odoo.tests.common import TransactionCase, tagged


def _utc(*args):
    return datetime(*args, tzinfo=pytz.utc)


@tagged("post_install", "-at_install")
class TestKParmiN(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.debut = _utc(2030, 1, 7, 0)
        cls.fin = _utc(2030, 1, 8, 0)
        salle_matin = cls._salle("K parmi N matin", 8.0, 12.0)
        salle_apres_midi = cls._salle("K parmi N après-midi", 10.0, 16.0)
        cls.salles = salle_matin | salle_apres_midi

    @classmethod
    def _salle(cls, nom, de, a):
        horaire = cls.env["resource.calendar"].create({
            "name": nom,
            "tz": "UTC",
            "attendance_ids": [(5, 0, 0), Command.create({
                "name": f"{nom} lundi",
                "dayofweek": "0",
                "hour_from": de,
                "hour_to": a,
                "day_period": "morning",
            })],
        })
        return cls.env["resource.resource"].create({
            "name": nom,
            "resource_type": "material",
            "calendar_id": horaire.id,
            "tz": "UTC",
        })

    def _heures(self, **valeurs):
        combinaison = self.env["resource.booking.combination"].create(
            dict(resource_ids=[Command.set(self.salles.ids)], **valeurs))
        return [
            (debut.astimezone(pytz.utc), fin.astimezone(pytz.utc))
            for debut, fin, _quoi in combinaison._get_intervals(self.debut, self.fin)
        ]

    def test_k_1_rend_la_reunion_des_horaires(self):
        self.assertEqual(
            self._heures(min_required=1),
            [(_utc(2030, 1, 7, 8), _utc(2030, 1, 7, 16))],
        )

    def test_k_2_rend_comme_une_combinaison_complete(self):
        complete = self._heures()
        self.assertEqual(complete, [(_utc(2030, 1, 7, 10), _utc(2030, 1, 7, 12))])
        self.assertEqual(self._heures(min_required=2), complete)
