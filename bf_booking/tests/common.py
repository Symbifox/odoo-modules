# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Données communes aux essais du cœur.

Les modules de la famille surchargent une partie des méthodes du cœur (spec,
section 3.3). Quand un essai vise le comportement DE BASE d'une méthode
surchargée, il appelle la fonction de la classe du cœur directement
(``Coeur.methode(enregistrements)``) : l'essai reste vrai que la famille soit
installée ou non.
"""

from datetime import datetime, timedelta

import pytz

from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.bf_booking.models.resource_booking import (
    ResourceBooking as Coeur,
)

UTC = pytz.utc


def aware(*args):
    """Un instant UTC situé."""
    return datetime(*args, tzinfo=UTC)


class CoeurCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(
                cls.env.context,
                tracking_disable=True,
                mail_create_nolog=True,
                mail_create_nosubscribe=True,
                no_mail_to_attendees=True,
                mail_notrack=True,
                tz="UTC",
            )
        )
        cls.Booking = cls.env["resource.booking"]
        cls.horaire = cls._horaire("Essai cœur 24/7", range(7), 0.0, 24.0)
        cls.horaire_bureau = cls._horaire("Essai cœur bureau", range(5), 9.0, 17.0)
        Ressource = cls.env["resource.resource"]
        cls.ressource_a = Ressource.create(
            {
                "name": "Salle A essai cœur",
                "resource_type": "material",
                "calendar_id": cls.horaire.id,
                "tz": "UTC",
            }
        )
        cls.ressource_b = Ressource.create(
            {
                "name": "Salle B essai cœur",
                "resource_type": "material",
                "calendar_id": cls.horaire.id,
                "tz": "UTC",
            }
        )
        cls.usager = new_test_user(
            cls.env,
            login="coeur-usager-essai",
            groups="base.group_user,bf_booking.group_user",
            tz="UTC",
        )
        cls.ressource_usager = Ressource.create(
            {
                "name": "Usager essai cœur",
                "resource_type": "user",
                "user_id": cls.usager.id,
                "calendar_id": cls.horaire.id,
                "tz": "UTC",
            }
        )
        Combinaison = cls.env["resource.booking.combination"]
        cls.combi_a = Combinaison.create(
            {"resource_ids": [Command.set(cls.ressource_a.ids)]}
        )
        cls.combi_b = Combinaison.create(
            {"resource_ids": [Command.set(cls.ressource_b.ids)]}
        )
        cls.combi_u = Combinaison.create(
            {"resource_ids": [Command.set(cls.ressource_usager.ids)]}
        )
        cls.type = cls._type("Type essai cœur", cls.horaire, [cls.combi_a, cls.combi_b])
        cls.demandeur = cls.env["res.partner"].create(
            {"name": "Demandeur essai cœur", "email": "demandeur-coeur@test.invalid"}
        )
        # Un lundi lointain : aucun préavis ni « maintenant » ne s'en mêle.
        cls.lundi = fields.Datetime.to_datetime("2030-01-07 10:00:00")

    @classmethod
    def _horaire(cls, nom, jours, de, a):
        return cls.env["resource.calendar"].create(
            {
                "name": nom,
                "tz": "UTC",
                "attendance_ids": [
                    Command.create(
                        {
                            "name": f"{nom} {jour}",
                            "dayofweek": str(jour),
                            "hour_from": de,
                            "hour_to": a,
                            "day_period": "morning",
                        }
                    )
                    for jour in jours
                ],
            }
        )

    @classmethod
    def _type(cls, nom, horaire, combinaisons, **valeurs):
        vals = {
            "name": nom,
            "duration": 1.0,
            "slot_duration": 1.0,
            "modifications_deadline": 0.0,
            "resource_calendar_id": horaire.id,
            "combination_assignment": "sorted",
            "combination_rel_ids": [
                Command.create({"sequence": rang, "combination_id": c.id})
                for rang, c in enumerate(combinaisons, start=1)
            ],
        }
        vals.update(valeurs)
        return cls.env["resource.booking.type"].create(vals)

    def _reservation(self, debut=None, **valeurs):
        vals = {
            "type_id": self.type.id,
            "partner_ids": [Command.set(self.demandeur.ids)],
        }
        if debut:
            vals["start"] = debut
        vals.update(valeurs)
        return self.Booking.create(vals)

    def _evenement(self, debut, heures=1.0, **valeurs):
        vals = {
            "name": "Événement essai cœur",
            "start": debut,
            "stop": debut + timedelta(hours=heures),
        }
        vals.update(valeurs)
        return self.env["calendar.event"].create(vals)

    @staticmethod
    def maintenant():
        return fields.Datetime.now().replace(microsecond=0)


__all__ = ["Coeur", "CoeurCase", "aware"]
