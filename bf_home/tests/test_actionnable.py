# -*- coding: utf-8 -*-
"""Every row on the home screen asks for something the reader can do.

On a real database, the screen named as « le plus pressant » a task
waiting on a client whose follow-up was already booked for January, offered
« Préparer · aucun ordre du jour » on an anniversary, listed a task waiting on
the client among the reader's own late work, dated a September wait « 21 j »,
and filed consents expired for a week under « dans les 30 jours ». One test per
row that asked for nothing.
"""

import re
from datetime import datetime, time, timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestActionable(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Home = cls.env["bf.home"]
        cls.Task = cls.env.get("project.task")

    # ------------------------------------------------------------------ tasks
    def _need_waiting(self):
        if self.Task is None or "05_waiting_client" not in dict(
                self.Task._fields["state"].selection or []):
            self.skipTest("ce locataire ne porte pas les états d'attente")

    def _task(self, **vals):
        project = self.env["project.project"].create({"name": "Projet du test"})
        partner = self.env["res.partner"].create({"name": "Client du test"})
        base = {"name": "Tâche du test", "project_id": project.id,
                "partner_id": partner.id, "user_ids": [(6, 0, self.env.user.ids)]}
        base.update(vals)
        return self.Task.create(base)

    def _waiting_ids(self):
        return {r["res_id"] for r in self.Home._c_waiting() if r["res_id"]}

    def test_a_waiting_task_is_not_my_late_work(self):
        """Its deadline has passed, but the ball is with the client."""
        self._need_waiting()
        t = self._task(state="05_waiting_client",
                       date_deadline=fields.Datetime.now() - timedelta(days=3))
        for row in self.Home._c_tasks():
            self.assertNotIn(t, self.Task.search(row["domain"]),
                             "une tâche en attente du client est sortie dans « %s »" % row["title"])

    def test_a_blocked_task_is_not_due_today(self):
        """Blocked by another task (04): nothing to do on it today."""
        self._need_waiting()
        if "04_waiting_normal" not in dict(self.Task._fields["state"].selection or []):
            self.skipTest("pas d'état 04")
        t = self._task(date_deadline=fields.Datetime.now())
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_task SET state = '04_waiting_normal' WHERE id = %s", (t.id,))
        self.env.invalidate_all()
        for row in self.Home._c_tasks():
            self.assertNotIn(t, self.Task.search(row["domain"]),
                             "une tâche bloquée est sortie dans « %s »" % row["title"])

    def test_waiting_band_is_the_readers_own(self):
        self._need_waiting()
        other = self.env["res.users"].create({
            "name": "Autre usager", "login": "autre-essai@example.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("project.group_project_user").id])]})
        t = self._task(state="05_waiting_client", user_ids=[(6, 0, other.ids)])
        rows = self.Home._c_waiting()
        self.assertNotIn(t.id, self._waiting_ids())
        for r in rows:
            self.assertNotIn(t, self.Task.search(r["domain"]),
                             "la tâche d'un autre usager est comptée dans « %s »" % r["title"])

    def test_a_planned_follow_up_is_not_asked_again(self):
        """« Relancer » on a task whose follow-up is already booked asks for nothing."""
        self._need_waiting()
        planned = self._task(name="Relance déjà planifiée", state="05_waiting_client")
        self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id("project.task"),
            "res_id": planned.id, "user_id": self.env.uid,
            "date_deadline": fields.Date.today() + timedelta(days=15),
            "summary": "Relancer le client",
        })
        bare = self._task(name="Rien de planifié", state="05_waiting_client")
        colleague = self.env["res.users"].create({
            "name": "Collègue", "login": "collegue-essai@example.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        stale = self._task(name="Activité d'un collègue en retard", state="05_waiting_client")
        mine = self._task(name="Mon activité en retard", state="05_waiting_client")
        for task, user in ((stale, colleague), (mine, self.env.user)):
            self.env["mail.activity"].create({
                "res_model_id": self.env["ir.model"]._get_id("project.task"),
                "res_id": task.id, "user_id": user.id,
                "date_deadline": fields.Date.today() - timedelta(days=30),
                "summary": "Relancer le client",
            })
        # Three clients would fill the band: show them all.
        self.patch(type(self.Home), "WAITING_CLIENTS", 50)
        shown = self._waiting_ids()
        self.assertNotIn(planned.id, shown, "une relance déjà planifiée ne se propose pas")
        self.assertIn(bare.id, shown, "sans relance planifiée, la tâche doit se proposer")
        self.assertIn(stale.id, shown, "l'activité en retard d'un collègue ne planifie rien")
        self.assertNotIn(mine.id, shown, "mon activité sort déjà dans « activités à traiter »")

    def test_the_wait_is_dated_from_the_state_change(self):
        """A bulk write is not the start of a wait."""
        self._need_waiting()
        t = self._task(state="01_in_progress")
        self.env.flush_all()
        self.env.cr.precommit.run()             # creation settled: the next write is tracked
        t.state = "05_waiting_client"
        self.env.flush_all()
        self.env.cr.precommit.run()             # the tracking is written here
        field = self.env["ir.model.fields"]._get("project.task", "state")
        tracks = self.env["mail.tracking.value"].sudo().search([
            ("field_id", "=", field.id), ("mail_message_id.res_id", "=", t.id),
            ("mail_message_id.model", "=", "project.task")])
        if not tracks:
            self.skipTest("l'état n'est pas suivi sur ce locataire")
        long_ago = fields.Datetime.now() - timedelta(days=40)
        # The message's date, as the demo refresh shifts it; the tracking's own
        # create_date is left at today on purpose.
        self.env.cr.execute("UPDATE mail_message SET date = %s WHERE id IN %s",
                            (long_ago, tuple(tracks.mail_message_id.ids)))
        self.env.cr.execute("UPDATE project_task SET create_date = %s WHERE id = %s",
                            (long_ago - timedelta(days=5), t.id))
        t.name = "Écriture de masse d'aujourd'hui"   # write_date = now
        self.env.flush_all()
        self.env.invalidate_all()
        row = next(r for r in self.Home._c_waiting() if r["res_id"] == t.id)
        self.assertEqual(re.findall(r"\d+", row["age"]), ["40"],
                         "l'attente doit se dater de l'entrée dans l'état : %s" % row["age"])
        self.assertEqual(row["sev"], "crit")

    def test_a_tracked_exit_does_not_restart_the_wait(self):
        """05 (tracked, 130 d ago) → 04 (tracked, 17 d ago) → 05 (not tracked)."""
        self._need_waiting()
        if "04_waiting_normal" not in dict(self.Task._fields["state"].selection or []):
            self.skipTest("pas d'état 04")
        t = self._task(state="01_in_progress")
        field = self.env["ir.model.fields"]._get("project.task", "state")

        def move(state, days):
            self.env.flush_all()
            self.env.cr.precommit.run()
            before = set(self.env["mail.tracking.value"].sudo().search([
                ("field_id", "=", field.id), ("mail_message_id.res_id", "=", t.id),
                ("mail_message_id.model", "=", "project.task")]).ids)
            t.state = state
            self.env.flush_all()
            self.env.cr.precommit.run()
            new = set(self.env["mail.tracking.value"].sudo().search([
                ("field_id", "=", field.id), ("mail_message_id.res_id", "=", t.id),
                ("mail_message_id.model", "=", "project.task")]).ids) - before
            if not new:
                self.skipTest("l'état n'est pas suivi sur ce locataire")
            msgs = self.env["mail.tracking.value"].sudo().browse(list(new)).mail_message_id
            self.env.cr.execute("UPDATE mail_message SET date = %s WHERE id IN %s",
                                (fields.Datetime.now() - timedelta(days=days), tuple(msgs.ids)))

        self.env.cr.execute("UPDATE project_task SET create_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=200), t.id))
        move("05_waiting_client", 130)
        move("04_waiting_normal", 17)
        self.env.cr.execute("UPDATE project_task SET state = '05_waiting_client' WHERE id = %s", (t.id,))
        self.env.invalidate_all()
        row = next(r for r in self.Home._c_waiting() if r["res_id"] == t.id)
        self.assertEqual(re.findall(r"\d+", row["age"]), ["130"], row["age"])

    # --------------------------------------------------------------- meetings
    def test_only_real_meetings_ask_for_an_agenda(self):
        if "calendar.event" not in self.env:
            self.skipTest("pas d'agenda")
        Ev = self.env["calendar.event"]
        today = fields.Date.context_today(self.Home)
        me = self.env.user.partner_id
        guest = self.env["res.partner"].create({"name": "Invité"})
        both = [(6, 0, (me | guest).ids)]
        at = {"start": datetime.combine(today, time(15, 0)),
              "stop": datetime.combine(today, time(16, 0))}
        real = Ev.create(dict(at, name="Vraie rencontre", partner_ids=both))
        solo = Ev.create(dict(at, name="Bloc de travail", partner_ids=[(6, 0, me.ids)]))
        free = Ev.create(dict(at, name="Marqué disponible", partner_ids=both, show_as="free"))
        allday = Ev.create({"name": "Anniversaire", "allday": True, "partner_ids": both,
                            "start_date": today, "stop_date": today})
        shown = {r["res_id"] for r in self.Home._c_meetings()}
        self.assertIn(real.id, shown)
        for ev in (solo, free, allday):
            self.assertNotIn(ev.id, shown, "« %s » n'est pas une rencontre à préparer" % ev.name)

    # --------------------------------------------------------------- consents
    def test_an_expired_consent_is_not_due_soon(self):
        Consent = self.env.get("privacy.consent")
        if Consent is None or not self.Home._has("privacy.consent", "expires_at", "active"):
            self.skipTest("pas de consentements")
        subject = self.env["res.partner"].create({"name": "Sujet"})
        vals = {"subject_partner_id": subject.id}
        purpose = self.env["privacy.purpose"].search([], limit=1) if "privacy.purpose" in self.env else None
        if purpose:
            vals["purpose_id"] = purpose.id
        made = {k: Consent.create(dict(vals)) for k in (
            "lapsed", "soon", "refused", "renewed", "successor", "pending_soon", "expired",
            "renewed_refused", "refused_successor")}
        past = fields.Datetime.now() - timedelta(days=4)
        future = fields.Datetime.now() + timedelta(days=10)
        # Straight to the columns: bf_work_hours_privacy refuses to move the expiry
        # of a consent through the ORM, and this test is about the band, not that rule.
        self.env.flush_all()
        for key, status, when in (
                ("lapsed", "granted", past), ("soon", "granted", future),
                ("refused", "refused", past),      # an answer, not a lapse
                ("renewed", "granted", past),      # its renewal is already out
                ("successor", "pending", None),
                ("pending_soon", "pending", future),  # never given: nothing to renew
                ("expired", "expired", past),      # what the status becomes after the date
                ("renewed_refused", "granted", past),   # renewed, the renewal refused:
                ("refused_successor", "refused", None)):  # action_renew still refuses it
            self.env.cr.execute(
                "UPDATE privacy_consent SET status = %s, expires_at = %s WHERE id = %s",
                (status, when, made[key].id))
        if "renewed_to_id" in Consent._fields:
            for old, new in (("renewed", "successor"), ("renewed_refused", "refused_successor")):
                self.env.cr.execute("UPDATE privacy_consent SET renewed_to_id = %s WHERE id = %s",
                                    (made[new].id, made[old].id))
        self.env.invalidate_all()
        rows = {r["sev"]: r for r in self.Home._c_privacy()}
        self.assertIn("crit", rows, "un consentement expiré doit avoir sa ligne")
        crit = Consent.search(rows["crit"]["domain"])
        warn = Consent.search(rows["warn"]["domain"])
        self.assertIn(made["lapsed"], crit)
        self.assertIn(made["expired"], crit)
        self.assertNotIn(made["soon"], crit)
        self.assertIn(made["soon"], warn)
        self.assertNotIn(made["lapsed"], warn,
                         "un consentement expiré ne se range pas « dans les 30 jours »")
        self.assertNotIn(made["refused"], crit, "un refus ne se renouvelle pas")
        self.assertNotIn(made["pending_soon"], warn, "un consentement jamais donné ne se renouvelle pas")
        if "renewed_to_id" in Consent._fields:
            self.assertNotIn(made["renewed"], crit, "son renouvellement est déjà parti")
            self.assertNotIn(made["renewed_refused"], crit,
                             "action_renew refuse un consentement déjà renouvelé")

    # --------------------------------------------------------------- headline
    def test_the_headline_starts_with_my_work(self):
        def band(key, sev, title):
            return {"key": key, "sev": sev, "count": 1,
                    "rows": [{"title": title, "sev": sev}]}
        line = self.Home.with_context(lang="en_US")._headline([
            band("today", "warn", "4 activities to handle"),
            band("them", "crit", "Exploration of the Orvane platform"),
            band("money", "crit", "2 hour banks to watch"),
        ])
        self.assertIn("4 activities to handle", line)
        self.assertNotIn("Orvane", line.split(".")[0])
        only_them = self.Home.with_context(lang="en_US")._headline([
            band("them", "crit", "Exploration of the Orvane platform")])
        self.assertIn("exploration of the Orvane platform", only_them,
                      "seule la première lettre se met en minuscule")

    def test_the_headline_names_a_row_that_asks_something(self):
        """A meeting whose agenda is ready asks nothing: the amber row leads."""
        H = self.Home.with_context(lang="en_US")
        ready = {"title": "Ottoline Varga's Farewell", "sev": "calm", "res_id": 7}
        acts = {"title": "8 activities to handle", "sev": "warn", "res_id": False}
        today = {"key": "today", "sev": "warn", "count": 2, "rows": [ready, acts]}
        line = H._headline([today])
        self.assertIn("8 activities to handle", line.split(".")[0])
        self.assertNotIn("Farewell", line)
        # A record's own name keeps its capital.
        line = H._headline([{"key": "today", "sev": "warn", "count": 1,
                             "rows": [dict(ready, sev="warn")]}])
        self.assertIn("Ottoline Varga's Farewell", line)
        # A calm « today » gives way to a red alarm the reader can act on.
        money = {"key": "money", "sev": "crit", "count": 1,
                 "rows": [{"title": "2 hour banks to watch", "sev": "crit", "res_id": False}]}
        line = H._headline([{"key": "today", "sev": "calm", "count": 1, "rows": [ready]}, money])
        self.assertIn("2 hour banks to watch", line.split(".")[0])
        # ... and to an amber one too; a red wait on the client still does not lead.
        risk = {"key": "risk", "sev": "warn", "count": 1,
                "rows": [{"title": "4 consents to renew", "sev": "warn", "res_id": False}]}
        them = {"key": "them", "sev": "crit", "count": 1,
                "rows": [{"title": "Orvane platform", "sev": "crit", "res_id": 9}]}
        line = H._headline([{"key": "today", "sev": "calm", "count": 1, "rows": [ready]},
                            them, risk])
        self.assertIn("4 consents to renew", line.split(".")[0])
