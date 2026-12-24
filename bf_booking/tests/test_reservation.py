# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""La réservation : règles R1 à R12 et R16 à R23, R25, R28 de la spécification."""

from datetime import date, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.resource.models.utils import Intervals
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from ..models.calendar_event import CalendarEvent
from .common import Coeur, CoeurCase, aware


@tagged("post_install", "-at_install", "bf_booking")
class TestReservation(CoeurCase):
    # -- R1 ----------------------------------------------------------------

    def test_r1_etat_suit_l_evenement_et_l_archivage(self):
        booking = self._reservation()
        self.assertEqual(booking.state, "pending")
        booking.start = self.lundi
        self.assertTrue(booking.meeting_id)
        self.assertEqual(booking.state, "scheduled")
        booking.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == self.demandeur
        ).state = "accepted"
        self.assertEqual(booking.state, "confirmed")
        booking.active = False
        self.assertEqual(booking.state, "canceled")

    def test_r1_le_passage_a_confirmee_repasse_le_controle(self):
        booking = self._reservation(self.lundi)
        appels = []
        modele = type(booking)
        original = modele._check_scheduling

        def espion(records):
            appels.append(records.ids)
            return original(records)

        with patch.object(modele, "_check_scheduling", espion):
            booking.meeting_id.attendee_ids.filtered(
                lambda a: a.partner_id == self.demandeur
            ).state = "accepted"
            self.assertEqual(booking.state, "confirmed")
        self.assertIn([booking.id], appels)

    # -- R2 ----------------------------------------------------------------

    def test_r2_demandeur_premier_participant_ecriture_et_recherche(self):
        """18.0.2.1.0 : désigner un demandeur l'AJOUTE aux
        participants ; avant, la liste était remplacée par lui seul."""
        autre = self.env["res.partner"].create({"name": "Autre essai cœur"})
        booking = self._reservation(
            partner_ids=[Command.set([self.demandeur.id, autre.id])]
        )
        self.assertEqual(booking.partner_id, self.demandeur)
        booking.partner_id = autre
        self.assertEqual(booking.partner_ids, self.demandeur | autre)
        self.assertIn(booking, self.Booking.search([("partner_id", "=", autre.id)]))
        # Stocké : la recherche ne trouve plus que le demandeur ; `partner_ids`
        # sert à trouver tous les participants.
        self.assertNotIn(
            booking, self.Booking.search([("partner_id", "=", self.demandeur.id)])
        )
        self.assertIn(
            booking, self.Booking.search([("partner_ids", "=", self.demandeur.id)])
        )

    def _deux_noms(self):
        """Un contact dont le nom trie APRÈS l'autre : c'est lui qui réserve."""
        Partner = self.env["res.partner"]
        zoe = Partner.create({"name": "Zz Zoé essai", "email": "zoe@x.invalid"})
        aaron = Partner.create({"name": "Aa Aaron essai"})
        return zoe, aaron

    def test_r2_premier_inscrit_et_non_premier_par_nom(self):
        """🔴 `partner_ids[:1]` suivait l'ordre de `res.partner`, et la
        personne qui avait réservé cédait sa place au premier par nom."""
        zoe, aaron = self._deux_noms()
        for commandes in (
            [Command.set([zoe.id, aaron.id])],
            [(6, 0, [zoe.id, aaron.id])],
            [Command.link(zoe.id), Command.link(aaron.id)],
        ):
            with self.subTest(commandes=commandes):
                booking = self._reservation(partner_ids=commandes)
                booking.invalidate_recordset()
                self.assertEqual(
                    booking.partner_ids[:1], aaron, "l'essai doit mettre Aaron en tête"
                )
                self.assertEqual(booking.partner_id, zoe)

    def test_r2_le_demandeur_reste_quand_on_ajoute_quelqu_un(self):
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set(zoe.ids)])
        booking.partner_ids = [Command.link(aaron.id)]
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, zoe)
        booking.write({"partner_ids": [Command.set([aaron.id, zoe.id])]})
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, zoe)

    def test_r2_demandeur_retire_des_participants(self):
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set([zoe.id, aaron.id])])
        booking.partner_ids = [Command.unlink(zoe.id)]
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, aaron)

    def test_r2_demandeur_vide_a_la_main_est_comble(self):
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set([zoe.id, aaron.id])])
        booking.partner_id = False
        booking.invalidate_recordset()
        self.assertTrue(booking.partner_id)
        self.assertIn(booking.partner_id, booking.partner_ids)
        self.assertEqual(booking.partner_ids, zoe | aaron)

    def test_r2_demandeur_designe_hors_participants_a_la_creation(self):
        zoe, aaron = self._deux_noms()
        seul = self._reservation(partner_ids=[], partner_id=zoe.id)
        self.assertEqual(seul.partner_ids, zoe)
        self.assertEqual(seul.partner_id, zoe)
        les_deux = self._reservation(
            partner_ids=[Command.set(aaron.ids)], partner_id=zoe.id
        )
        les_deux.invalidate_recordset()
        self.assertEqual(les_deux.partner_ids, zoe | aaron)
        self.assertEqual(les_deux.partner_id, zoe)

    def test_r2_formulaire_prend_le_premier_inscrit(self):
        """Le formulaire du back-office calcule le demandeur à la volée
        (`precompute`) dans l'ordre où les étiquettes ont été posées."""
        zoe, aaron = self._deux_noms()
        with Form(self.Booking) as formulaire:
            formulaire.type_id = self.type
            formulaire.partner_ids.add(zoe)
            formulaire.partner_ids.add(aaron)
            self.assertEqual(formulaire.partner_id, zoe)
        booking = formulaire.save()
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, zoe)

    def test_r2_formulaire_d_un_rendez_vous_existant_garde_le_demandeur(self):
        """🔴 Le formulaire calcule sur un enregistrement neuf dont
        ``partner_ids`` porte des ``NewId`` ; le demandeur réel n'y était
        jamais trouvé et cédait sa place au premier par nom."""
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set([zoe.id, aaron.id])])
        booking.invalidate_recordset()
        # Relus en base, les participants sont dans l'ordre de `res.partner` :
        # Aaron en tête, c'est lui que le repli prendrait.
        self.assertEqual(booking.partner_ids[:1], aaron)
        autre = self.env["res.partner"].create({"name": "Mm Tiers essai"})
        with Form(booking) as formulaire:
            formulaire.partner_ids.add(autre)
            self.assertEqual(formulaire.partner_id, zoe)
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_ids, zoe | aaron | autre)
        self.assertEqual(booking.partner_id, zoe)

    def test_r2_la_colonne_est_remplie_a_la_creation(self):
        """🔴 Un ``NewId`` est faux ; le precompute écrivait NULL."""
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set([zoe.id, aaron.id])])
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT partner_id FROM resource_booking WHERE id = %s", [booking.id])
        self.assertEqual(self.env.cr.fetchone()[0], zoe.id)

    def test_r2_participant_cree_dans_la_meme_ecriture(self):
        """Un participant créé par ``Command.create`` était un
        ``NewId`` au precompute, sauté au profit du suivant."""
        _zoe, aaron = self._deux_noms()
        for commande in (
            Command.create({"name": "Zz Neuf essai"}),
            (0, 0, {"name": "Zz Neuf essai"}),
        ):
            with self.subTest(commande=commande):
                booking = self._reservation(
                    partner_ids=[commande, Command.link(aaron.id)]
                )
                booking.invalidate_recordset()
                self.assertEqual(booking.partner_id.name, "Zz Neuf essai")
                self.assertEqual(len(booking.partner_ids), 2)
                self.assertIn(aaron, booking.partner_ids)

    def test_r2_demandeur_archive_reste_demandeur(self):
        """``partner_ids`` cache les contacts archivés ; le demandeur
        archivé cédait sa place au prochain changement des participants."""
        zoe, aaron = self._deux_noms()
        booking = self._reservation(partner_ids=[Command.set([zoe.id, aaron.id])])
        zoe.active = False
        tiers = self.env["res.partner"].create({"name": "Mm Tiers essai neuf"})
        booking.write({"partner_ids": [Command.link(tiers.id)]})
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, zoe)
        # Un retrait ordinaire n'atteint pas un contact archivé : l'ORM bâtit la
        # liste sans lui et la table le garde. Le retirer pour de bon (contexte
        # sans filtre) le remplace toujours.
        booking.write({"partner_ids": [Command.unlink(zoe.id)]})
        booking.invalidate_recordset()
        self.assertEqual(booking.partner_id, zoe)
        booking.with_context(active_test=False).write(
            {"partner_ids": [Command.unlink(zoe.id)]}
        )
        booking.invalidate_recordset()
        self.assertIn(booking.partner_id, aaron | tiers)

    # -- R3 ----------------------------------------------------------------

    def test_r3_organisateur_par_defaut_puis_celui_de_l_evenement(self):
        booking = self._reservation(self.lundi)
        self.assertTrue(booking.user_id)
        booking.meeting_id.user_id = self.usager
        self.assertEqual(booking.user_id, self.usager)

    # -- R4, R6 --------------------------------------------------------------

    def test_r4_debut_suit_l_evenement_et_deplanifier_le_vide(self):
        booking = self._reservation(self.lundi)
        plus_tard = self.lundi + timedelta(hours=2)
        booking.meeting_id.write(
            {"start": plus_tard, "stop": plus_tard + timedelta(hours=1)}
        )
        self.assertEqual(booking.start, plus_tard)
        Coeur.action_unschedule(booking)
        self.assertFalse(booking.meeting_id)
        self.assertFalse(booking.start)
        self.assertFalse(booking.stop)

    def test_r6_fin_debut_plus_duree(self):
        booking = self._reservation(self.lundi, duration=1.5)
        self.assertEqual(booking.stop, self.lundi + timedelta(hours=1.5))
        sans_debut = self._reservation()
        self.assertFalse(sans_debut.stop)

    # -- R5 ----------------------------------------------------------------

    def test_r5_duree_du_contexte_du_type_puis_de_l_evenement(self):
        neuve = self.Booking.new({"type_id": self.type.id})
        self.assertEqual(neuve.duration, self.type.duration)
        neuve = self.Booking.with_context(default_duration=2.5).new(
            {"type_id": self.type.id}
        )
        self.assertEqual(neuve.duration, 2.5)
        booking = self._reservation(self.lundi)
        self.assertEqual(booking.duration, 1.0)
        booking.meeting_id.write(
            {"stop": self.lundi + timedelta(hours=2), "duration": 2.0}
        )
        self.assertEqual(booking.duration, 2.0)

    # -- R7, R8 --------------------------------------------------------------

    def test_r7_combinaison_recalculee_au_changement_de_debut(self):
        premiere = self._reservation(self.lundi)
        self.assertEqual(premiere.combination_id, self.combi_a)
        seconde = self._reservation(self.lundi)
        self.assertEqual(seconde.combination_id, self.combi_b, "A est prise : B")
        seconde.start = self.lundi + timedelta(hours=3)
        self.assertEqual(seconde.combination_id, self.combi_b, "l'actuelle d'abord")
        manuelle = self._reservation(
            combination_auto_assign=False, combination_id=self.combi_b.id
        )
        manuelle.start = self.lundi + timedelta(hours=5)
        self.assertEqual(manuelle.combination_id, self.combi_b)

    def test_r8_meilleure_combinaison(self):
        sans_debut = self.Booking.new(
            {"type_id": self.type.id, "combination_id": self.combi_b.id}
        )
        self.assertEqual(Coeur._get_best_combination(sans_debut), self.combi_b)
        libre = self.Booking.new({"type_id": self.type.id, "start": self.lundi})
        self.assertEqual(Coeur._get_best_combination(libre), self.combi_a)
        self._reservation(self.lundi)
        self._reservation(self.lundi)
        pleine = self.Booking.new({"type_id": self.type.id, "start": self.lundi})
        self.assertFalse(Coeur._get_best_combination(pleine))
        with self.assertRaises(ValidationError):
            Coeur._get_best_combination(pleine.with_context(using_portal=True))

    # -- R9 ----------------------------------------------------------------

    def test_r9_lieu_et_lien_du_type(self):
        self.type.write(
            {
                "location": "Bureau essai",
                "videocall_location": "https://visio.invalid/a",
            }
        )
        booking = self._reservation(self.lundi)
        self.assertEqual(booking.location, "Bureau essai")
        self.assertEqual(booking.videocall_location, "https://visio.invalid/a")
        booking.meeting_id.location = "Ailleurs essai"
        self.assertEqual(booking.location, "Ailleurs essai")

    # -- R10, R11 -------------------------------------------------------------

    def test_r10_en_retard_selon_le_delai_du_type(self):
        self.type.modifications_deadline = 24
        maintenant = self.maintenant()
        bientot = self.Booking.new(
            {"type_id": self.type.id, "start": maintenant + timedelta(hours=2)}
        )
        loin = self.Booking.new(
            {"type_id": self.type.id, "start": maintenant + timedelta(days=3)}
        )
        rien = self.Booking.new({"type_id": self.type.id})
        for booking, attendu in ((bientot, True), (loin, False), (rien, False)):
            Coeur._compute_is_overdue(booking)
            self.assertEqual(booking.is_overdue, attendu)

    def test_r11_modifiable_sauf_en_retard_hors_gestionnaire_ou_au_portail(self):
        passee = self.Booking.new(
            {"type_id": self.type.id, "start": self.maintenant() - timedelta(hours=1)}
        )
        self.assertTrue(passee.is_overdue)
        self.assertTrue(passee.is_modifiable, "OdooBot est gestionnaire d'office")
        self.assertFalse(passee.with_context(using_portal=True).is_modifiable)
        self.assertFalse(passee.with_user(self.usager).is_modifiable)
        a_venir = self.Booking.new({"type_id": self.type.id, "start": self.lundi})
        self.assertTrue(
            a_venir.with_user(self.usager).with_context(using_portal=True).is_modifiable
        )

    # -- R12 ----------------------------------------------------------------

    def test_r12_controle_de_planification(self):
        type_bureau = self._type(
            "Type bureau essai cœur", self.horaire_bureau, [self.combi_a]
        )
        soir = self.lundi.replace(hour=20)
        evenement = self._evenement(soir)
        hors_heures = self.Booking.new(
            {
                "type_id": type_bureau.id,
                "partner_ids": [Command.set(self.demandeur.ids)],
                "combination_auto_assign": False,
                "combination_id": self.combi_a.id,
                "meeting_id": evenement.id,
                "start": soir,
                "duration": 1.0,
            }
        )
        with self.assertRaisesRegex(ValidationError, "Créneau indisponible"):
            Coeur._check_scheduling(hors_heures)
        sans_combinaison = self.Booking.new(
            {
                "type_id": self.type.id,
                "combination_auto_assign": False,
                "meeting_id": evenement.id,
                "start": soir,
                "duration": 1.0,
            }
        )
        with self.assertRaisesRegex(
            ValidationError, "Aucune ressource n'est attribuée"
        ):
            Coeur._check_scheduling(sans_combinaison)
        # Une réservation terminée n'est plus contrôlée.
        passe = self.lundi.replace(year=2020, hour=20)
        ancienne = self.Booking.new(
            {
                "type_id": type_bureau.id,
                "combination_auto_assign": False,
                "combination_id": self.combi_a.id,
                "meeting_id": self._evenement(passe).id,
                "start": passe,
                "duration": 1.0,
            }
        )
        Coeur._check_scheduling(ancienne)
        # Une combinaison archivée garde ses ressources.
        self.combi_b.active = False
        archivee = self.Booking.new(
            {
                "type_id": self.type.id,
                "combination_auto_assign": False,
                "combination_id": self.combi_b.id,
                "meeting_id": evenement.id,
                "start": soir,
                "duration": 1.0,
            }
        )
        Coeur._check_scheduling(archivee)

    # -- R16 ----------------------------------------------------------------

    def test_r16_contexte_du_calendrier_du_portail(self):
        booking = self._reservation()
        valeurs = booking._get_calendar_context(2030, 1)
        self.assertEqual(
            set(valeurs),
            {
                "booking",
                "calendar",
                "now",
                "res_lang",
                "slots",
                "start",
                "weekday_names",
            },
        )
        self.assertEqual(valeurs["start"].date(), date(2030, 1, 1))
        self.assertEqual((valeurs["start"].hour, valeurs["start"].minute), (0, 0))
        self.assertTrue(valeurs["now"].tzinfo)
        langue = valeurs["res_lang"]
        self.assertEqual(valeurs["calendar"].firstweekday, int(langue.week_start) - 1)
        self.assertIn(langue.week_start, valeurs["weekday_names"])
        self.assertIn(date(2030, 1, 31), valeurs["slots"])
        self.assertIn(date(2030, 2, 1), valeurs["slots"], "le mois plus la durée")

    # -- R17 ----------------------------------------------------------------

    def test_r17_synchronisation_de_l_evenement(self):
        Evenement = type(self.env["calendar.event"])
        contextes = {"create": [], "write": []}
        creer, ecrire = Evenement.create, Evenement.write

        def espion_creer(records, vals_list):
            contextes["create"].append(dict(records.env.context))
            return creer(records, vals_list)

        def espion_ecrire(records, vals):
            contextes["write"].append(dict(records.env.context))
            return ecrire(records, vals)

        with (
            patch.object(Evenement, "create", espion_creer),
            patch.object(Evenement, "write", espion_ecrire),
        ):
            booking = self._reservation(self.lundi)
            self.assertTrue(booking.meeting_id)
            self.assertIn(booking.id, contextes["create"][0]["syncing_booking_ids"])
            booking.duration = 2.0
            self.assertEqual(booking.meeting_id.stop, self.lundi + timedelta(hours=2))
            deplacement = [c for c in contextes["write"] if c.get("from_ui")]
            self.assertTrue(deplacement, "un déplacement est annoncé")
            self.assertIn(booking.id, deplacement[0]["syncing_booking_ids"])
        evenement = booking.meeting_id
        booking.start = False
        self.assertFalse(evenement.exists())

    # -- R18 ----------------------------------------------------------------

    def test_r18_valeurs_de_l_evenement(self):
        type_u = self._type("Type usager essai cœur", self.horaire, [self.combi_u])
        booking = self._reservation(self.lundi, type_id=type_u.id)
        valeurs = Coeur._prepare_meeting_vals(booking)
        self.assertEqual(valeurs["show_as"], "busy")
        self.assertFalse(valeurs["res_model_id"])
        self.assertFalse(valeurs["res_id"])
        self.assertEqual(valeurs["resource_booking_ids"], [Command.set(booking.ids)])
        self.assertEqual(valeurs["name"], f"{self.demandeur.name} - {type_u.name}")
        self.assertEqual(valeurs["user_id"], booking.user_id.id)
        self.assertEqual(
            (valeurs["start"], valeurs["stop"]), (booking.start, booking.stop)
        )
        partenaires = {commande[1] for commande in valeurs["partner_ids"]}
        self.assertTrue(
            all(commande[0] == Command.LINK for commande in valeurs["partner_ids"])
        )
        self.assertEqual(partenaires, {self.demandeur.id, self.usager.partner_id.id})
        booking.name = "Titre essai"
        self.assertEqual(Coeur._prepare_meeting_vals(booking)["name"], "Titre essai")

    # -- R19 ----------------------------------------------------------------

    def test_r19_nom_affiche(self):
        booking = self._reservation()
        self.assertEqual(
            booking.display_name, f"{self.demandeur.name} - {self.type.name}"
        )
        portail = booking.with_context(using_portal=True)
        self.assertEqual(portail.display_name, f"# {booking.id}")
        booking.start = self.lundi
        self.assertTrue(
            booking.display_name.endswith(" - " + booking.meeting_id.display_time),
            booking.display_name,
        )
        booking.name = "Titre essai"
        self.assertEqual(booking.display_name, "Titre essai")
        self.assertEqual(
            booking.with_context(using_portal=True).display_name,
            f"# {booking.id} - Titre essai",
        )

    # -- R20 ----------------------------------------------------------------

    def _activite(self, booking):
        return self.env["mail.activity"].create(
            {
                "res_model_id": self.env["ir.model"]._get_id("res.partner"),
                "res_id": self.demandeur.id,
                "activity_type_id": self.env.ref(
                    "bf_booking.mail_activity_data_resource_booking"
                ).id,
                "booking_id": booking.id,
                "user_id": self.env.user.id,
            }
        )

    def test_r20_activites_liees(self):
        booking = self._reservation()
        activite = self._activite(booking)
        booking.write({"name": "Écriture sans début"})
        booking.start = self.lundi
        self.assertEqual(activite.date_deadline, self.lundi.date())
        self.assertEqual(activite.calendar_event_id, booking.meeting_id)
        sans_debut = self._reservation()
        autre = self._activite(sans_debut)
        sans_debut.write({"meeting_id": False})
        self.assertGreater(autre.date_deadline.year, fields.Date.today().year + 900)
        evenement = booking.meeting_id
        booking.unlink()
        self.assertFalse(evenement.exists())
        self.assertFalse(activite.exists())

    # -- R21, R22 -------------------------------------------------------------

    def test_r21_abonnes_de_la_combinaison(self):
        booking = self._reservation()
        abonnes = booking._message_auto_subscribe_followers(
            {"combination_id": self.combi_u.id}, []
        )
        self.assertIn(
            (self.usager.partner_id.id, [], "bf_booking.message_combination_assigned"),
            abonnes,
        )
        par_lui = booking.with_user(self.usager)._message_auto_subscribe_followers(
            {"combination_id": self.combi_u.id}, []
        )
        self.assertIn((self.usager.partner_id.id, [], False), par_lui)
        # Un usager actif garde son partenaire actif : seul le SQL l'archive.
        self.env.cr.execute(
            "UPDATE res_partner SET active = false WHERE id = %s",
            [self.usager.partner_id.id],
        )
        self.usager.partner_id.invalidate_recordset(["active"])
        self.assertFalse(
            [
                a
                for a in booking._message_auto_subscribe_followers(
                    {"combination_id": self.combi_u.id}, []
                )
                if a[0] == self.usager.partner_id.id
            ]
        )

    def test_r22_destinataires_suggeres(self):
        booking = self._reservation()
        suggeres = booking._message_get_suggested_recipients()
        self.assertIn(self.demandeur.id, [s.get("partner_id") for s in suggeres])

    # -- R23 ----------------------------------------------------------------

    def test_r23_planifier(self):
        booking = self._reservation(duration=1.5)
        action = booking.action_schedule()
        self.assertEqual(action["res_model"], "calendar.event")
        self.assertEqual([v[1] for v in action["views"]], ["calendar", "list", "form"])
        contexte = action["context"]
        self.assertEqual(contexte["calendar_slot_duration"], "01:30")
        self.assertEqual(
            contexte["default_resource_booking_ids"], [Command.set(booking.ids)]
        )
        self.assertEqual(contexte["default_name"], "")
        self.assertFalse(contexte["default_res_model_id"])
        self.assertFalse(contexte["default_res_id"])

    def _planifier_depuis_l_agenda(self, booking, debut):
        """Ce que fait l'agenda que « Planifier » ouvre : créer l'événement avec
        le contexte de l'action, pour une réservation sans heure ni combinaison.
        """
        contexte = booking.action_schedule()["context"]
        evenement = (
            self.env["calendar.event"]
            .with_context(**contexte)
            .create(
                {
                    "name": "Planifiée depuis l'agenda",
                    "start": debut,
                    "stop": debut + timedelta(hours=1),
                }
            )
        )
        self.env.flush_all()
        return evenement

    def test_r23_planifier_depuis_l_agenda_a_cote_d_un_autre_evenement(self):
        # La réservation recevait son événement avant sa
        # combinaison. Une lecture en base pendant le choix de la combinaison
        # écrivait la ligne à moitié (contrainte SQL rompue), et la
        # synchronisation réécrivait l'événement encore en création.
        booking = self._reservation()
        self.assertFalse(booking.combination_id)
        # Un événement sans réservation, au même moment : la famille lit les
        # réservations de chaque événement de la fenêtre.
        self._evenement(self.lundi)
        evenement = self._planifier_depuis_l_agenda(booking, self.lundi)
        self.assertEqual(booking.meeting_id, evenement)
        self.assertEqual(booking.start, self.lundi)
        self.assertEqual(booking.combination_id, self.combi_a)
        # La synchronisation a suivi la création : le demandeur est invité.
        self.assertIn(self.demandeur, evenement.partner_ids)

    def test_r23_planifier_accepte_d_office_la_seule_combinaison_choisie_a_la_main(
        self,
    ):
        # La synchronisation d'après création passait par le repli sur
        # l'événement existant, qui désigne l'usager de toute combinaison.
        # « Planifier » suit la création ordinaire (7.1). On
        # lit ce que le cœur désigne : la famille retouche ensuite l'état des
        # participants d'un événement planifié, à sa façon.
        type_u = self._type("Type usager planifier", self.horaire, [self.combi_u])
        usager = self.usager.partner_id
        designes = []
        cible = CalendarEvent._participants_acceptes_d_office

        def espion(evenement):
            resultat = cible(evenement)
            designes.append(resultat)
            return resultat

        def planifier(booking, debut):
            designes.clear()
            with patch.object(CalendarEvent, "_participants_acceptes_d_office", espion):
                self._planifier_depuis_l_agenda(booking, debut)
            self.assertTrue(designes)
            return booking.meeting_id.attendee_ids.filtered(
                lambda a: a.partner_id == usager
            )

        automatique = self._reservation(type_id=type_u.id)
        participant = planifier(automatique, self.lundi)
        self.assertTrue(automatique.combination_auto_assign)
        self.assertEqual(automatique.combination_id, self.combi_u)
        self.assertFalse(any(usager in lot for lot in designes))
        self.assertEqual(participant.state, "needsAction")
        manuelle = self._reservation(
            type_id=type_u.id,
            combination_auto_assign=False,
            combination_id=self.combi_u.id,
        )
        planifier(manuelle, self.lundi + timedelta(hours=2))
        self.assertTrue(any(usager in lot for lot in designes))

    def test_r23_evenements_crees_ensemble_ne_se_designent_pas_l_un_l_autre(self):
        # Trois événements créés d'un seul appel (API), chacun avec sa
        # réservation. La synchronisation nommait les réservations de TOUT le
        # lot dans son contexte : l'usager de la combinaison choisie à la main
        # sur le deuxième était accepté d'office sur les autres.
        # Un automatique avant ET après le manuel : la fuite ne doit aller
        # dans aucun sens. On lit ce que le cœur désigne pour chaque
        # événement, comme pour « Planifier ».
        type_u = self._type("Type usager lot", self.horaire, [self.combi_u])
        usager = self.usager.partner_id
        automatique = self._reservation(type_id=type_u.id)
        manuelle = self._reservation(
            type_id=type_u.id,
            combination_auto_assign=False,
            combination_id=self.combi_u.id,
        )
        apres = self._reservation(type_id=type_u.id)
        designes = []
        cible = CalendarEvent._participants_acceptes_d_office

        def espion(evenement):
            resultat = cible(evenement)
            designes.append((evenement.ids, resultat))
            return resultat

        with patch.object(CalendarEvent, "_participants_acceptes_d_office", espion):
            premier, second, troisieme = self.env["calendar.event"].create(
                [
                    {
                        "name": "Lot, attribution automatique",
                        "start": self.lundi,
                        "stop": self.lundi + timedelta(hours=1),
                        "resource_booking_ids": [Command.set(automatique.ids)],
                    },
                    {
                        "name": "Lot, combinaison à la main",
                        "start": self.lundi + timedelta(hours=2),
                        "stop": self.lundi + timedelta(hours=3),
                        "resource_booking_ids": [Command.set(manuelle.ids)],
                    },
                    {
                        "name": "Lot, attribution automatique après",
                        "start": self.lundi + timedelta(hours=4),
                        "stop": self.lundi + timedelta(hours=5),
                        "resource_booking_ids": [Command.set(apres.ids)],
                    },
                ]
            )
        self.assertEqual(automatique.meeting_id, premier)
        self.assertEqual(manuelle.meeting_id, second)
        self.assertEqual(apres.meeting_id, troisieme)
        self.assertEqual(automatique.combination_id, self.combi_u)
        self.assertEqual(apres.combination_id, self.combi_u)
        self.assertIn(usager, premier.partner_ids)
        self.assertIn(usager, troisieme.partner_ids)
        # La synchronisation d'après création a bien désigné, sur chaque
        # événement existant : sans ces lectures, l'essai ne mesurerait rien.
        sur_premier = [lot for ids, lot in designes if ids == premier.ids]
        sur_second = [lot for ids, lot in designes if ids == second.ids]
        sur_troisieme = [lot for ids, lot in designes if ids == troisieme.ids]
        self.assertTrue(sur_premier)
        self.assertTrue(sur_second)
        self.assertTrue(sur_troisieme)
        self.assertFalse(any(usager in lot for lot in sur_premier))
        self.assertTrue(any(usager in lot for lot in sur_second))
        self.assertFalse(any(usager in lot for lot in sur_troisieme))

    def test_r23_planifier_sans_combinaison_libre_est_refuse_proprement(self):
        for combinaison in (self.combi_a, self.combi_b):
            self._reservation(
                self.lundi,
                combination_auto_assign=False,
                combination_id=combinaison.id,
            )
        booking = self._reservation()
        # Un refus de validation, pas une erreur de base de données.
        with self.assertRaises(ValidationError):
            self._planifier_depuis_l_agenda(booking, self.lundi)

    def test_r23_planifier_deux_fois_depuis_le_meme_agenda_est_refuse(self):
        # L'agenda de « Planifier » garde la réservation en valeur par défaut :
        # un deuxième événement l'y déplaçait.
        booking = self._reservation()
        contexte = booking.action_schedule()["context"]
        premier = self._planifier_depuis_l_agenda(booking, self.lundi)
        autre_jour = self.lundi + timedelta(days=2)
        with self.assertRaisesRegex(UserError, "déjà planifiée"):
            self.env["calendar.event"].with_context(**contexte).create(
                {
                    "name": "Deuxième clic dans le même agenda",
                    "start": autre_jour,
                    "stop": autre_jour + timedelta(hours=1),
                }
            )
        # Le formulaire complet de l'agenda envoie un lien, pas la valeur par défaut.
        with self.assertRaisesRegex(UserError, "déjà planifiée"):
            self.env["calendar.event"].create(
                {
                    "name": "Lien explicite",
                    "start": autre_jour,
                    "stop": autre_jour + timedelta(hours=1),
                    "resource_booking_ids": [Command.link(booking.id)],
                }
            )
        self.assertEqual(booking.meeting_id, premier)
        self.assertEqual(booking.start, self.lundi)

    def test_r23_un_appel_qui_lie_deux_fois_la_meme_reservation_est_refuse(self):
        # La réservation finissait sur le dernier événement, les autres
        # restaient en base sans elle, leurs invitations parties.
        Evenement = self.env["calendar.event"]
        mardi = self.lundi + timedelta(days=1)
        mercredi = self.lundi + timedelta(days=2)

        def vals(nom, debut, **autres):
            return dict(
                name=nom, start=debut, stop=debut + timedelta(hours=1), **autres
            )

        booking = self._reservation()
        autre = self._reservation()
        defaut = booking.action_schedule()["context"]
        lots = {
            "nommée par deux événements": (
                Evenement,
                [
                    vals(
                        "E1",
                        self.lundi,
                        resource_booking_ids=[Command.set(booking.ids)],
                    ),
                    vals("E2", mardi, resource_booking_ids=[Command.link(booking.id)]),
                ],
            ),
            "deux événements sous la valeur par défaut": (
                Evenement.with_context(**defaut),
                [vals("O1", self.lundi), vals("O2", mardi)],
            ),
            "nommée, puis par défaut, une autre entre les deux": (
                Evenement.with_context(**defaut),
                [
                    vals(
                        "E1",
                        self.lundi,
                        resource_booking_ids=[Command.set(booking.ids)],
                    ),
                    vals("E2", mardi, resource_booking_ids=[Command.set(autre.ids)]),
                    vals("O3", mercredi),
                ],
            ),
            # L'ORM lit une liste d'ids, un tuple ou un recordset comme un `set`.
            "nommée par une liste d'ids, puis par un tuple": (
                Evenement,
                [
                    vals("E1", self.lundi, resource_booking_ids=booking.ids),
                    vals("E2", mardi, resource_booking_ids=tuple(booking.ids)),
                ],
            ),
            "deux événements sous une valeur par défaut en liste d'ids": (
                Evenement.with_context(default_resource_booking_ids=booking.ids),
                [vals("O1", self.lundi), vals("O2", mardi)],
            ),
            "nommée par un recordset, puis par une liste d'ids": (
                Evenement,
                [
                    vals("E1", self.lundi, resource_booking_ids=booking),
                    vals("E2", mardi, resource_booking_ids=booking.ids),
                ],
            ),
        }
        # Le refus vient AVANT toute création : `assertRaises` annule son
        # savepoint, compter les événements après coup ne le dirait pas.
        crees = []
        creer = type(Evenement)._create

        def espion(modele, data_list):
            crees.extend(data_list)
            return creer(modele, data_list)

        for cas, (modele, vals_list) in lots.items():
            with self.subTest(cas=cas):
                crees.clear()
                with (
                    patch.object(type(Evenement), "_create", espion),
                    self.assertRaises(UserError) as refus,
                ):
                    modele.create(vals_list)
                self.assertIn("un seul événement", str(refus.exception))
                self.assertFalse(crees)
                self.assertFalse(booking.meeting_id)
                self.assertFalse(autre.meeting_id)
        # Une valeur par défaut en liste de dicts fait naître une réservation
        # neuve avec l'événement (`Command.create`) : rien à lier, rien à refuser.
        neuve = Evenement.with_context(
            default_resource_booking_ids=[
                {
                    "type_id": self.type.id,
                    "partner_ids": [Command.set(self.demandeur.ids)],
                }
            ]
        ).create([vals("Neuve", mercredi)])
        self.assertEqual(len(neuve.resource_booking_ids), 1)
        # Le témoin de l'espion : une création ordinaire passe par lui.
        with patch.object(type(Evenement), "_create", espion):
            Evenement.create([vals("Témoin", mercredi)])
        self.assertTrue(crees)
        # Nommée deux fois par UN événement : un seul lien, pas un doublon.
        evenement = Evenement.create(
            [
                vals(
                    "E",
                    self.lundi,
                    resource_booking_ids=[
                        Command.set(booking.ids),
                        Command.link(booking.id),
                    ],
                )
            ]
        )
        self.assertEqual(booking.meeting_id, evenement)

    def test_combinaison_d_une_reservation_planifiee_ne_se_supprime_pas(self):
        # La base vidait `combination_id` sans passer par l'ORM : la
        # réservation restait planifiée sans ressource.
        planifiee = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        self.assertTrue(planifiee.meeting_id)
        with self.assertRaisesRegex(UserError, "réservations planifiées"):
            self.combi_a.unlink()
        self.assertEqual(planifiee.combination_id, self.combi_a)
        # Archivée en gardant son événement (la famille le garde à
        # l'annulation), elle la retient encore pour la suppression, comme la
        # contrainte SQL d'avant.
        self._archiver_en_gardant_l_evenement(planifiee)
        with self.assertRaisesRegex(UserError, "réservations planifiées"):
            self.combi_a.unlink()
        self._desarchiver_sans_controle(planifiee)
        # Le gestionnaire d'une seule société, à qui la règle cache la
        # réservation d'un type d'une autre : la garde cherche en sudo.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai suppression"}
        )
        self.type.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-suppression",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.assertEqual(gestionnaire.company_ids, self.env.company)
        self.env.invalidate_all()
        self.assertFalse(planifiee.with_user(gestionnaire).has_access("read"))
        with self.assertRaisesRegex(UserError, "réservations planifiées"):
            self.combi_a.with_user(gestionnaire).unlink()
        self.type.company_id = self.env.company
        # Déplanifiée, elle ne retient plus la combinaison.
        planifiee.action_unschedule()
        self.assertFalse(planifiee.meeting_id)
        self.combi_a.unlink()
        self.assertFalse(self.combi_a.exists())

    def test_ressource_d_une_reservation_planifiee_ne_se_supprime_pas(self):
        # La base retirait la ressource de la combinaison sans passer par
        # l'ORM : la réservation restait planifiée sur une combinaison vide,
        # et le créneau ne retenait plus la salle.
        planifiee = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        self.assertTrue(planifiee.meeting_id)
        with self.assertRaisesRegex(UserError, "Cette ressource"):
            self.ressource_a.unlink()
        self.assertEqual(self.combi_a.resource_ids, self.ressource_a)
        # La salle reste tenue : une deuxième réservation au même créneau,
        # sur la même combinaison, est refusée.
        with self.assertRaises(ValidationError):
            self._reservation(
                self.lundi,
                combination_auto_assign=False,
                combination_id=self.combi_a.id,
            )
        # Archivée en gardant son événement, elle la retient encore pour la
        # suppression.
        self._archiver_en_gardant_l_evenement(planifiee)
        with self.assertRaisesRegex(UserError, "Cette ressource"):
            self.ressource_a.unlink()
        self._desarchiver_sans_controle(planifiee)
        # Le gestionnaire d'une seule société, à qui la règle cache la
        # réservation d'un type d'une autre : la garde cherche en sudo.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai suppression de ressource"}
        )
        self.type.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-suppression-ressource",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.assertEqual(gestionnaire.company_ids, self.env.company)
        self.env.invalidate_all()
        self.assertFalse(planifiee.with_user(gestionnaire).has_access("read"))
        with self.assertRaisesRegex(UserError, "Cette ressource"):
            self.ressource_a.with_user(gestionnaire).unlink()
        self.type.company_id = self.env.company
        # Déplanifiée, elle ne retient plus la ressource.
        planifiee.action_unschedule()
        self.ressource_a.unlink()
        self.assertFalse(self.ressource_a.exists())

    def _passer(self, reservation, jours=2):
        """Reporter l'événement dans le passé, sans rejouer les contrôles."""
        debut = fields.Datetime.now() - timedelta(days=jours, hours=1)
        self.env.cr.execute(
            "UPDATE calendar_event SET start = %s, stop = %s WHERE id = %s",
            (debut, debut + timedelta(hours=1), reservation.meeting_id.id),
        )
        self.env.invalidate_all()

    def test_ressource_d_une_reservation_a_venir_ne_s_archive_pas(self):
        # Archivée, la ressource sortait de sa combinaison à la lecture : la
        # réservation restait planifiée au nom d'une ressource partie, sans
        # refus ni avis.
        planifiee = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        with self.assertRaisesRegex(UserError, "avant de l'archiver"):
            self.ressource_a.action_archive()
        with self.assertRaisesRegex(UserError, "avant de l'archiver"):
            self.ressource_a.write({"active": False, "name": "Salle A partie"})
        self.assertTrue(self.ressource_a.active)
        self.assertEqual(self.combi_a.resource_ids, self.ressource_a)
        # Une combinaison archivée retient encore ses ressources.
        self.combi_a.active = False
        with self.assertRaisesRegex(UserError, "avant de l'archiver"):
            self.ressource_a.action_archive()
        self.combi_a.active = True
        # Archivée (annulée), la réservation ne retient plus, même si elle a
        # gardé son événement.
        self._archiver_en_gardant_l_evenement(planifiee)
        self.ressource_a.action_archive()
        self.assertFalse(self.ressource_a.active)
        self.ressource_a.action_unarchive()
        self._desarchiver_sans_controle(planifiee)
        # Le gestionnaire d'une seule société, à qui la règle cache la
        # réservation d'un type d'une autre : la garde cherche en sudo.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai archivage de ressource"}
        )
        self.type.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-archivage-ressource",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.env.invalidate_all()
        self.assertFalse(planifiee.with_user(gestionnaire).has_access("read"))
        with self.assertRaisesRegex(UserError, "avant de l'archiver"):
            self.ressource_a.with_user(gestionnaire).action_archive()
        self.type.company_id = self.env.company
        # Qui n'a pas le droit d'écrire la ressource reçoit le refus d'accès,
        # le même qu'elle soit tenue ou non : le refus ne lui apprend rien.
        interne = new_test_user(
            self.env,
            login="coeur-interne-archivage-ressource",
            groups="base.group_user",
        )
        for ressource in (self.ressource_a, self.ressource_b):
            with self.assertRaises(AccessError):
                ressource.with_user(interne).action_archive()
        # Déplanifiée, elle ne retient plus : la ressource s'archive, puis
        # revient.
        planifiee.action_unschedule()
        self.ressource_a.action_archive()
        self.assertFalse(self.ressource_a.active)
        self.ressource_a.action_unarchive()
        self.assertTrue(self.ressource_a.active)

    def test_ressource_d_une_reservation_passee_s_archive(self):
        # Le passé ne retient pas : une ressource qui a servi doit pouvoir
        # partir. Une réservation EN COURS, elle, retient encore.
        planifiee = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        maintenant = fields.Datetime.now()
        self.env.cr.execute(
            "UPDATE calendar_event SET start = %s, stop = %s WHERE id = %s",
            (
                maintenant - timedelta(minutes=30),
                maintenant + timedelta(minutes=30),
                planifiee.meeting_id.id,
            ),
        )
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "avant de l'archiver"):
            self.ressource_a.action_archive()
        self._passer(planifiee)
        self.ressource_a.action_archive()
        self.assertFalse(self.ressource_a.active)
        self.assertTrue(planifiee.meeting_id)

    def test_ressource_deja_archivee_se_reecrit(self):
        # Une ressource déjà archivée (avant la garde) ne se voit pas refuser
        # une écriture qui la laisse archivée.
        self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        self.env.cr.execute(
            "UPDATE resource_resource SET active = false WHERE id = %s",
            (self.ressource_a.id,),
        )
        self.env.invalidate_all()
        self.ressource_a.write({"active": False, "name": "Salle A déjà partie"})
        self.assertEqual(self.ressource_a.name, "Salle A déjà partie")

    def test_employe_d_une_reservation_a_venir_ne_s_archive_pas(self):
        if "hr.employee" not in self.env:
            self.skipTest("hr n'est pas installé sur cette base")
        employe = self.env["hr.employee"].create(
            {
                "name": "Employée essai archivage",
                "resource_calendar_id": self.horaire.id,
            }
        )
        combi = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(employe.resource_id.ids)]}
        )
        type_e = self._type("Type employée archivage", self.horaire, [combi])
        planifiee = self._reservation(
            self.lundi,
            type_id=type_e.id,
            combination_auto_assign=False,
            combination_id=combi.id,
        )
        # Archiver l'employé archive sa ressource (champ lié) : refusé, même
        # par un gestionnaire RH qui n'a pas le groupe Réservations.
        rh = new_test_user(
            self.env,
            login="coeur-rh-archivage-employe",
            groups="base.group_user,hr.group_hr_manager",
        )
        self.assertFalse(planifiee.with_user(rh).has_access("read"))
        # L'employé s'écrit AVANT sa ressource : comme une requête de
        # l'interface, le refus doit tout annuler (savepoint), puis on relit
        # la base, le cache de l'ORM ne se défait pas.
        with (
            self.assertRaisesRegex(UserError, "avant de l'archiver"),
            self.env.cr.savepoint(),
        ):
            employe.with_user(rh).action_archive()
        self.env.invalidate_all()
        self.assertTrue(employe.active)
        self.assertTrue(employe.resource_id.active)
        self._passer(planifiee)
        employe.with_user(rh).action_archive()
        self.assertFalse(employe.resource_id.active)

    def test_r23_confirmer(self):
        type_u = self._type("Type usager confirmer essai", self.horaire, [self.combi_u])
        booking = self._reservation(self.lundi, type_id=type_u.id)
        Coeur.action_confirm(booking)
        participants = booking.meeting_id.attendee_ids
        self.assertIn(self.usager.partner_id, participants.partner_id)
        demandeur = participants.filtered(lambda a: a.partner_id == self.demandeur)
        self.assertEqual(demandeur.state, "accepted")
        self.assertEqual(booking.state, "confirmed")
        moi = self.env.user.partner_id
        booking.meeting_id.partner_ids = [Command.link(moi.id)]
        Coeur.action_confirm(booking.with_context(confirm_own_attendance=True))
        self.assertEqual(
            booking.meeting_id.attendee_ids.filtered(
                lambda a: a.partner_id == moi
            ).state,
            "accepted",
        )

    def test_r23_deplanifier_garde_les_activites(self):
        booking = self._reservation(self.lundi)
        activite = self._activite(booking)
        booking.write({"meeting_id": booking.meeting_id.id})
        self.assertTrue(activite.calendar_event_id)
        evenement = booking.meeting_id
        Coeur.action_unschedule(booking)
        self.assertFalse(evenement.exists())
        self.assertTrue(activite.exists())
        self.assertFalse(activite.calendar_event_id)
        self.assertEqual(booking.state, "pending")

    def test_r23_annuler_archive_et_efface_le_jeton(self):
        booking = self._reservation(self.lundi)
        booking._portal_ensure_token()
        Coeur.action_cancel(booking)
        self.assertFalse(booking.active)
        self.assertFalse(booking.access_token)
        self.assertEqual(booking.state, "canceled")
        booking.toggle_active()
        self.assertTrue(booking.active)

    def test_r23_ouvrir_le_portail(self):
        booking = self._reservation()
        action = booking.action_open_portal()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertTrue(action["url"].startswith(f"/my/bookings/{booking.id}"))

    # -- R25, R28 -------------------------------------------------------------

    def test_r25_adresse_du_portail(self):
        booking = self._reservation()
        self.assertEqual(booking.access_url, f"/my/bookings/{booking.id}")

    def test_r28_etiquettes_du_type_au_formulaire(self):
        etiquette = self.env["calendar.event.type"].create(
            {"name": "Étiquette essai cœur"}
        )
        self.type.categ_ids = etiquette
        booking = self.Booking.new({"type_id": self.type.id})
        booking._onchange_type_id_categ_ids()
        self.assertEqual(booking.categ_ids._origin, etiquette)
        par_orm = self._reservation()
        self.assertFalse(par_orm.categ_ids, "sans effet sur une écriture par l'ORM")

    # -- Combinaison qui rétrécit ---------------------------------------------

    def _combinaison_duo(self):
        duo = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set((self.ressource_a | self.ressource_b).ids)]}
        )
        type_duo = self._type("Type duo essai retrait", self.horaire, [duo])
        planifiee = self._reservation(
            self.lundi,
            type_id=type_duo.id,
            combination_auto_assign=False,
            combination_id=duo.id,
        )
        self.assertTrue(planifiee.meeting_id)
        return duo, planifiee

    def _deplacer_l_evenement(self, reservation, debut, fin):
        """Placer l'événement sans rejouer les contrôles."""
        self.env.cr.execute(
            "UPDATE calendar_event SET start = %s, stop = %s WHERE id = %s",
            (debut, fin, reservation.meeting_id.id),
        )
        self.env.invalidate_all()

    def _retrait_refuse(self, combinaison, vals):
        """Le refus vient après l'écriture : le savepoint la défait, puis on
        relit la base (assertRaisesRegex n'en ouvre pas, et le cache de l'ORM
        ne se défait pas)."""
        with (
            self.assertRaisesRegex(UserError, "libérerait son créneau"),
            self.env.cr.savepoint(),
        ):
            combinaison.write(vals)
        self.env.invalidate_all()

    def test_combinaison_d_une_reservation_a_venir_ne_retrecit_pas(self):
        # Retirer la salle d'une combinaison {salle, autre} était accepté : la
        # réservation restait planifiée sur le reste, et la salle se laissait
        # réserver à la même heure.
        duo, planifiee = self._combinaison_duo()
        retirer_a = {"resource_ids": [Command.unlink(self.ressource_a.id)]}
        self._retrait_refuse(duo, retirer_a)
        self.assertEqual(duo.resource_ids, self.ressource_a | self.ressource_b)
        self._retrait_refuse(duo, {"resource_ids": [Command.set(self.ressource_b.ids)]})
        self.assertEqual(duo.resource_ids, self.ressource_a | self.ressource_b)
        # La salle reste tenue : une réservation de la salle seule, au même
        # créneau, est refusée.
        with self.assertRaises(ValidationError):
            self._reservation(
                self.lundi,
                combination_auto_assign=False,
                combination_id=self.combi_a.id,
            )
        # Une combinaison archivée retient encore ses ressources.
        duo.active = False
        self._retrait_refuse(duo, retirer_a)
        duo.active = True
        # Archivée (annulée), la réservation ne retient plus, même si elle a
        # gardé son événement.
        self._archiver_en_gardant_l_evenement(planifiee)
        with self.env.cr.savepoint() as point:
            duo.write(retirer_a)
            self.assertEqual(duo.resource_ids, self.ressource_b)
            point.rollback()
        self.env.invalidate_all()
        self._desarchiver_sans_controle(planifiee)
        # Le gestionnaire d'une seule société, à qui la règle cache la
        # réservation d'un type d'une autre : la garde cherche en sudo.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai retrait de ressource"}
        )
        planifiee.type_id.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-retrait-ressource",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.env.invalidate_all()
        self.assertFalse(planifiee.with_user(gestionnaire).has_access("read"))
        self._retrait_refuse(duo.with_user(gestionnaire), retirer_a)
        planifiee.type_id.company_id = self.env.company
        # En cours, elle retient encore.
        maintenant = fields.Datetime.now()
        self._deplacer_l_evenement(
            planifiee,
            maintenant - timedelta(minutes=30),
            maintenant + timedelta(minutes=30),
        )
        self._retrait_refuse(duo, retirer_a)
        self.assertEqual(duo.resource_ids, self.ressource_a | self.ressource_b)

    def test_combinaison_retrecit_sans_reservation_a_venir_ou_se_remplace(self):
        duo, planifiee = self._combinaison_duo()
        # Remplacer passe : R12 contrôle la remplaçante.
        salle_c = self.env["resource.resource"].create(
            {
                "name": "Salle C essai retrait",
                "resource_type": "material",
                "calendar_id": self.horaire.id,
                "tz": "UTC",
            }
        )
        duo.write(
            {
                "resource_ids": [
                    Command.unlink(self.ressource_a.id),
                    Command.link(salle_c.id),
                ]
            }
        )
        self.assertEqual(duo.resource_ids, self.ressource_b | salle_c)
        # Ajouter passe aussi.
        duo.write({"resource_ids": [Command.link(self.ressource_a.id)]})
        # Une réservation finie ne retient pas.
        maintenant = fields.Datetime.now()
        self._deplacer_l_evenement(
            planifiee,
            maintenant - timedelta(days=2, hours=1),
            maintenant - timedelta(days=2),
        )
        duo.write({"resource_ids": [Command.unlink(salle_c.id)]})
        self.assertEqual(duo.resource_ids, self.ressource_a | self.ressource_b)
        # Déplanifiée, elle ne retient plus.
        self._deplacer_l_evenement(
            planifiee, self.lundi, self.lundi + timedelta(hours=1)
        )
        planifiee.action_unschedule()
        duo.write({"resource_ids": [Command.unlink(self.ressource_a.id)]})
        self.assertEqual(duo.resource_ids, self.ressource_b)

    def test_combinaison_compte_ses_seules_ressources_actives(self):
        # R12 lit les ressources actives : une remplaçante archivée ne
        # remplace rien, même sous active_test=False ; retirer une ressource
        # déjà archivée ne fait rien rétrécir.
        duo, _planifiee = self._combinaison_duo()
        salle_d = self.env["resource.resource"].create(
            {
                "name": "Salle D essai retrait",
                "resource_type": "material",
                "calendar_id": self.horaire.id,
                "tz": "UTC",
            }
        )
        salle_d.action_archive()
        # Elle n'y entre même plus : R12 refuse une combinaison tenue qui
        # porterait une ressource archivée. La famille réécrit le
        # message de R12 : seul le refus compte ici.
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            duo.with_context(active_test=False).write(
                {
                    "resource_ids": [
                        Command.unlink(self.ressource_a.id),
                        Command.link(salle_d.id),
                    ]
                }
            )
        self.env.invalidate_all()
        self.assertEqual(
            duo.with_context(active_test=False).resource_ids,
            self.ressource_a | self.ressource_b,
        )
        # Une archivée déjà liée (donnée d'avant) se retire sans rien faire
        # rétrécir. Elle ne se retire que sous active_test=False : sans lui,
        # Odoo garde le lien vers ce qu'il ne lit pas.
        self.env.cr.execute(
            "INSERT INTO resource_booking_combination_resource_resource_rel "
            "(resource_booking_combination_id, resource_resource_id) "
            "VALUES (%s, %s)",
            (duo.id, salle_d.id),
        )
        self.env.invalidate_all()
        duo.with_context(active_test=False).write(
            {"resource_ids": [Command.unlink(salle_d.id)]}
        )
        self.assertEqual(
            duo.with_context(active_test=False).resource_ids,
            self.ressource_a | self.ressource_b,
        )

    def test_combinaison_ne_perd_pas_une_ressource_que_la_regle_cache(self):
        # Le gestionnaire d'une seule société ne voit pas la salle d'une autre.
        # En 2.2.5, la relecture en sudo laissait au cache la liste entière, et
        # Command.set de ce qu'il voit la retirait, remplacée ou non. Relue
        # en base à son nom, la liste est filtrée : elle reste.
        duo, _planifiee = self._combinaison_duo()
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai ressource cachée"}
        )
        self.ressource_b.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-ressource-cachee",
            groups="base.group_user,bf_booking.group_manager",
        )
        salle_n = self.env["resource.resource"].create(
            {
                "name": "Salle N essai ressource cachée",
                "resource_type": "material",
                "calendar_id": self.horaire.id,
                "tz": "UTC",
            }
        )
        self.env.invalidate_all()
        vue = duo.with_user(gestionnaire)
        self.assertEqual(vue.resource_ids, self.ressource_a)
        a_b = self.ressource_a | self.ressource_b
        for commandes in (
            [Command.set(self.ressource_a.ids)],
            [Command.unlink(self.ressource_b.id)],
            [Command.set((self.ressource_a | salle_n).ids)],
        ):
            # Une lecture en sudo juste avant ne change rien.
            self.assertTrue(duo.sudo().resource_ids)
            vue.write({"resource_ids": commandes})
            self.env.invalidate_all()
            self.assertIn(self.ressource_b, duo.resource_ids)
        a_b = a_b | salle_n
        self.assertEqual(duo.resource_ids, a_b)
        self.env.invalidate_all()
        self.assertEqual(vue.resource_ids, self.ressource_a | salle_n)
        # Ce qu'il voit, il ne le retire pas d'une combinaison tenue sans le
        # remplacer, même quand le cache garde la liste lue à son nom.
        self._retrait_refuse(
            vue, {"resource_ids": [Command.unlink(self.ressource_a.id)]}
        )
        self.assertEqual(duo.resource_ids, a_b)

    # -- Réservation annulée, ressource archivée -------------------------

    def _archiver_en_gardant_l_evenement(self, reservation):
        """Archiver une réservation garde son événement (la famille le garde
        exprès, marqué annulé)."""
        reservation.active = False
        self.env.flush_all()
        self.assertTrue(reservation.meeting_id)

    def _desarchiver_sans_controle(self, reservation):
        self.env.cr.execute(
            "UPDATE resource_booking SET active = true WHERE id = %s",
            (reservation.id,),
        )
        self.env.invalidate_all()

    def test_reservation_archivee_ne_retient_rien(self):
        # Archivée, une réservation est annulée : elle ne retient pas son
        # créneau, même si elle a gardé son événement (la famille le garde,
        # marqué annulé).
        gardee = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        self._archiver_en_gardant_l_evenement(gardee)
        self.assertEqual(gardee.state, "canceled")
        reprise = self._reservation(
            self.lundi, combination_auto_assign=False, combination_id=self.combi_a.id
        )
        self.assertTrue(reprise.meeting_id)
        # La désarchiver la soumet de nouveau à R12 : le créneau est repris.
        # Seul le contrôle du cœur est éprouvé : la famille laisse passer son
        # équipe quand elle écrit `active` sans le bouton.
        self._desarchiver_sans_controle(gardee)
        with self.assertRaises(ValidationError):
            Coeur._check_scheduling(gardee)
        self.env.cr.execute(
            "UPDATE resource_booking SET active = false WHERE id = %s", (gardee.id,)
        )
        self.env.invalidate_all()
        self.assertFalse(gardee.active)
        # R12 ne contrôle pas une annulée : changer sa combinaison passe, même
        # vers celle dont le créneau est repris.
        gardee.combination_id = self.combi_b
        self.env.flush_all()
        gardee.combination_id = self.combi_a
        self.env.flush_all()

    def test_combinaison_d_une_ressource_archivee_n_est_plus_libre(self):
        # Une fois la ressource archivée, sa combinaison restait offerte, et
        # une réservation s'y planifiait au nom de la ressource partie.
        duo = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set((self.ressource_a | self.ressource_b).ids)]}
        )
        type_duo = self._type("Type duo essai archivée", self.horaire, [duo])
        type_deux = self._type(
            "Type deux essai archivée", self.horaire, [duo, self.combi_u]
        )
        passee = self._reservation(
            self.lundi,
            type_id=type_duo.id,
            combination_auto_assign=False,
            combination_id=duo.id,
        )
        self._passer(passee)
        self.env.cr.execute(
            "UPDATE resource_booking b SET start = e.start, stop = e.stop "
            "FROM calendar_event e WHERE e.id = b.meeting_id AND b.id = %s",
            (passee.id,),
        )
        self.env.invalidate_all()
        # Une réservation passée en attribution automatique, sur un type qui
        # offre aussi une autre combinaison.
        passee_auto = self._reservation(
            self.lundi + timedelta(days=1),
            type_id=type_deux.id,
            combination_auto_assign=False,
            combination_id=duo.id,
        )
        self._passer(passee_auto, jours=3)
        self.env.cr.execute(
            "UPDATE resource_booking b SET start = e.start, stop = e.stop, "
            "combination_auto_assign = true "
            "FROM calendar_event e WHERE e.id = b.meeting_id AND b.id = %s",
            (passee_auto.id,),
        )
        self.env.invalidate_all()
        self.ressource_a.action_archive()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._reservation(
                self.lundi,
                type_id=type_duo.id,
                combination_auto_assign=False,
                combination_id=duo.id,
            )
        self.env.invalidate_all()
        partie = self.Booking.new(
            {
                "type_id": type_duo.id,
                "combination_auto_assign": False,
                "combination_id": duo.id,
                "meeting_id": self._evenement(self.lundi).id,
                "start": self.lundi,
                "duration": 1.0,
            }
        )
        with self.assertRaisesRegex(ValidationError, "est archivée"):
            Coeur._check_scheduling(partie)
        # Elle sort de l'offre : aucune heure libre, l'attribution automatique
        # passe à la suivante.
        debut, fin = aware(2030, 1, 7), aware(2030, 1, 8)
        self.assertFalse(duo._get_intervals(debut, fin))
        self.assertFalse(
            self.Booking.new({"type_id": type_duo.id})._get_intervals(debut, fin)
        )
        auto = self._reservation(self.lundi, type_id=type_deux.id)
        self.assertEqual(auto.combination_id, self.combi_u)
        # Archivée elle-même, elle ne redevient pas libre.
        duo.active = False
        self.assertFalse(duo._get_intervals(debut, fin))
        duo.active = True
        # Une copie en saisie (NewId) compte pour l'enregistrement.
        copie = duo.new(origin=duo)
        self.assertEqual(copie._porteuses_d_une_ressource_archivee(), copie)
        # Un module qui réécrit `_get_intervals` de la combinaison (un groupe
        # « K parmi N ») ne la remet pas dans l'offre de la réservation.
        Combinaison = type(duo)
        with patch.object(
            Combinaison,
            "_get_intervals",
            lambda combinaisons, d, f: Intervals([(d, f, combinaisons)]),
        ):
            self.assertFalse(
                self.Booking.new({"type_id": type_duo.id})._get_intervals(debut, fin)
            )
        # La recherche se fait en sudo : la règle des sociétés cache au
        # gestionnaire la ressource archivée d'une autre société, il ne
        # planifie pas pour autant sur sa combinaison.
        autre_societe = self.env["res.company"].create(
            {"name": "Autre société essai ressource archivée"}
        )
        cachee = self.env["resource.resource"].create(
            {
                "name": "Salle cachée essai archivée",
                "resource_type": "material",
                "calendar_id": self.horaire.id,
                "tz": "UTC",
                "company_id": autre_societe.id,
            }
        )
        mixte = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set((self.ressource_b | cachee).ids)]}
        )
        cachee.action_archive()
        type_mixte = self._type("Type mixte essai archivée", self.horaire, [mixte])
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestionnaire-ressource-archivee-cachee",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.env.invalidate_all()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.Booking.with_user(gestionnaire).create(
                {
                    "type_id": type_mixte.id,
                    "partner_ids": [Command.set(self.demandeur.ids)],
                    "combination_auto_assign": False,
                    "combination_id": mixte.id,
                    "start": self.lundi,
                }
            )
        # R12 contrôle déjà en sudo ; l'offre, elle, se lit au nom du
        # gestionnaire, qui ne voit pas la ressource archivée.
        self.env.invalidate_all()
        self.assertEqual(
            mixte.with_user(gestionnaire)._porteuses_d_une_ressource_archivee(),
            mixte,
        )
        self.assertFalse(
            self.Booking.with_user(gestionnaire)
            .new({"type_id": type_mixte.id})
            ._get_intervals(debut, fin)
        )
        self.env.invalidate_all()
        # Le passé n'est pas touché : retouchée, une réservation finie garde
        # sa combinaison et ses participants, attribution automatique comprise.
        passee.name = "Réservation passée retouchée"
        self.env.flush_all()
        self.assertEqual(Coeur._get_best_combination(passee_auto), duo)
        participants = passee_auto.meeting_id.partner_ids
        passee_auto.name = "Réservation passée automatique retouchée"
        self.env.flush_all()
        self.assertEqual(passee_auto.combination_id, duo)
        self.assertEqual(passee_auto.meeting_id.partner_ids, participants)
        # Désarchivée, la ressource rend la combinaison.
        self.ressource_a.action_unarchive()
        self.assertTrue(duo._get_intervals(debut, fin))
        reservee = self._reservation(
            self.lundi + timedelta(hours=2),
            type_id=type_duo.id,
            combination_auto_assign=False,
            combination_id=duo.id,
        )
        self.assertTrue(reservee.meeting_id)
