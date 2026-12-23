# -*- coding: utf-8 -*-
"""The home screen speaks its reader's language.

The source is English since 18.0.2.1.0 and the French lives in fr_CA.po. Four
things did not follow the reader's language even then: the dashboard actions
named in a plain dict, the waiting tasks' state labels read from the raw
selection, the backup state label read the same way, and the meeting time
written in the French form ("9 h 05") for everyone.
"""

from datetime import datetime, time, timedelta

import pytz

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHomeLanguage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_home"], ["fr_CA"], overwrite=True)
        groupes = cls.env.ref("base.group_user")
        # With bf_meeting in the same base, the meetings band also reads each
        # event's agendas (meeting_agenda_ids), which only the Meetings group
        # may read. A tenant's readers have it; without it the band is silent
        # (the collector catches the AccessError), and _c_meetings called
        # directly raises it. The test measures the clock, so the reader gets
        # the group the band needs.
        groupes |= cls.env.ref("bf_meeting.group_meeting_user", raise_if_not_found=False) \
            or cls.env["res.groups"]
        cls.lectrice = cls.env["res.users"].create({
            "name": "Lectrice Accueil", "login": "lectrice.accueil@example.test",
            "email": "lectrice.accueil@example.test", "lang": "fr_CA", "tz": "America/Toronto",
            "groups_id": [(6, 0, groupes.ids)],
        })

    def _home(self, lang):
        # Always an explicit language: without one, _() guesses the user's (fr_CA here).
        return self.env["bf.home"].with_user(self.lectrice).with_context(
            lang=lang, tz="America/Toronto")

    def test_headline_follows_the_reader(self):
        self.assertEqual(self._home("fr_CA")._headline([]),
                         "Rien ne réclame votre attention ce matin.")
        self.assertEqual(self._home("en_US")._headline([]),
                         "Nothing needs your attention this morning.")

    def test_meeting_time_reads_in_each_language(self):
        if not self.env["bf.home"]._has("calendar.event", "start", "partner_ids"):
            self.skipTest("calendar absent")
        tz = pytz.timezone("America/Toronto")
        jour = fields.Date.context_today(self._home("fr_CA"))
        debut = tz.localize(datetime.combine(jour, time(13, 5))).astimezone(pytz.utc)
        self.env["calendar.event"].create({
            "name": "Language meeting", "start": debut.replace(tzinfo=None),
            "stop": (debut + timedelta(hours=1)).replace(tzinfo=None),
            # Somebody else attends: alone, it is not a meeting.
            "partner_ids": [(6, 0, (self.lectrice.partner_id | self.env["res.partner"].create(
                {"name": "Language guest"})).ids)],
        })
        fr = self._home("fr_CA")._c_meetings()
        en = self._home("en_US")._c_meetings()
        self.assertTrue(fr and en, "the meeting must show up in both languages")
        self.assertIn("Aujourd'hui à 13 h 05", fr[0]["sub"])
        self.assertIn("Today at 13:05", en[0]["sub"])

    def test_waiting_state_label_is_translated(self):
        if self.env.get("project.task") is None:
            self.skipTest("project absent")
        Task = self.env["project.task"]
        etats = dict(Task._fields["state"].selection or [])
        if "05_waiting_client" not in etats:
            self.skipTest("no waiting states on this database")
        fr_libelles = dict(Task.with_context(lang="fr_CA")._fields["state"]
                           ._description_selection(Task.with_context(lang="fr_CA").env))
        if fr_libelles["05_waiting_client"] == etats["05_waiting_client"]:
            self.skipTest("the waiting label reads the same in both languages here")
        projet = self.env["project.project"].create({"name": "Waiting language project"})
        Task.create({"name": "Waiting on the client", "project_id": projet.id,
                     "state": "05_waiting_client",
                     "user_ids": [(6, 0, self.lectrice.ids)]})   # the reader's own
        # Detail rows end with the state label; the overflow row has no res_id.
        details = [l for l in self._home("fr_CA").sudo()._c_waiting() if l["res_id"]]
        self.assertTrue(details)
        attente = ("05_waiting_client", "06_waiting_external")
        for ligne in details:
            libelle = ligne["sub"].split(" · ")[-1]
            self.assertIn(libelle, [fr_libelles[e] for e in attente if e in fr_libelles])
            self.assertNotEqual(libelle, etats["05_waiting_client"])

    def test_dashboard_actions_are_named_in_the_reader_language(self):
        if self.env.get("account.move") is None:
            self.skipTest("accounting absent")
        Tableau = self.env["bf.dashboard"]
        self.assertEqual(Tableau.with_context(lang="fr_CA").action_view_draft_invoices()["name"],
                         "Factures brouillon")
        self.assertEqual(Tableau.with_context(lang="en_US").action_view_draft_invoices()["name"],
                         "Draft invoices")

    # ------------------------------------------------------------- singulier
    def test_one_is_not_plural(self):
        """« 1 autres éléments attendent » : un seul n'est pas un pluriel."""
        def today(n):
            return [{"key": "today", "sev": "warn", "count": n,
                     "rows": [{"title": "4 activités à traiter", "sev": "warn", "res_id": False}]}]
        fr = self._home("fr_CA")
        self.assertEqual(fr._headline(today(2)),
                         "Le plus pressant : 4 activités à traiter. Un autre élément attend.")
        self.assertEqual(fr._headline(today(3)),
                         "Le plus pressant : 4 activités à traiter. 2 autres éléments attendent.")
        self.assertEqual(self._home("en_US")._headline(today(2)),
                         "Most pressing: 4 activités à traiter. One other item is waiting.")

    def test_one_other_waiting_task_is_singular(self):
        Task = self.env.get("project.task")
        if Task is None or "05_waiting_client" not in dict(Task._fields["state"].selection or []):
            self.skipTest("no waiting states on this database")
        projet = self.env["project.project"].create({"name": "Singular waiting project"})

        def waiting(name):
            client = self.env["res.partner"].create({"name": "Client " + name})
            Task.create({"name": name, "project_id": projet.id, "partner_id": client.id,
                         "state": "05_waiting_client", "user_ids": [(6, 0, self.lectrice.ids)]})

        def overflow():
            return [l["title"] for l in self._home("fr_CA").sudo()._c_waiting() if not l["res_id"]]

        self.patch(type(self.env["bf.home"]), "WAITING_CLIENTS", 1)
        waiting("Première attente")
        waiting("Deuxième attente")
        self.assertEqual(overflow(), ["Une autre tâche en attente"])
        waiting("Troisième attente")
        self.assertEqual(overflow(), ["2 autres tâches en attente"])

    def test_one_late_task_is_singular(self):
        Task = self.env.get("project.task")
        if Task is None:
            self.skipTest("project absent")
        projet = self.env["project.project"].create({"name": "Singular late project"})
        hier = fields.Datetime.now() - timedelta(days=3)

        def late():
            Task.create({"name": "En retard", "project_id": projet.id, "date_deadline": hier,
                         "user_ids": [(6, 0, self.lectrice.ids)]})
            return [l["title"] for l in self._home("fr_CA").sudo()._c_tasks()
                    if "échéance est passée" in l["title"]]

        self.assertEqual(late(), ["Une tâche dont l'échéance est passée"])
        self.assertEqual(late(), ["2 tâches dont l'échéance est passée"])

    def test_an_activity_due_yesterday_is_not_one_day_old(self):
        jour = fields.Date.context_today(self._home("fr_CA"))
        self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id("res.partner"),
            "res_id": self.lectrice.partner_id.id, "user_id": self.lectrice.id,
            "date_deadline": jour - timedelta(days=1), "summary": "Hier",
        })
        rows = self._home("fr_CA").sudo()._c_activities()
        self.assertEqual(rows[0]["sub"], "La plus vieille était due hier")

    def test_one_target_to_follow_up_is_singular(self):
        """Relances : compte simulé à 1 (une cible exige toute une campagne)."""
        if self.env.get("bf.outreach.target") is None:
            self.skipTest("bf_outreach absent")
        self.patch(type(self.env["bf.outreach.target"]), "search_count", lambda *a, **k: 1)
        self.assertEqual(self._home("fr_CA").sudo()._c_outreach()[0]["title"],
                         "Une cible à relancer")

    def test_an_email_from_yesterday_is_not_one_day_old(self):
        """Courriels : compte et âge simulés à 1 (un bf.email exige toute une boîte)."""
        Home = self._home("fr_CA").sudo()
        if not Home._has("bf.email", "user_id", "is_handled", "imap_in_inbox", "source", "date"):
            self.skipTest("bf_email_management absent")
        self.patch(type(self.env["bf.email"]), "search_count", lambda *a, **k: 1)
        self.patch(type(self.env["bf.home"]), "_days_since", lambda *a, **k: 1)
        self.assertEqual(Home._c_email()[0]["sub"], "Le plus ancien est arrivé hier")
