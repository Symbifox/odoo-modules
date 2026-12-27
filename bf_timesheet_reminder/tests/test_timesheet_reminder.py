# -*- coding: utf-8 -*-
from unittest.mock import patch

import pytz
from datetime import datetime

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestTimesheetReminder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        Project = cls.env["project.project"]
        Stage = cls.env["project.project.stage"]

        cls.client = Partner.create({"name": "Client Test", "is_company": True})
        cls.contact = Partner.create({
            "name": "Prénom Nom",
            "parent_id": cls.client.id,
            "email": "contact@example.invalid",
        })
        cls.outsider = Partner.create({"name": "Ailleurs", "is_company": True})

        cls.stage_active = Stage.create({"name": "En cours", "sequence": 3})
        cls.stage_bank = Stage.create({"name": "Banques d'heures", "sequence": 0})
        cls.stage_cancelled = Stage.create({"name": "Annulé", "sequence": 9})

        cls.p_active = Project.create({
            "name": "Projet actif", "partner_id": cls.client.id,
            "stage_id": cls.stage_active.id,
        })
        cls.p_bank = Project.create({
            "name": "Banque d'heures", "partner_id": cls.client.id,
            "stage_id": cls.stage_bank.id,
        })
        cls.p_cancelled = Project.create({
            "name": "Projet annulé", "partner_id": cls.client.id,
            "stage_id": cls.stage_cancelled.id,
        })
        cls.p_excluded = Project.create({
            "name": "Gabarit", "partner_id": cls.client.id,
            "stage_id": cls.stage_active.id,
        })
        cls.p_archived = Project.create({
            "name": "Projet archivé", "partner_id": cls.client.id,
            "stage_id": cls.stage_active.id, "active": False,
        })
        cls.p_other = Project.create({
            "name": "Autre client", "partner_id": cls.outsider.id,
            "stage_id": cls.stage_active.id,
        })

        cls.reminder = cls.env["bf.timesheet.reminder"].create({
            "name": "Rappel test",
            "partner_ids": [(6, 0, [cls.contact.id])],
            "client_partner_id": cls.client.id,
            "stage_ids": [(6, 0, [cls.stage_active.id, cls.stage_bank.id])],
            "excluded_project_ids": [(6, 0, [cls.p_excluded.id])],
            "send_hour": 17,
            "tz": "America/Montreal",
        })

    # -- écrans ------------------------------------------------------------

    def test_views_load(self):
        """Le formulaire, la liste et la recherche s'ouvrent.

        Odoo appelle une sélection calculée avec le modèle : une fonction sans
        argument passait l'installation et les envois, puis faisait planter
        chaque écran du rappel.
        """
        Reminder = self.env["bf.timesheet.reminder"]
        Reminder.get_views([
            (self.env.ref("bf_timesheet_reminder.view_bf_timesheet_reminder_form").id, "form"),
            (self.env.ref("bf_timesheet_reminder.view_bf_timesheet_reminder_list").id, "list"),
            (False, "search"),
        ])
        selection = Reminder.fields_get(["tz"])["tz"]["selection"]
        self.assertIn(["America/Montreal", "America/Montreal"], [list(s) for s in selection])

    # -- sélection des projets -------------------------------------------

    def test_projects_respect_stage_exclusion_and_archive(self):
        projects = self.reminder._resolve_projects()
        self.assertIn(self.p_active, projects)
        self.assertIn(self.p_bank, projects)
        self.assertNotIn(self.p_cancelled, projects, "étape hors périmètre")
        self.assertNotIn(self.p_excluded, projects, "projet exclu nommément")
        self.assertNotIn(self.p_archived, projects, "projet archivé")
        self.assertNotIn(self.p_other, projects, "autre client")

    def test_projects_sorted_by_stage_sequence(self):
        projects = self.reminder._resolve_projects()
        self.assertEqual(
            projects.mapped("name"), ["Banque d'heures", "Projet actif"],
            "les étapes de plus faible séquence viennent en premier",
        )

    def test_no_client_yields_nothing(self):
        self.reminder.client_partner_id = False
        self.assertFalse(self.reminder._resolve_projects())

    def test_empty_stages_takes_every_stage(self):
        self.reminder.stage_ids = [(5, 0, 0)]
        names = self.reminder._resolve_projects().mapped("name")
        self.assertIn("Projet annulé", names)

    # -- envoi ------------------------------------------------------------

    def _mails_for(self, partner):
        return self.env["mail.mail"].search([("email_to", "=", partner.email)])

    def test_send_creates_one_mail_per_recipient(self):
        before = self._mails_for(self.contact)
        self.reminder._send()
        created = self._mails_for(self.contact) - before
        self.assertEqual(len(created), 1, "un seul message, pas de doublon")
        self.assertFalse(
            created.recipient_ids,
            "email_to ET recipient_ids feraient partir deux livraisons",
        )
        self.assertIn("Projet actif", created.body_html)
        self.assertNotIn("Projet annulé", created.body_html)
        self.assertTrue(self.reminder.last_sent)

    def test_send_without_projects_still_sends(self):
        self.reminder.client_partner_id = False
        before = self._mails_for(self.contact)
        self.reminder._send()
        created = self._mails_for(self.contact) - before
        self.assertEqual(len(created), 1, "le rappel ne s'arrête jamais en silence")
        self.assertIn("Aucun projet", created.body_html)

    def test_recipient_without_email_is_skipped(self):
        mute = self.env["res.partner"].create({"name": "Sans courriel"})
        self.reminder.partner_ids = [(6, 0, [mute.id])]
        before = self.env["mail.mail"].search_count([])
        self.reminder._send()
        self.assertEqual(self.env["mail.mail"].search_count([]), before)

    def test_subject_has_no_line_break(self):
        self.reminder._send()
        mail = self._mails_for(self.contact)[0]
        self.assertNotIn("\n", mail.subject)
        self.assertNotIn("\r", mail.subject)

    # -- ordonnancement ---------------------------------------------------

    def _run_cron_at(self, local_dt):
        """Faire tourner le cron comme si l'heure locale était `local_dt`."""
        tz = pytz.timezone(self.reminder.tz)
        utc = tz.localize(local_dt).astimezone(pytz.UTC).replace(tzinfo=None)
        with patch.object(fields.Datetime, "now", staticmethod(lambda: utc)):
            self.env["bf.timesheet.reminder"]._cron_send_reminders()

    def test_cron_sends_at_the_configured_local_hour(self):
        before = self._mails_for(self.contact)
        self._run_cron_at(datetime(2026, 8, 20, 17, 5))  # jeudi 17 h
        self.assertEqual(len(self._mails_for(self.contact) - before), 1)

    def test_cron_silent_outside_the_hour(self):
        before = self.env["mail.mail"].search_count([])
        self._run_cron_at(datetime(2026, 8, 20, 16, 5))
        self.assertEqual(self.env["mail.mail"].search_count([]), before)

    def test_cron_does_not_send_twice_the_same_day(self):
        before = self._mails_for(self.contact)
        self._run_cron_at(datetime(2026, 8, 20, 17, 5))
        self._run_cron_at(datetime(2026, 8, 20, 17, 55))
        self.assertEqual(len(self._mails_for(self.contact) - before), 1)

    def test_cron_sends_again_the_next_day(self):
        before = self._mails_for(self.contact)
        self._run_cron_at(datetime(2026, 8, 20, 17, 5))
        self._run_cron_at(datetime(2026, 8, 21, 17, 5))
        self.assertEqual(len(self._mails_for(self.contact) - before), 2)

    def test_cron_skips_weekend_when_weekdays_only(self):
        before = self.env["mail.mail"].search_count([])
        self._run_cron_at(datetime(2026, 8, 22, 17, 5))  # samedi
        self.assertEqual(self.env["mail.mail"].search_count([]), before)

    def test_cron_sends_on_weekend_when_allowed(self):
        self.reminder.weekdays_only = False
        before = self._mails_for(self.contact)
        self._run_cron_at(datetime(2026, 8, 22, 17, 5))
        self.assertEqual(len(self._mails_for(self.contact) - before), 1)

    def test_cron_ignores_archived_reminder(self):
        self.reminder.active = False
        before = self.env["mail.mail"].search_count([])
        self._run_cron_at(datetime(2026, 8, 20, 17, 5))
        self.assertEqual(self.env["mail.mail"].search_count([]), before)

    def test_cron_survives_a_failing_reminder(self):
        """Un rappel qui casse ne doit pas empêcher les suivants de partir."""
        broken = self.reminder.copy({"name": "Cassé"})
        before = self._mails_for(self.contact)
        real_send = type(self.reminder)._send

        def _send(self, *args, **kwargs):
            if self.name == "Cassé":
                raise ValueError("boum")
            return real_send(self, *args, **kwargs)

        with patch.object(type(self.reminder), "_send", _send):
            self._run_cron_at(datetime(2026, 8, 20, 17, 5))
        self.assertEqual(len(self._mails_for(self.contact) - before), 1)

    # -- qui peut envoyer, et ce qui s'échappe -------------------------------

    def _employe(self):
        return self.env["res.users"].create({
            "name": "Employé rappel", "login": "employe-rappel",
            "email": "employe-rappel@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })

    def test_un_employe_qui_lit_n_envoie_pas(self):
        """🔴 Tout employé LIT le rappel ; il ne le fait pas partir, ni vers
        les destinataires, ni vers lui-même (la liste est lue en sudo)."""
        from odoo.exceptions import AccessError
        employe = self._employe()
        rappel = self.reminder.with_user(employe)
        self.assertTrue(rappel.has_access("read"))
        avant = self.env["mail.mail"].sudo().search_count([])
        with self.assertRaises(AccessError):
            rappel.action_send_now()
        with self.assertRaises(AccessError):
            rappel.action_send_test()
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), avant)
        self.assertFalse(self.reminder.last_sent)

    def test_le_gestionnaire_envoie(self):
        self.reminder.action_send_now()
        self.assertTrue(self.reminder.last_sent)

    def test_les_noms_s_echappent_dans_le_courriel(self):
        self.p_active.name = 'Projet <a href="https://piege.example.test">piège</a>'
        self.contact.name = "<b>Prénom</b> Nom"
        before = self._mails_for(self.contact)
        self.reminder._send()
        corps = (self._mails_for(self.contact) - before).body_html
        self.assertNotIn('<a href="https://piege.example.test">', corps)
        self.assertIn("&lt;a href=", corps)
        self.assertNotIn("<b>Prénom</b>", corps)

    def test_la_societe_n_est_pas_ecrite_en_dur(self):
        self.env.company.name = "Société essai rappel"
        before = self._mails_for(self.contact)
        self.reminder._send()
        corps = (self._mails_for(self.contact) - before).body_html
        self.assertIn("chez Société essai rappel", corps)
        self.assertNotIn("chez Blue Fox", corps)
