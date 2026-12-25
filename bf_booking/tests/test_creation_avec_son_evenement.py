# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""18.0.2.2.9 : une réservation créée avec son événement
(`Command.create`) fait accepter d'office l'usager de sa combinaison choisie à
la main, comme les autres formes, et non son demandeur (7.1)."""

from datetime import timedelta

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import CoeurCase


@tagged("post_install", "-at_install", "bf_booking")
class TestCreationAvecSonEvenement(CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.type_u = cls._type("Type usager création", cls.horaire, [cls.combi_u])
        # Une combinaison à deux usagers, autres que celui de `combi_u`.
        cls.usagers_deux = cls.env["res.users"]
        ressources = cls.env["resource.resource"]
        for rang in (1, 2):
            usager = new_test_user(
                cls.env,
                login=f"coeur-duo-{rang}",
                groups="base.group_user,bf_booking.group_user",
                tz="UTC",
            )
            cls.usagers_deux |= usager
            ressources |= cls.env["resource.resource"].create(
                {
                    "name": f"Duo {rang} essai cœur",
                    "resource_type": "user",
                    "user_id": usager.id,
                    "calendar_id": cls.horaire.id,
                    "tz": "UTC",
                }
            )
        cls.combi_deux = cls.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(ressources.ids)]}
        )

    def _etat(self, evenement, partenaire):
        return evenement.attendee_ids.filtered(
            lambda a: a.partner_id == partenaire
        ).state

    def test_7_1_une_creation_accepte_l_usager_de_sa_combinaison(self):
        usager = self.usager.partner_id
        for rang, manuelle in enumerate((True, False)):
            with self.subTest(manuelle=manuelle):
                valeurs = {
                    "type_id": self.type_u.id,
                    "partner_id": self.demandeur.id,
                    "combination_auto_assign": not manuelle,
                }
                if manuelle:
                    valeurs["combination_id"] = self.combi_u.id
                evenement = self._evenement(
                    self.lundi + timedelta(days=rang),
                    partner_ids=[
                        Command.link(usager.id),
                        Command.link(self.demandeur.id),
                    ],
                    resource_booking_ids=[Command.create(valeurs)],
                )
                booking = evenement.resource_booking_ids
                self.assertEqual(len(booking), 1)
                self.assertEqual(booking.combination_id, self.combi_u)
                self.assertEqual(
                    self._etat(evenement, usager),
                    "accepted" if manuelle else "needsAction",
                )
                # Le demandeur répond lui-même, quelle que soit l'attribution.
                self.assertEqual(self._etat(evenement, self.demandeur), "needsAction")

    def test_7_1_une_creation_sans_combinaison_ne_designe_personne(self):
        Evenement = self.env["calendar.event"]
        self.assertFalse(
            Evenement.with_context(
                resource_booking_ids=[
                    Command.create(
                        {
                            "combination_auto_assign": False,
                            "partner_id": self.demandeur.id,
                        }
                    )
                ]
            )._participants_acceptes_d_office()
        )
        # Sans la clé, l'attribution est automatique (valeur par défaut du
        # champ) : personne n'est désigné, même avec une combinaison.
        self.assertFalse(
            Evenement.with_context(
                resource_booking_ids=[
                    Command.create({"combination_id": self.combi_u.id})
                ]
            )._participants_acceptes_d_office()
        )
        # `True` écrit en toutes lettres : automatique, personne non plus.
        self.assertFalse(
            Evenement.with_context(
                resource_booking_ids=[
                    Command.create(
                        {
                            "combination_auto_assign": True,
                            "combination_id": self.combi_u.id,
                        }
                    )
                ]
            )._participants_acceptes_d_office()
        )
        # Un `null` JSON-RPC (None) se stocke comme False : la combinaison est
        # choisie à la main, son usager est désigné.
        self.assertEqual(
            Evenement.with_context(
                resource_booking_ids=[
                    Command.create(
                        {
                            "combination_auto_assign": None,
                            "combination_id": self.combi_u.id,
                        }
                    )
                ]
            )._participants_acceptes_d_office(),
            self.usager.partner_id,
        )
        # La combinaison passée en recordset se lit comme son id.
        self.assertEqual(
            Evenement.with_context(
                resource_booking_ids=[
                    Command.create(
                        {
                            "combination_auto_assign": False,
                            "combination_id": self.combi_u,
                        }
                    )
                ]
            )._participants_acceptes_d_office(),
            self.usager.partner_id,
        )

    def test_7_1_une_creation_s_ajoute_aux_autres_commandes(self):
        # Une création après un lien : les usagers des deux s'ajoutent, et tous
        # les usagers d'une combinaison comptent, pas seulement le premier.
        liee = self._reservation(
            type_id=self.type_u.id,
            combination_auto_assign=False,
            combination_id=self.combi_u.id,
        )
        designes = (
            self.env["calendar.event"]
            .with_context(
                resource_booking_ids=[
                    Command.link(liee.id),
                    Command.create(
                        {
                            "combination_auto_assign": False,
                            "combination_id": self.combi_deux.id,
                        }
                    ),
                ]
            )
            ._participants_acceptes_d_office()
        )
        self.assertEqual(
            designes, self.usager.partner_id | self.usagers_deux.partner_id
        )
