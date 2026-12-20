# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Les contraintes `_check_bookings_scheduling`, pour un usager sans groupe.

Le contrôle des réservations, quand on retouche une ressource ou un horaire,
ne dépend plus de qui écrit. Ces essais tiennent en place, sur le cœur seul
comme avec la famille :

* un usager qui a le droit d'écrire les ressources, sans aucun groupe
  Réservations, crée une ressource et change son fuseau (et un agent RH crée
  un employé, si `hr` est installé) ;
* un administrateur sans groupe Réservations crée un horaire et le modifie ;
* le contrôle tient : un vrai conflit est refusé, sans nommer ni le client ni
  le type à qui ne peut pas lire la réservation ; un gestionnaire des
  réservations, ou un appel déjà en sudo, reçoit le refus détaillé ;
* « lire la réservation » s'entend des règles d'enregistrement, pas des seuls
  droits du modèle : un usager Réservations qui n'est ni participant ni
  ressource, ou un gestionnaire d'une seule société devant la réservation
  d'une autre, reçoit le refus générique ;
* la combinaison et le type passent par le même contrôle : un
  gestionnaire d'une seule société ne peut plus imposer à une combinaison
  partagée un horaire qui déloge, sans refus, la réservation d'une autre.
"""

from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged

from .common import CoeurCase

_GROUPES_RESERVATIONS = (
    "bf_booking.group_user",
    "bf_booking.group_manager",
)
_REFUS_GENERIQUE = "Demandez à un gestionnaire des rendez-vous"


@tagged("post_install", "-at_install")
class TestControleSansGroupe(CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # De 9 h à 17 h tous les jours : une réservation à 10 h UTC sort de
        # ces heures dès que la ressource passe à Auckland, ou dès que
        # l'horaire ne commence plus qu'à 14 h.
        cls.horaire_jour = cls._horaire(
            "Essai cœur 9-17 sans groupe", range(7), 9.0, 17.0
        )
        # Le droit d'écrire les ressources, sans rien des réservations : ce
        # que `hr` donne à ses agents.
        groupe_ressources = cls.groupe_ressources = cls.env["res.groups"].create(
            {"name": "Ressources (essai cœur, sans réservations)"}
        )
        cls.env["ir.model.access"].create(
            {
                "name": "resource.resource essai cœur sans réservations",
                "model_id": cls.env.ref("resource.model_resource_resource").id,
                "group_id": groupe_ressources.id,
                "perm_read": True,
                "perm_write": True,
                "perm_create": True,
                "perm_unlink": True,
            }
        )
        cls.rh = new_test_user(
            cls.env, login="coeur-rh-sans-reservations", groups="base.group_user"
        )
        cls.rh.groups_id = [Command.link(groupe_ressources.id)]
        cls.admin_sans_groupe = new_test_user(
            cls.env,
            login="coeur-admin-sans-reservations",
            groups="base.group_user,base.group_system",
        )
        cls.gestionnaire = new_test_user(
            cls.env,
            login="coeur-gestionnaire-controle",
            groups="base.group_user,base.group_system,bf_booking.group_manager",
        )
        cls.conseillere = new_test_user(
            cls.env, login="coeur-conseillere-controle", groups="base.group_user"
        )
        cls.ressource = cls.env["resource.resource"].create(
            {
                "name": "Conseillère essai cœur",
                "resource_type": "user",
                "user_id": cls.conseillere.id,
                "calendar_id": cls.horaire_jour.id,
                "tz": "UTC",
            }
        )
        cls.combinaison = cls.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(cls.ressource.ids)]}
        )
        cls.client = cls.env["res.partner"].create(
            {"name": "Philomène Vasistas", "email": "philomene@essai.invalid"}
        )
        cls.type_controle = cls._type(
            "Type essai cœur contrôle", cls.horaire_jour, [cls.combinaison]
        )

    def _sans_reservations(self, usager):
        """L'essai ne vaut rien si la base inscrit quand même l'usager au groupe."""
        for xmlid in _GROUPES_RESERVATIONS:
            if usager.has_group(xmlid):
                self.skipTest(f"{usager.login} hérite de {xmlid} sur cette base")

    def _usager_sans_gestion(self, usager):
        """Usager Réservations, sans être gestionnaire : sinon, l'essai ne vaut rien."""
        self.assertTrue(usager.has_group("bf_booking.group_user"))
        if usager.has_group("bf_booking.group_manager"):
            self.skipTest(
                f"{usager.login} hérite de bf_booking.group_manager sur cette base"
            )

    def _illisible_par_les_regles(self, reservation, usager):
        """Le modèle lui est ouvert, la réservation, fermée par une règle.

        C'est ce qui départage un contrôle sur les enregistrements d'un contrôle
        sur le seul modèle. Si la base lui ouvre quand même la réservation,
        l'essai ne vaut rien.
        """
        self.assertTrue(self.Booking.with_user(usager).has_access("read"))
        if reservation.with_user(usager).has_access("read"):
            self.skipTest(f"{usager.login} lit la réservation sur cette base")

    def _reservation_10h(self):
        """Une réservation planifiée à 10 h UTC, dans trois jours."""
        debut = (fields.Datetime.now() + timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        reservation = self.Booking.create(
            {
                "type_id": self.type_controle.id,
                "partner_ids": [Command.set(self.client.ids)],
                "combination_auto_assign": False,
                "combination_id": self.combinaison.id,
                "start": debut,
                "duration": 1.0,
            }
        )
        self.assertTrue(
            reservation.meeting_id, "la réservation d'essai n'est pas planifiée"
        )
        return reservation

    def _reservation_confirmee_10h(self):
        """Celle-là, confirmée : l'horaire ne contrôle que les confirmées."""
        reservation = self._reservation_10h()
        reservation.action_confirm()
        self.assertEqual(reservation.state, "confirmed")
        return reservation

    def _apres_midi_seulement(self):
        """Écriture qui fait commencer l'horaire à 14 h, chaque jour."""
        return {
            "attendance_ids": [
                Command.update(presence.id, {"hour_from": 14.0})
                for presence in self.horaire_jour.attendance_ids
            ]
        }

    def _assert_generique(self, message):
        self.assertNotIn("Philomène", message)
        self.assertNotIn("Vasistas", message)
        self.assertNotIn(self.type_controle.name, message)
        self.assertIn(_REFUS_GENERIQUE, message)

    def _assert_detaille(self, message):
        self.assertIn("Philomène Vasistas", message)
        self.assertIn(self.type_controle.name, message)
        self.assertNotIn(_REFUS_GENERIQUE, message)

    # -- Ressource : sans groupe, plus d'AccessError --------------------------

    def test_ressource_creee_et_fuseau_change_sans_groupe(self):
        self._sans_reservations(self.rh)
        lie = new_test_user(self.env, login="coeur-lie-sans-reservations")
        ressource = (
            self.env["resource.resource"]
            .with_user(self.rh)
            .create(
                {
                    "name": "Ressource créée sans groupe",
                    "resource_type": "user",
                    "user_id": lie.id,
                    "calendar_id": self.horaire_jour.id,
                    "tz": "UTC",
                }
            )
        )
        ressource.write({"tz": "America/Toronto"})
        self.assertEqual(ressource.tz, "America/Toronto")
        # Ressource déjà réservée, sans conflit : 10 h UTC tient encore dans
        # 9 h-17 h à Londres.
        self._reservation_10h()
        self.ressource.with_user(self.rh).write({"tz": "Europe/London"})
        self.assertEqual(self.ressource.tz, "Europe/London")

    def test_employe_cree_par_un_agent_rh_sans_groupe(self):
        if "hr.employee" not in self.env:
            self.skipTest("hr n'est pas installé sur cette base")
        agent = new_test_user(
            self.env,
            login="coeur-agent-rh-sans-reservations",
            groups="base.group_user,hr.group_hr_user",
        )
        self._sans_reservations(agent)
        employe = (
            self.env["hr.employee"]
            .with_user(agent)
            .create(
                {
                    "name": "Employé essai cœur",
                    "resource_calendar_id": self.horaire_jour.id,
                }
            )
        )
        employe.write({"tz": "America/Toronto"})
        self.assertEqual(employe.resource_id.tz, "America/Toronto")

    # -- Horaire : sans groupe, plus d'AccessError ----------------------------

    def test_horaire_cree_et_modifie_par_un_administrateur_sans_groupe(self):
        self._sans_reservations(self.admin_sans_groupe)
        horaire = (
            self.env["resource.calendar"]
            .with_user(self.admin_sans_groupe)
            .create({"name": "Horaire créé sans groupe"})
        )
        horaire.write({"tz": "America/Toronto"})
        self.assertEqual(horaire.tz, "America/Toronto")
        # Horaire déjà réservé, sans conflit : 10 h tient encore dans 9 h-16 h.
        self._reservation_confirmee_10h()
        self.horaire_jour.with_user(self.admin_sans_groupe).write(
            {
                "attendance_ids": [
                    Command.update(presence.id, {"hour_to": 16.0})
                    for presence in self.horaire_jour.attendance_ids
                ]
            }
        )
        fins = set(self.horaire_jour.attendance_ids.mapped("hour_to"))
        self.assertEqual(fins, {16.0})

    # -- Le contrôle tient ----------------------------------------------------

    def test_conflit_de_ressource_refuse_sans_rien_nommer(self):
        self._sans_reservations(self.rh)
        self._reservation_10h()
        with self.assertRaises(ValidationError) as refus:
            # 10 h UTC tombe la nuit à Auckland, hors de 9 h-17 h.
            self.ressource.with_user(self.rh).write({"tz": "Pacific/Auckland"})
        self._assert_generique(str(refus.exception))

    def test_conflit_d_horaire_refuse_sans_rien_nommer(self):
        self._sans_reservations(self.admin_sans_groupe)
        self._reservation_confirmee_10h()
        with self.assertRaises(ValidationError) as refus:
            self.horaire_jour.with_user(self.admin_sans_groupe).write(
                self._apres_midi_seulement()
            )
        self._assert_generique(str(refus.exception))

    def test_conflit_de_ressource_detaille_pour_un_gestionnaire(self):
        self._reservation_10h()
        with self.assertRaises(ValidationError) as refus:
            self.ressource.with_user(self.gestionnaire).write(
                {"tz": "Pacific/Auckland"}
            )
        self._assert_detaille(str(refus.exception))

    def test_conflit_d_horaire_detaille_pour_un_gestionnaire(self):
        self._reservation_confirmee_10h()
        with self.assertRaises(ValidationError) as refus:
            self.horaire_jour.with_user(self.gestionnaire).write(
                self._apres_midi_seulement()
            )
        self._assert_detaille(str(refus.exception))

    def test_appel_deja_en_sudo_garde_le_refus_detaille(self):
        self._sans_reservations(self.rh)
        self._reservation_10h()
        with self.assertRaises(ValidationError) as refus:
            self.ressource.with_user(self.rh).sudo().write({"tz": "Pacific/Auckland"})
        self._assert_detaille(str(refus.exception))

    # -- Lire la réservation : les règles, pas seulement le modèle ------------

    def test_conflit_refuse_sans_rien_nommer_a_un_usager_non_participant(self):
        usager = new_test_user(
            self.env,
            login="coeur-usager-non-participant",
            groups="base.group_user,bf_booking.group_user",
        )
        usager.groups_id = [Command.link(self.groupe_ressources.id)]
        self._usager_sans_gestion(usager)
        reservation = self._reservation_10h()
        self._illisible_par_les_regles(reservation, usager)
        with self.assertRaises(ValidationError) as refus:
            self.ressource.with_user(usager).write({"tz": "Pacific/Auckland"})
        self._assert_generique(str(refus.exception))

    def test_conflit_d_horaire_refuse_sans_rien_nommer_a_un_usager_non_participant(
        self,
    ):
        administrateur = new_test_user(
            self.env,
            login="coeur-admin-usager-non-participant",
            groups="base.group_user,base.group_system,bf_booking.group_user",
        )
        self._usager_sans_gestion(administrateur)
        reservation = self._reservation_confirmee_10h()
        self._illisible_par_les_regles(reservation, administrateur)
        with self.assertRaises(ValidationError) as refus:
            self.horaire_jour.with_user(administrateur).write(
                self._apres_midi_seulement()
            )
        self._assert_generique(str(refus.exception))

    def test_conflit_refuse_sans_rien_nommer_au_gestionnaire_d_une_autre_societe(
        self,
    ):
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-une-societe",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.assertEqual(gestionnaire.company_ids, self.env.company)
        reservation = self._reservation_10h()
        # La règle globale de société cache au gestionnaire la réservation d'un
        # type d'une autre société ; la ressource, elle, reste dans la sienne.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai cœur contrôle"}
        )
        self.type_controle.company_id = autre_societe
        self._illisible_par_les_regles(reservation, gestionnaire)
        with self.assertRaises(ValidationError) as refus:
            self.ressource.with_user(gestionnaire).write({"tz": "Pacific/Auckland"})
        self._assert_generique(str(refus.exception))
        # Les deux sociétés actives : il lit la réservation, le refus la nomme.
        gestionnaire.company_ids = [Command.link(autre_societe.id)]
        deux_societes = self.env.company | autre_societe
        with self.assertRaises(ValidationError) as refus:
            self.ressource.with_user(gestionnaire).with_context(
                allowed_company_ids=deux_societes.ids
            ).write({"tz": "Pacific/Auckland"})
        self._assert_detaille(str(refus.exception))

    # -- Combinaison et type : le même contrôle ------------------------------

    def _apres_midi_impose(self):
        """Un horaire de 14 h à 22 h : la réservation de 10 h n'y tient plus."""
        return self._horaire("Essai cœur 14-22 imposé", range(7), 14.0, 22.0)

    def test_combinaison_refusee_sans_rien_nommer_au_gestionnaire_d_une_autre_societe(
        self,
    ):
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-combinaison",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.assertEqual(gestionnaire.company_ids, self.env.company)
        reservation = self._reservation_10h()
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai cœur combinaison"}
        )
        self.type_controle.company_id = autre_societe
        self._illisible_par_les_regles(reservation, gestionnaire)
        apres_midi = self._apres_midi_impose()
        # Sans cache : Odoo 18 ne contrôle les règles qu'en lisant la base.
        self.env.invalidate_all()
        with self.assertRaises(ValidationError) as refus:
            self.combinaison.with_user(gestionnaire).write(
                {"forced_calendar_id": apres_midi.id}
            )
        self._assert_generique(str(refus.exception))
        gestionnaire.company_ids = [Command.link(autre_societe.id)]
        deux_societes = self.env.company | autre_societe
        self.env.invalidate_all()
        with self.assertRaises(ValidationError) as refus:
            self.combinaison.with_user(gestionnaire).with_context(
                allowed_company_ids=deux_societes.ids
            ).write({"forced_calendar_id": apres_midi.id})
        self._assert_detaille(str(refus.exception))

    def test_type_refuse_sans_rien_nommer_a_qui_une_regle_cache_la_reservation(self):
        # Un gestionnaire lit les réservations de ses types : il faut une règle
        # globale pour lui en cacher une. Une famille peut en poser.
        reservation = self._reservation_10h()
        self.env["ir.rule"].create(
            {
                "name": "Essai cœur : une réservation cachée",
                "model_id": self.env["ir.model"]._get_id("resource.booking"),
                "domain_force": f"[('id', '!=', {reservation.id})]",
            }
        )
        self._illisible_par_les_regles(reservation, self.gestionnaire)
        apres_midi = self._apres_midi_impose()
        self.env.invalidate_all()
        with self.assertRaises(ValidationError) as refus:
            self.type_controle.with_user(self.gestionnaire).write(
                {"resource_calendar_id": apres_midi.id}
            )
        self._assert_generique(str(refus.exception))

    def test_type_refuse_en_detail_a_son_gestionnaire(self):
        self._reservation_10h()
        apres_midi = self._apres_midi_impose()
        self.env.invalidate_all()
        with self.assertRaises(ValidationError) as refus:
            self.type_controle.with_user(self.gestionnaire).write(
                {"resource_calendar_id": apres_midi.id}
            )
        self._assert_detaille(str(refus.exception))

    def test_evenement_cree_par_un_usager_sans_groupe(self):
        # La création d'un événement cherche ses réservations pour les
        # synchroniser : qui n'a aucun droit sur elles crée
        # quand même un événement ordinaire.
        self._sans_reservations(self.conseillere)
        debut = (fields.Datetime.now() + timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        self.env.invalidate_all()
        evenement = (
            self.env["calendar.event"]
            .with_user(self.conseillere)
            .create(
                {
                    "name": "Rencontre sans réservation",
                    "start": debut,
                    "stop": debut + timedelta(hours=1),
                }
            )
        )
        self.assertTrue(evenement.exists())
