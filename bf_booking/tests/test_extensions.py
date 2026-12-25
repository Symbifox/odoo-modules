# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Extensions d'autres modèles, sécurité, données et vues : sections 7 et 9."""

from datetime import timedelta
from unittest.mock import patch

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import CoeurCase


@tagged("post_install", "-at_install", "bf_booking")
class TestEvenement(CoeurCase):
    """7.1 — ``calendar.event``."""

    def _participant(self, booking, partenaire):
        return booking.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == partenaire
        )

    def test_7_1_controle_en_sudo_pour_un_usager(self):
        booking = self._reservation(self.lundi)
        type_bureau = self._type("Type bureau 7.1", self.horaire_bureau, [self.combi_b])
        bureau = self._reservation(self.lundi, type_id=type_bureau.id)
        self.assertTrue(bureau.meeting_id)
        evenement = bureau.meeting_id.with_user(self.usager)
        self.assertTrue(booking.exists())
        with self.assertRaises(ValidationError):
            evenement.sudo(False).write(
                {
                    "start": self.lundi.replace(hour=20),
                    "stop": self.lundi.replace(hour=21),
                }
            )

    def test_7_1_garde_de_modification(self):
        # Déjà commencée : en retard quel que soit le délai (cœur ou famille).
        demain = self.maintenant().replace(minute=0, second=0) - timedelta(hours=1)
        booking = self._reservation(demain, duration=3.0)
        self.assertTrue(booking.is_overdue)
        self.env["ir.rule"].flush_model()
        evenement = booking.meeting_id
        # Un usager peut lire la réservation : elle tient sa ressource.
        self.ressource_a.user_id = self.usager
        evenement_usager = evenement.with_user(self.usager)
        evenement_usager.write({"name": "Titre seulement"})
        with self.assertRaisesRegex(ValidationError, "délai de modification"):
            evenement_usager.write(
                {
                    "start": demain + timedelta(hours=1),
                    "stop": demain + timedelta(hours=2),
                }
            )
        with self.assertRaisesRegex(ValidationError, "délai de modification"):
            evenement_usager.unlink()
        evenement.write(
            {"start": demain + timedelta(hours=1), "stop": demain + timedelta(hours=2)}
        )

    def test_7_1_creation_seule_avec_son_contexte_et_l_ordre_garde(self):
        vus = []
        modele = type(self.env["calendar.event"])
        original = modele._attendees_values

        def espion(records, commandes):
            vus.append(dict(records.env.context))
            return original(records, commandes)

        booking = self._reservation()
        with patch.object(modele, "_attendees_values", espion):
            evenements = self.env["calendar.event"].create(
                [
                    {
                        "name": "Lot 1",
                        "start": self.lundi,
                        "stop": self.lundi + timedelta(hours=1),
                    },
                    {
                        "name": "Seul",
                        "start": self.lundi,
                        "stop": self.lundi + timedelta(hours=1),
                        "resource_booking_ids": [Command.set(booking.ids)],
                    },
                    {
                        "name": "Lot 2",
                        "start": self.lundi,
                        "stop": self.lundi + timedelta(hours=1),
                    },
                ]
            )
        self.assertEqual(
            (evenements[0].name, evenements[2].name, len(evenements)),
            ("Lot 1", "Lot 2", 3),
        )
        seuls = [c for c in vus if "resource_booking_ids" in c]
        # Le premier appel est la création ; la synchronisation qui suit en fait
        # d'autres, avec le contexte que les couches au-dessus y posent.
        self.assertTrue(seuls)
        self.assertEqual(seuls[0]["resource_booking_ids"], [Command.set(booking.ids)])
        self.assertTrue(seuls[0]["mail_notify_author"])
        self.assertEqual(booking.meeting_id, evenements[1])

    def test_7_1_fuseau_des_avis(self):
        self.horaire.tz = "America/Montreal"
        booking = self._reservation(self.lundi)
        evenement = booking.meeting_id
        self.assertEqual(evenement.get_interval("time", tz="UTC"), "05:00")
        libre = self._evenement(self.lundi)
        self.assertEqual(libre.get_interval("time", tz="UTC"), "10:00")
        self.assertEqual(libre.get_interval("time", tz="Europe/Paris"), "11:00")

    def test_7_1_piege_acceptation_d_une_combinaison_choisie_a_la_main(self):
        type_u = self._type("Type usager 7.1", self.horaire, [self.combi_u])
        manuelle = self._reservation(
            self.lundi,
            type_id=type_u.id,
            combination_auto_assign=False,
            combination_id=self.combi_u.id,
        )
        self.assertEqual(
            self._participant(manuelle, self.usager.partner_id).state, "accepted"
        )
        self.assertNotEqual(
            self._participant(manuelle, self.demandeur).state, "accepted"
        )
        automatique = self._reservation(
            self.lundi + timedelta(hours=2), type_id=type_u.id
        )
        self.assertEqual(automatique.combination_id, self.combi_u)
        self.assertNotEqual(
            self._participant(automatique, self.usager.partner_id).state, "accepted"
        )

    def test_7_1_commande_de_creation_dans_le_contexte(self):
        Evenement = self.env["calendar.event"]
        # 18.0.2.2.9 : une création désigne les usagers de sa
        # combinaison, pas son demandeur.
        designes = Evenement.with_context(
            resource_booking_ids=[
                Command.create(
                    {
                        "combination_auto_assign": False,
                        "combination_id": self.combi_u.id,
                        "partner_id": self.demandeur.id,
                    }
                ),
                Command.create(
                    {
                        "combination_auto_assign": True,
                        "combination_id": self.combi_a.id,
                        "partner_id": 999999,
                    }
                ),
            ]
        )._participants_acceptes_d_office()
        self.assertEqual(designes, self.usager.partner_id)

    def test_7_1_repli_sur_l_evenement_existant(self):
        # 18.0.2.2.7 : le repli suit la règle du contexte. En
        # attribution automatique, la personne rajoutée n'est pas acceptée
        # d'office ; choisie à la main, elle l'est.
        type_u = self._type("Type usager repli", self.horaire, [self.combi_u])
        booking = self._reservation(self.lundi, type_id=type_u.id)
        self.assertTrue(booking.combination_auto_assign)
        evenement = booking.meeting_id
        evenement.partner_ids = [Command.unlink(self.usager.partner_id.id)]
        self.assertFalse(self._participant(booking, self.usager.partner_id))
        evenement.partner_ids = [Command.link(self.usager.partner_id.id)]
        self.assertEqual(
            self._participant(booking, self.usager.partner_id).state, "needsAction"
        )
        manuelle = self._reservation(
            self.lundi + timedelta(hours=3),
            type_id=type_u.id,
            combination_auto_assign=False,
            combination_id=self.combi_u.id,
        )
        evenement_manuel = manuelle.meeting_id
        evenement_manuel.partner_ids = [Command.unlink(self.usager.partner_id.id)]
        evenement_manuel.partner_ids = [Command.link(self.usager.partner_id.id)]
        self.assertEqual(
            self._participant(manuelle, self.usager.partner_id).state, "accepted"
        )
        autre = self.env["res.partner"].create({"name": "Invité repli"})
        evenement.partner_ids = [Command.link(autre.id)]
        self.assertEqual(self._participant(booking, autre).state, "needsAction")


