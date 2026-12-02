# -*- coding: utf-8 -*-
"""Une source peut lire un agenda Odoo (bf_dav_server), pas seulement Nextcloud."""
from datetime import date, datetime, timedelta
from unittest import SkipTest

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "bf_absence")
class TestOdooCalendar(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "bf.dav.calendar" not in cls.env:
            raise SkipTest("bf_dav_server absent")
        cls.Source = cls.env["bf.absence.calendar.source"]
        cls.Agenda = cls.env["bf.dav.calendar"]
        cls.agenda = cls.Agenda.create({
            "name": "Vacances essai", "owner_id": cls.env.user.id,
            "slug": "vacances-essai"})
        cls.autre = cls.Agenda.create({
            "name": "Autre essai", "owner_id": cls.env.user.id,
            "slug": "autre-essai"})
        cls.personne = cls.env["res.partner"].create({"name": "Camille Exemple"})

    def _evenement(self, agenda, titre, jour, uid_ics):
        return self.env["calendar.event"].create({
            "name": titre, "allday": True, "start_date": jour, "stop_date": jour,
            "bf_dav_calendar_id": agenda.id, "bf_dav_uid": uid_ics,
            "partner_ids": [(6, 0, [])],
        })

    def _source(self, **valeurs):
        base = {"name": "Essai agenda Odoo", "source_kind": "odoo",
                "odoo_calendar_key": str(self.agenda.id),
                "days_back": 30, "days_ahead": 400}
        base.update(valeurs)
        return self.Source.create(base)

    def test_l_agenda_est_propose(self):
        cles = [k for k, _l in self.Source._selection_odoo_calendars()]
        self.assertIn(str(self.agenda.id), cles)

    def test_les_entrees_gardent_l_uid_icalendar(self):
        jour = date.today() + timedelta(days=20)
        self._evenement(self.agenda, "Vacances - Camille Exemple", jour, "uid-essai-a")
        self._evenement(self.autre, "Vacances - Camille Exemple", jour, "uid-essai-autre")
        self._evenement(self.agenda, "Vacances - Camille Exemple",
                        date.today() - timedelta(days=200), "uid-essai-vieux")
        entrees = self._source()._entries()
        self.assertEqual(entrees, [("uid-essai-a", jour, "Vacances - Camille Exemple")])

    def test_la_passe_entiere_propose_l_absence(self):
        jour = date.today() + timedelta(days=20)
        self._evenement(self.agenda, "Vacances - Camille Exemple", jour, "uid-essai-b")
        src = self._source()
        src.action_read()
        src.action_read()
        suggestion = self.env["bf.partner.absence.suggestion"].search(
            [("calendar_uid", "=", "uid-essai-b")])
        self.assertEqual(len(suggestion), 1, "une seconde passe ne double pas")
        self.assertEqual(suggestion.partner_id, self.personne)
        self.assertEqual(suggestion.date_from, jour)

    def test_le_travail_planifie_lit_l_agenda_odoo(self):
        self.Source.search([]).write({"active": False})
        jour = date.today() + timedelta(days=21)
        self._evenement(self.agenda, "Vacances - Camille Exemple", jour, "uid-essai-c")
        self._source()
        self.Source._cron_read_all()
        self.assertEqual(self.env["bf.partner.absence.suggestion"].search_count(
            [("calendar_uid", "=", "uid-essai-c")]), 1)

    def test_sans_agenda_choisi_le_dit(self):
        with self.assertRaises(UserError):
            self._source(odoo_calendar_key=False)._entries()

    # --- Qui peut lire quel agenda -------------------------------------

    def _usager(self):
        usager = new_test_user(self.env, login="absence.agenda@example.com",
                               groups="base.group_user,base.group_partner_manager")
        sien = self.Agenda.create({"name": "Agenda de l'usager", "owner_id": usager.id,
                                   "slug": "agenda-usager-essai"})
        return usager, sien

    def test_l_usager_ne_voit_que_ses_agendas(self):
        usager, sien = self._usager()
        cles = [k for k, _l in self.Source.with_user(usager)._selection_odoo_calendars()]
        self.assertIn(str(sien.id), cles)
        self.assertNotIn(str(self.agenda.id), cles, "l'agenda d'un autre ne se liste pas")

    def test_l_usager_ne_branche_pas_l_agenda_d_un_autre(self):
        usager, _sien = self._usager()
        with self.assertRaises(ValidationError):
            self.Source.with_user(usager).create({
                "name": "Agenda d'un autre", "source_kind": "odoo",
                "odoo_calendar_key": str(self.agenda.id)})

    def test_l_usager_branche_son_propre_agenda(self):
        usager, sien = self._usager()
        src = self.Source.with_user(usager).create({
            "name": "Mon agenda", "source_kind": "odoo", "odoo_calendar_key": str(sien.id)})
        self.assertEqual(src.odoo_calendar_key, str(sien.id))

    def test_un_agenda_reattribue_est_refuse_a_la_lecture(self):
        usager, sien = self._usager()
        src = self.Source.with_user(usager).create({
            "name": "Mon agenda", "source_kind": "odoo", "odoo_calendar_key": str(sien.id)})
        self.assertEqual(src.odoo_calendar_user_id, usager)
        # L'agenda passe à quelqu'un d'autre APRÈS avoir été choisi.
        sien.sudo().owner_id = self.env.ref("base.user_admin")
        with self.assertRaises(UserError) as refus:
            src.sudo()._entries()
        # Le travail planifié, lui, ne tombe pas : l'erreur va au résultat.
        self.Source.search([("id", "!=", src.id)]).write({"active": False})
        self.Source._cron_read_all()
        self.assertEqual(src.last_message, str(refus.exception)[:250])

    def test_qui_a_choisi_ne_s_ecrit_pas_a_la_main(self):
        usager, sien = self._usager()
        src = self.Source.with_user(usager).create({
            "name": "Mon agenda", "source_kind": "odoo", "odoo_calendar_key": str(sien.id),
            "odoo_calendar_user_id": self.env.ref("base.user_root").id})
        self.assertEqual(src.odoo_calendar_user_id, usager)
        src.with_user(usager).write({"odoo_calendar_user_id": self.env.ref("base.user_root").id})
        self.assertEqual(src.odoo_calendar_user_id, usager)

    def test_une_cle_rangee_sous_nextcloud_est_gardee(self):
        usager, _sien = self._usager()
        with self.assertRaises(ValidationError):
            self.Source.with_user(usager).create({
                "name": "Clé planquée", "source_kind": "nextcloud",
                "calendar_slug": "x", "odoo_calendar_key": str(self.agenda.id)})

    def test_le_prive_reste_prive(self):
        jour = date.today() + timedelta(days=12)
        ev = self._evenement(self.agenda, "Vacances - Camille Exemple", jour, "uid-essai-prive")
        ev.privacy = "private"
        self.assertFalse([e for e in self._source()._entries() if e[0] == "uid-essai-prive"])

    # --- Séries et fuseaux -------------------------------------------

    def test_une_serie_garde_l_uid_de_la_serie(self):
        jour = date.today() + timedelta(days=10)
        self.env["calendar.event"].create({
            "name": "Fermeture - Camille Exemple", "allday": True,
            "start_date": jour, "stop_date": jour, "partner_ids": [(6, 0, [])],
            "bf_dav_calendar_id": self.agenda.id,
            "recurrency": True, "rrule_type": "daily", "interval": 7,
            "end_type": "count", "count": 3,
        })
        entrees = self._source()._entries()
        self.assertEqual(len(entrees), 3)
        serie = self.env["calendar.event"].search(
            [("bf_dav_calendar_id", "=", self.agenda.id),
             ("recurrence_id", "!=", False)], limit=1).recurrence_id
        self.assertTrue(serie.bf_dav_uid)
        for uid_ics, _jour, _titre in entrees:
            self.assertTrue(uid_ics.startswith(serie.bf_dav_uid + "/"), uid_ics)
        self.assertEqual(len({e[0] for e in entrees}), 3, "une clé par occurrence")

    def test_le_jour_se_lit_dans_le_fuseau_du_proprietaire(self):
        self.agenda.owner_id.tz = "America/Montreal"
        jour = date.today() + timedelta(days=15)
        # 20 h à Montréal = 1 h UTC le lendemain.
        debut = datetime.combine(jour, datetime.min.time()) + timedelta(hours=25)
        self.env["calendar.event"].create({
            "name": "Vacances - Camille Exemple", "allday": False,
            "start": debut, "stop": debut + timedelta(hours=1),
            "partner_ids": [(6, 0, [])],
            "bf_dav_calendar_id": self.agenda.id, "bf_dav_uid": "uid-essai-fuseau",
        })
        for fuseau in ("UTC", "Pacific/Auckland"):
            entrees = self._source().with_context(tz=fuseau)._entries()
            self.assertEqual([e[1] for e in entrees if e[0] == "uid-essai-fuseau"], [jour], fuseau)


@tagged("post_install", "-at_install", "bf_absence")
class TestNextcloudSource(TransactionCase):

    def test_nextcloud_sans_identifiant_le_dit(self):
        src = self.env["bf.absence.calendar.source"].create(
            {"name": "Sans identifiant", "source_kind": "nextcloud"})
        with self.assertRaises(UserError):
            src._url()
