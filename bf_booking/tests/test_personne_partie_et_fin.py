# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""18.0.2.2.7 : la personne qui quitte la réservation
quitte l'événement, le repli de 7.1 ne fait plus naître « acceptée » une
personne attribuée automatiquement, et la fin se calcule à la minute."""

import importlib.util
from datetime import timedelta
from pathlib import Path

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import CoeurCase


@tagged("post_install", "-at_install", "bf_booking")
class TestPersonnePartieEtFin(CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usager_2 = new_test_user(
            cls.env,
            login="coeur-usager-essai-2",
            groups="base.group_user,bf_booking.group_user",
            tz="UTC",
        )
        cls.ressource_usager_2 = cls.env["resource.resource"].create(
            {
                "name": "Usager essai cœur 2",
                "resource_type": "user",
                "user_id": cls.usager_2.id,
                "calendar_id": cls.horaire.id,
                "tz": "UTC",
            }
        )
        cls.combi_u2 = cls.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(cls.ressource_usager_2.ids)]}
        )
        cls.type_u = cls._type(
            "Type essai deux usagers", cls.horaire, [cls.combi_u, cls.combi_u2]
        )
        cls.type_20 = cls._type(
            "Type essai 20 min", cls.horaire, [cls.combi_a], duration=1 / 3
        )
        cls.p1 = cls.usager.partner_id
        cls.p2 = cls.usager_2.partner_id

    def _etat(self, booking, partenaire):
        return booking.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == partenaire
        ).state

    def _manuelle(self, combinaison, debut=None):
        return self._reservation(
            debut or self.lundi,
            type_id=self.type_u.id,
            combination_auto_assign=False,
            combination_id=combinaison.id,
        )

    # ------------------------------------------------------------------
    # La personne qui part quitte l'événement
    # ------------------------------------------------------------------

    def test_combinaison_changee_retire_l_ancienne_personne(self):
        booking = self._manuelle(self.combi_u)
        self.assertIn(self.p1, booking.meeting_id.partner_ids)
        booking.combination_id = self.combi_u2
        evenement = booking.meeting_id
        self.assertNotIn(self.p1, evenement.partner_ids)
        self.assertFalse(
            evenement.attendee_ids.filtered(lambda a: a.partner_id == self.p1)
        )
        self.assertIn(self.p2, evenement.partner_ids)
        self.assertEqual(self._etat(booking, self.p2), "accepted")
        self.assertIn(self.demandeur, evenement.partner_ids)

    def test_enregistrer_sans_changement_ne_retire_personne(self):
        booking = self._manuelle(self.combi_u)
        avant = booking.meeting_id.partner_ids
        booking.name = "Renommée essai"
        self.assertEqual(booking.meeting_id.partner_ids, avant)
        self.assertEqual(self._etat(booking, self.p1), "accepted")

    def test_deux_personnes_engagees_restent_a_l_enregistrement(self):
        # Deux personnes : aucune n'est seule assignée, donc aucune n'est
        # organisatrice (bf_appointment garde alors l'organisateur).
        deux = self.env["resource.booking.combination"].create(
            {
                "resource_ids": [
                    Command.set((self.ressource_usager | self.ressource_usager_2).ids)
                ]
            }
        )
        type_deux = self._type("Type essai à deux", self.horaire, [deux])
        booking = self._reservation(
            self.lundi,
            type_id=type_deux.id,
            combination_auto_assign=False,
            combination_id=deux.id,
        )
        evenement = booking.meeting_id
        self.assertNotIn(evenement.user_id.partner_id, self.p1 | self.p2)
        self.assertLessEqual(self.p1 | self.p2, evenement.partner_ids)
        booking.name = "Renommée essai à deux"
        self.assertLessEqual(self.p1 | self.p2, booking.meeting_id.partner_ids)

    def test_participant_ajoute_a_la_main_reste(self):
        booking = self._manuelle(self.combi_u)
        invitee = self.env["res.partner"].create({"name": "Invitée essai"})
        booking.meeting_id.partner_ids = [Command.link(invitee.id)]
        booking.combination_id = self.combi_u2
        evenement = booking.meeting_id
        self.assertIn(invitee, evenement.partner_ids)
        self.assertNotIn(self.p1, evenement.partner_ids)

    def test_ancienne_personne_restee_demandeuse_reste(self):
        booking = self._manuelle(self.combi_u)
        booking.partner_ids = [Command.link(self.p1.id)]
        booking.combination_id = self.combi_u2
        self.assertIn(self.p1, booking.meeting_id.partner_ids)

    def test_ancienne_personne_organisatrice_reste(self):
        # Appel direct : une couche au-dessus peut choisir l'organisatrice.
        booking = self._manuelle(self.combi_u2)
        evenement = booking.meeting_id
        evenement.write(
            {"user_id": self.usager.id, "partner_ids": [Command.link(self.p1.id)]}
        )
        booking._bf_retirer_les_personnes_parties({booking.id: self.p1})
        self.assertIn(self.p1, evenement.partner_ids)
        evenement.user_id = self.usager_2
        booking._bf_retirer_les_personnes_parties({booking.id: self.p1})
        self.assertNotIn(self.p1, evenement.partner_ids)

    def test_reservation_finie_garde_qui_l_a_tenue(self):
        # Deux personnes : aucune n'est organisatrice sous bf_appointment, rien
        # d'autre ne retient donc la conseillère partie sur l'événement.
        deux = self.env["resource.booking.combination"].create(
            {
                "resource_ids": [
                    Command.set((self.ressource_usager | self.ressource_usager_2).ids)
                ]
            }
        )
        type_deux = self._type("Type essai à deux, passé", self.horaire, [deux])
        booking = self._reservation(
            self.maintenant() - timedelta(days=2),
            type_id=type_deux.id,
            combination_auto_assign=False,
            combination_id=deux.id,
        )
        evenement = booking.meeting_id
        self.assertNotIn(evenement.user_id.partner_id, self.p1 | self.p2)
        self.assertIn(self.p1, evenement.partner_ids)
        # La ressource de la conseillère partie est archivée : la combinaison ne
        # la compte plus, la mémoire si.
        self.ressource_usager.active = False
        self.env.invalidate_all()
        self.assertNotIn(self.ressource_usager, booking.combination_id.resource_ids)
        booking.name = "Anonymisée plus tard"
        self.assertIn(self.p1, booking.meeting_id.partner_ids)

    def test_reservation_sans_evenement_ne_casse_pas(self):
        booking = self._reservation(type_id=self.type_u.id)
        self.assertFalse(booking.meeting_id)
        booking.write(
            {"combination_auto_assign": False, "combination_id": self.combi_u2.id}
        )
        self.assertFalse(booking.meeting_id)

    def test_deplacement_vers_l_autre_personne_en_automatique(self):
        # Attribution automatique : l'heure change, la combinaison suit.
        # L'autre personne arrive « à répondre » et la première s'en va.
        occupe = self._manuelle(self.combi_u, self.lundi + timedelta(hours=5))
        booking = self._reservation(self.lundi, type_id=self.type_u.id)
        self.assertEqual(booking.combination_id, self.combi_u)
        booking.start = occupe.start
        self.assertEqual(booking.combination_id, self.combi_u2)
        evenement = booking.meeting_id
        self.assertNotIn(self.p1, evenement.partner_ids)
        self.assertIn(self.p2, evenement.partner_ids)
        self.assertNotEqual(self._etat(booking, self.p2), "accepted")

    def test_evenement_glisse_dans_l_agenda_puis_reservation_enregistree(self):
        # La combinaison change sans écrire la réservation : le glissement
        # recalcule début et combinaison. Au prochain enregistrement, la
        # synchronisation met la nouvelle personne et retire l'ancienne.
        occupe = self._manuelle(self.combi_u, self.lundi + timedelta(hours=5))
        booking = self._reservation(self.lundi, type_id=self.type_u.id)
        self.assertEqual(booking.combination_id, self.combi_u)
        self.assertEqual(booking.bf_partenaires_engages_ids, self.p1)
        evenement = booking.meeting_id
        evenement.write(
            {"start": occupe.start, "stop": occupe.start + timedelta(hours=1)}
        )
        self.assertEqual(booking.combination_id, self.combi_u2)
        booking.name = "Enregistrée après le glissement"
        self.assertNotIn(self.p1, evenement.partner_ids)
        self.assertIn(self.p2, evenement.partner_ids)
        self.assertEqual(booking.bf_partenaires_engages_ids, self.p2)

    # ------------------------------------------------------------------
    # Le repli de 7.1 suit la règle du contexte
    # ------------------------------------------------------------------

    def test_repli_n_accepte_pas_une_personne_attribuee_automatiquement(self):
        booking = self._reservation(self.lundi, type_id=self.type_u.id)
        self.assertTrue(booking.combination_auto_assign)
        evenement = booking.meeting_id
        self.assertEqual(
            evenement._participants_acceptes_d_office(), self.env["res.partner"]
        )
        evenement.partner_ids = [Command.link(self.p2.id)]
        self.assertEqual(self._etat(booking, self.p2), "needsAction")

    def test_repli_accepte_la_personne_choisie_a_la_main(self):
        booking = self._manuelle(self.combi_u)
        evenement = booking.meeting_id
        self.assertEqual(evenement._participants_acceptes_d_office(), self.p1)

    def test_repli_sur_plusieurs_evenements(self):
        # Même heure : l'attribution automatique prend l'autre personne. Avant
        # le correctif, le repli rendait les deux.
        manuelle = self._manuelle(self.combi_u)
        auto = self._reservation(self.lundi, type_id=self.type_u.id)
        self.assertEqual(auto.combination_id, self.combi_u2)
        deux = manuelle.meeting_id | auto.meeting_id
        self.assertEqual(deux._participants_acceptes_d_office(), self.p1)
        self.assertEqual(
            auto.meeting_id._participants_acceptes_d_office(),
            self.env["res.partner"],
        )

    # ------------------------------------------------------------------
    # La fin à la minute, comme l'agenda
    # ------------------------------------------------------------------

    def test_vingt_minutes_finit_a_la_minute(self):
        booking = self._reservation(self.lundi, type_id=self.type_20.id)
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=20))
        self.assertEqual(booking.meeting_id.stop, booking.stop)
        booking.name = "Renommée essai"
        booking.invalidate_recordset()
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=20))
        self.assertEqual(booking.meeting_id.stop, booking.stop)

    def test_duree_arrondie_par_l_agenda(self):
        booking = self._reservation(self.lundi, type_id=self.type_20.id)
        booking.duration = 0.33
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=20))
        booking.duration = 1.5
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=90))
        booking.duration = 0.01
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=1))

    def test_migration_remet_les_fins_a_la_minute(self):
        booking = self._reservation(self.lundi, type_id=self.type_20.id)
        libre = self._evenement(self.lundi, heures=2)
        autre = self._reservation(self.lundi + timedelta(hours=4))
        loin = self._reservation(self.lundi + timedelta(hours=8))
        ancienne = self.lundi + timedelta(minutes=19, seconds=48)
        self.env.flush_all()
        cr = self.env.cr
        cr.execute(
            "UPDATE resource_booking SET stop = %s, duration = 0.33 WHERE id = %s",
            (ancienne, booking.id),
        )
        cr.execute(
            "UPDATE calendar_event SET stop = %s WHERE id = %s",
            (ancienne, booking.meeting_id.id),
        )
        # Une fin d'événement qui n'était PAS celle de la réservation ne bouge pas.
        decale = self.lundi + timedelta(hours=4, minutes=59, seconds=30)
        a_part = self.lundi + timedelta(hours=5, minutes=10)
        cr.execute(
            "UPDATE resource_booking SET stop = %s WHERE id = %s",
            (decale, autre.id),
        )
        cr.execute(
            "UPDATE calendar_event SET stop = %s WHERE id = %s",
            (a_part, autre.meeting_id.id),
        )
        # Un écart d'une minute ou plus ne vient pas de l'ancien calcul : on n'y
        # touche pas.
        tres_loin = self.lundi + timedelta(hours=8, minutes=55)
        cr.execute(
            "UPDATE resource_booking SET stop = %s WHERE id = %s",
            (tres_loin, loin.id),
        )
        self.env.invalidate_all()
        chemin = (
            Path(__file__).parent.parent
            / "migrations"
            / "18.0.2.2.7"
            / "post-migrate.py"
        )
        spec = importlib.util.spec_from_file_location("bf_booking_mig_2_2_6", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(cr, "18.0.2.2.5")
        self.env.invalidate_all()
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=20))
        self.assertEqual(booking.meeting_id.stop, self.lundi + timedelta(minutes=20))
        self.assertEqual(autre.stop, self.lundi + timedelta(hours=5))
        self.assertEqual(autre.meeting_id.stop, a_part)
        self.assertEqual(libre.stop, self.lundi + timedelta(hours=2))
        self.assertEqual(loin.stop, tres_loin)
        # Rejouée, elle ne change plus rien.
        module.migrate(cr, "18.0.2.2.5")
        self.env.invalidate_all()
        self.assertEqual(booking.stop, self.lundi + timedelta(minutes=20))