@tagged("post_install", "-at_install", "bf_booking")
class TestActivitesEtPartenaires(CoeurCase):
    """7.3 — activités et partenaires."""

    def _activite(self, booking=None, **valeurs):
        vals = {
            "res_model_id": self.env["ir.model"]._get_id("res.partner"),
            "res_id": self.demandeur.id,
            "activity_type_id": self.env.ref(
                "bf_booking.mail_activity_data_resource_booking"
            ).id,
            "user_id": self.env.user.id,
            "summary": "Résumé essai",
            "note": "<p>Note essai</p>",
        }
        if booking:
            vals["booking_id"] = booking.id
        vals.update(valeurs)
        return self.env["mail.activity"].create(vals)

    def test_7_3_categorie_et_cascade(self):
        categories = dict(
            self.env["mail.activity.type"]
            ._fields["category"]
            ._description_selection(self.env)
        )
        self.assertEqual(categories.get("resource_booking"), "Réservation")
        self.assertEqual(
            self.env["mail.activity"]._fields["booking_id"].ondelete, "cascade"
        )
        booking = self._reservation()
        activite = self._activite(booking)
        booking.unlink()
        self.assertFalse(activite.exists())

    def test_7_3_ouvrir_la_reservation(self):
        booking = self._reservation()
        activite = self._activite(booking)
        action = activite.action_open_resource_booking()
        self.assertEqual(action["res_id"], booking.id)
        self.assertEqual(action["views"], [(False, "form")])
        contexte = action["context"]
        self.assertEqual(contexte["default_name"], "Résumé essai")
        self.assertIn("Note essai", contexte["default_description"])
        self.assertEqual(
            contexte["default_booking_activity_ids"], [Command.set(activite.ids)]
        )
        self.assertEqual(
            contexte["default_activity_type_id"], activite.activity_type_id.id
        )
        neuve = self._activite(summary=False, note=False).action_open_resource_booking()
        self.assertNotIn("res_id", neuve)
        self.assertEqual(neuve["context"]["default_name"], self.demandeur.display_name)
        self.assertFalse(neuve["context"]["default_description"])

    def test_7_3_le_commentaire_rejoint_la_description(self):
        booking = self._reservation(description="<p>Avant</p>")
        activite = self._activite(booking)
        activite.action_feedback(feedback="Tout est prêt")
        self.assertIn("Avant", booking.description)
        self.assertIn("Commentaire : Tout est prêt", booking.description)
        sans = self._reservation(description="<p>Intacte</p>")
        self._activite(sans).action_feedback()
        self.assertNotIn("Commentaire", sans.description)

    def test_7_3_assistant_refuse_le_lot_et_ouvre_sinon(self):
        type_activite = self.env.ref("bf_booking.mail_activity_data_resource_booking")
        autre = self.env["res.partner"].create({"name": "Second essai lot"})
        Assistant = self.env["mail.activity.schedule"].with_context(
            active_model="res.partner"
        )
        lot = Assistant.with_context(active_ids=(self.demandeur | autre).ids).create(
            {"activity_type_id": type_activite.id}
        )
        self.assertTrue(lot.is_batch_mode)
        with self.assertRaises(UserError):
            lot.action_open_resource_booking()
        seul = Assistant.with_context(active_ids=self.demandeur.ids).create(
            {
                "activity_type_id": type_activite.id,
                "summary": "Assistant essai",
            }
        )
        action = seul.action_open_resource_booking()
        self.assertEqual(action["res_model"], "resource.booking")
        self.assertEqual(action["context"]["default_name"], "Assistant essai")
        self.assertTrue(
            self.demandeur.activity_ids.filtered(
                lambda a: a.summary == "Assistant essai"
            )
        )

    def test_7_3_partenaire(self):
        self.assertFalse(self.env["res.partner"]._fields["resource_booking_ids"].copy)
        self.assertEqual(
            self.env["res.partner"]._fields["resource_booking_ids"].relation,
            "res_partner_resource_booking_rel",
        )
        self._reservation()
        self._reservation()
        self.assertEqual(self.demandeur.resource_booking_count, 2)
        action = self.demandeur.action_view_resource_booking()
        self.assertEqual(
            action["context"]["default_partner_ids"], [Command.set(self.demandeur.ids)]
        )
        self.assertEqual(
            action["context"]["search_default_partner_ids"], self.demandeur.id
        )
        vue = self.env.ref("bf_booking.view_partner_form")
        bouton = etree.fromstring(vue.arch).xpath(
            "//button[@name='action_view_resource_booking']"
        )
        self.assertTrue(bouton)
        self.assertEqual(bouton[0].get("groups"), "bf_booking.group_user")


@tagged("post_install", "-at_install", "bf_booking")
class TestSecurite(CoeurCase):
    """7.4 — groupes, accès et règles."""

    def test_7_4_groupes(self):
        usager = self.env.ref("bf_booking.group_user")
        gestion = self.env.ref("bf_booking.group_manager")
        categorie = self.env.ref("bf_booking.category_resource_booking")
        self.assertEqual(categorie.name, "Réservations")
        self.assertEqual(
            (usager.category_id, gestion.category_id), (categorie, categorie)
        )
        self.assertIn(usager, gestion.implied_ids)
        membres = gestion.with_context(active_test=False).users
        self.assertIn(self.env.ref("base.user_root"), membres, "OdooBot, archivé")
        self.assertIn(self.env.ref("base.user_admin"), membres)

    def test_7_4_acces(self):
        portail = new_test_user(
            self.env, login="coeur-portail-essai", groups="base.group_portal"
        )
        interne = new_test_user(
            self.env, login="coeur-interne-essai", groups="base.group_user"
        )
        attendus = {
            "resource.booking": {
                portail: {"read"},
                self.usager: {"read", "write", "create"},
            },
            "resource.booking.type": {self.usager: {"read"}},
            "resource.booking.combination": {self.usager: {"read"}},
            "resource.booking.type.combination.rel": {self.usager: {"read"}},
        }
        for modele, par_usager in attendus.items():
            for usager, permis in par_usager.items():
                for operation in ("read", "write", "create", "unlink"):
                    self.assertEqual(
                        self.env[modele].with_user(usager).has_access(operation),
                        operation in permis,
                        f"{modele} {operation} {usager.login}",
                    )
            self.assertFalse(self.env[modele].with_user(interne).has_access("read"))
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestion-essai",
            groups="base.group_user,bf_booking.group_manager",
        )
        for modele in [*attendus, "resource.resource"]:
            for operation in ("read", "write", "create", "unlink"):
                self.assertTrue(
                    self.env[modele].with_user(gestionnaire).has_access(operation)
                )
        self.assertFalse(
            self.env["resource.resource"].with_user(self.usager).has_access("write")
        )

    def test_7_4_regles(self):
        portail = new_test_user(
            self.env, login="coeur-portail-regles", groups="base.group_portal"
        )
        enfant = self.env["res.partner"].create(
            {"name": "Contact enfant", "parent_id": portail.partner_id.id}
        )
        participant = self._reservation(partner_ids=[Command.set(enfant.ids)])
        abonne = self._reservation()
        abonne.message_subscribe(partner_ids=portail.partner_id.ids)
        etrangere = self._reservation()
        lisibles = self.Booking.with_user(portail).search([])
        self.assertIn(participant, lisibles)
        self.assertIn(abonne, lisibles)
        self.assertNotIn(etrangere, lisibles)
        # Usager : en plus, les réservations dont il est une ressource.
        type_u = self._type("Type usager règles", self.horaire, [self.combi_u])
        sienne = self._reservation(self.lundi, type_id=type_u.id)
        lues = self.Booking.with_user(self.usager).search([])
        self.assertIn(sienne, lues)
        self.assertNotIn(etrangere, lues)
        # Société : un type d'une autre société cache ses réservations.
        autre_societe = self.env["res.company"].create({"name": "Société essai cœur"})
        self.type.company_id = autre_societe
        gestionnaire = new_test_user(
            self.env,
            login="coeur-gestion-regles",
            groups="base.group_user,bf_booking.group_manager",
        )
        self.assertNotIn(etrangere, self.Booking.with_user(gestionnaire).search([]))
        self.assertNotIn(
            self.type,
            self.env["resource.booking.type"].with_user(gestionnaire).search([]),
        )
        self.type.company_id = False
        self.assertIn(etrangere, self.Booking.with_user(gestionnaire).search([]))
        with self.assertRaises(AccessError):
            etrangere.with_user(portail).read(["name"])

    def test_7_4_regles_et_type_d_activite_noupdate(self):
        donnees = self.env["ir.model.data"].search(
            [
                ("module", "=", "bf_booking"),
                "|",
                ("model", "=", "ir.rule"),
                ("name", "=", "mail_activity_data_resource_booking"),
            ]
        )
        self.assertEqual(len(donnees), 6)
        self.assertTrue(all(donnees.mapped("noupdate")))


@tagged("post_install", "-at_install", "bf_booking")
class TestDonneesEtVues(CoeurCase):
    """7.5 et section 9."""

    def test_7_5_type_d_activite(self):
        type_activite = self.env.ref("bf_booking.mail_activity_data_resource_booking")
        self.assertEqual(type_activite.category, "resource_booking")
        self.assertEqual(type_activite.icon, "fa-users")
        self.assertEqual(type_activite.sequence, 11)
        francaises = self.env["res.lang"].search([("code", "=like", "fr%")])
        for langue in francaises:
            self.assertEqual(
                type_activite.with_context(lang=langue.code).name, "Réservation"
            )

    def test_7_5_gabarit_de_combinaison_attribuee(self):
        booking = self._reservation()
        rendu = self.env["ir.qweb"]._render(
            "bf_booking.message_combination_assigned",
            {
                "object": booking,
                "model_description": "Réservation",
                "access_link": "/lien-essai",
            },
        )
        self.assertIn(booking.display_name, rendu)
        self.assertIn("/lien-essai", rendu)
        self.assertEqual(
            self.env.ref("bf_booking.message_combination_assigned")._name, "ir.ui.view"
        )

    def test_7_5_vues_d_activite(self):
        popup = self.env.ref("bf_booking.mail_activity_view_form_popup")
        assistant = self.env.ref("bf_booking.mail_activity_schedule_view_form")
        self.assertEqual(assistant.priority, 999)
        arch = etree.fromstring(
            self.env["mail.activity"].get_view(popup.inherit_id.id, "form")["arch"]
        )
        bouton = arch.xpath("//button[@name='action_open_resource_booking']")
        self.assertTrue(bouton)
        self.assertTrue(arch.xpath("//field[@name='booking_id'][@invisible='1']"))
        for chemin in (
            "//field[@name='date_deadline']",
            "//field[@name='user_id']",
            "//field[@name='note']",
            "//button[@name='action_done']",
        ):
            self.assertIn(
                "resource_booking", arch.xpath(chemin)[0].get("invisible", ""), chemin
            )
        arch = etree.fromstring(
            self.env["mail.activity.schedule"].get_view(
                assistant.inherit_id.id, "form"
            )["arch"]
        )
        self.assertTrue(arch.xpath("//button[@name='action_open_resource_booking']"))
        for chemin in (
            "//field[@name='date_deadline']",
            "//field[@name='activity_user_id']",
            "//field[@name='note']",
            "//button[@name='action_schedule_activities']",
        ):
            self.assertIn(
                "resource_booking", arch.xpath(chemin)[0].get("invisible", ""), chemin
            )

    def _arch(self, xmlid):
        return etree.fromstring(self.env.ref(xmlid).arch)

    def test_9_formulaire_de_reservation(self):
        arch = self._arch("bf_booking.resource_booking_view_form")
        boutons = arch.xpath("//header/button")
        partage = self.env.ref("portal.portal_share_action").id
        noms = [b.get("name") for b in boutons]
        self.assertEqual(
            noms,
            [
                str(partage),
                str(partage),
                "action_schedule",
                "action_confirm",
                "action_unschedule",
                "action_cancel",
                "action_cancel",
                "toggle_active",
            ],
        )
        self.assertIn("confirm_own_attendance", boutons[3].get("context"))
        self.assertTrue(
            arch.xpath("//header/field[@name='state'][@widget='statusbar']")
        )
        self.assertTrue(arch.xpath("//sheet/div[@name='button_box']"))
        self.assertTrue(arch.xpath("//sheet//field[@name='videocall_location']"))
        self.assertTrue(arch.xpath("//sheet/widget[@name='web_ribbon']"))

    def test_9_autres_ancres(self):
        self.assertTrue(
            self._arch("bf_booking.resource_booking_view_tree").xpath(
                "//field[@name='state']"
            )
        )
        recherche = self._arch("bf_booking.resource_booking_view_search")
        for nom in ("is_mine", "is_pending", "is_scheduled", "filter_date"):
            self.assertTrue(recherche.xpath(f"//filter[@name='{nom}']"), nom)
        for nom in ("name", "partner_ids", "type_id", "combination_id"):
            self.assertTrue(recherche.xpath(f"//field[@name='{nom}']"), nom)
        mine = recherche.xpath("//filter[@name='is_mine']")[0]
        self.assertEqual(mine.getnext().get("name"), "is_pending")
        self.assertEqual(mine.getnext().getnext().get("name"), "is_scheduled")
        type_form = self._arch("bf_booking.resource_booking_type_view_form")
        self.assertTrue(type_form.xpath("//div[@name='button_box']"))
        for nom in ("duration", "modifications_deadline", "videocall_location"):
            self.assertTrue(
                type_form.xpath(f"//group[@name='main']//field[@name='{nom}']"), nom
            )
        self.assertTrue(
            self._arch("bf_booking.resource_booking_type_view_tree").xpath(
                "//field[@name='duration']"
            )
        )
        self.assertTrue(
            self._arch("bf_booking.resource_booking_type_view_search").xpath(
                "//field[@name='name']"
            )
        )
        evenement = self._arch("bf_booking.view_calendar_event_form")
        self.assertTrue(
            evenement.xpath("//field[@name='resource_booking_ids'][@invisible='1']")
        )
        calendrier = self._arch("bf_booking.resource_booking_view_calendar")
        self.assertEqual(calendrier.get("quick_create"), "0")
        self.assertEqual(calendrier.get("color"), "combination_id")

    def test_9_filtres_en_ou(self):
        mien = self._reservation()
        type_u = self._type("Type usager filtre", self.horaire, [self.combi_u])
        ressource = self._reservation(self.lundi, type_id=type_u.id)
        filtre = (
            self._arch("bf_booking.resource_booking_view_search")
            .xpath("//filter[@name='is_mine']")[0]
            .get("domain")
        )
        self.assertTrue(filtre)
        trouves = self.Booking.with_user(self.usager).search(
            eval(filtre, {"uid": self.usager.id})
        )
        self.assertIn(ressource, trouves)
        self.assertNotIn(mien, trouves)

    def test_9_priorite_des_vues_primaires(self):
        vues = self.env["ir.ui.view"].search(
            [
                ("model", "like", "resource.booking"),
                ("mode", "=", "primary"),
                ("type", "!=", "qweb"),
            ]
        )
        noyau = vues.filtered(lambda v: v.xml_id.startswith("bf_booking."))
        self.assertTrue(noyau)
        self.assertEqual(set(noyau.mapped("priority")), {16})

    def test_9_action_et_menus(self):
        action = self.env.ref("bf_booking.resource_booking_action")
        self.assertEqual(action.view_mode.split(","), ["calendar", "list", "form"])
        self.assertIn("search_default_is_mine", action.context)
        racine = self.env.ref("bf_booking.resource_booking_main_menu")
        self.assertIn(self.env.ref("bf_booking.group_user"), racine.groups_id)
        sequences = {
            m.sequence
            for m in self.env["ir.ui.menu"].search([("parent_id", "=", racine.id)])
        }
        self.assertTrue({10, 20, 30, 100} <= sequences)
