import itertools
from datetime import datetime, timedelta

import pytz

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDeadlineKanban(TransactionCase):
    """Moving a card between the date columns of the task kanban.

    The column ranges are the ones `web_read_group` returns, never rebuilt by
    hand: the move must agree with the columns Odoo actually draws.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Messages are matched in the source language; French has its own test.
        cls.Task = cls.env["project.task"].with_context(lang="en_US")
        cls.project = cls.env["project.project"].create({"name": "Deadline kanban"})
        cls.numero = itertools.count(1)

    def _tache(self, echeance_locale, tz="America/Toronto", **vals):
        """A task whose deadline is given in local time of `tz`."""
        if echeance_locale:
            fuseau = pytz.timezone(tz)
            utc = fuseau.localize(echeance_locale).astimezone(pytz.utc)
            vals["date_deadline"] = utc.replace(tzinfo=None)
        else:
            vals["date_deadline"] = False
        # bf_time_of_day, when present, proposes a time slot by default and
        # rewrites the hour of the deadline: the move is measured without it.
        if "time_of_day_id" in self.Task._fields:
            vals["time_of_day_id"] = False
        return self.Task.with_context(tz=tz).create({
            "name": "Deadline kanban task %s" % next(self.numero),
            "project_id": self.project.id,
            **vals,
        })

    def _colonnes(self, granularite, tz, extra=None):
        Task = self.Task.with_context(tz=tz, **(extra or {}))
        res = Task.web_read_group(
            [("project_id", "=", self.project.id)], ["date_deadline"],
            ["date_deadline:%s" % granularite])
        return res["groups"]

    def _colonne(self, granularite, tz, jour_local):
        """The range of the column holding `jour_local` (a date), from Odoo."""
        fuseau = pytz.timezone(tz)
        sonde = self._tache(datetime.combine(jour_local, datetime.min.time())
                            + timedelta(hours=12), tz=tz)
        try:
            for groupe in self._colonnes(granularite, tz):
                rng = groupe.get("__range", {}).get("date_deadline:%s" % granularite)
                if not rng:
                    continue
                de = pytz.utc.localize(fields.Datetime.to_datetime(rng["from"])).astimezone(fuseau)
                a = pytz.utc.localize(fields.Datetime.to_datetime(rng["to"])).astimezone(fuseau)
                if de.date() <= jour_local < a.date():
                    return {"from": rng["from"], "to": rng["to"]}
        finally:
            sonde.unlink()
        self.fail("no column for %s" % jour_local)

    def _local(self, tache, tz):
        return pytz.utc.localize(tache.date_deadline).astimezone(pytz.timezone(tz))

    def _deplacer(self, tache, tz, granularite, de, vers):
        source = self._colonne(granularite, tz, de) if de else False
        cible = self._colonne(granularite, tz, vers) if vers else False
        return tache.with_context(tz=tz).bf_kanban_move_deadline(source, cible, granularite)

    # ------------------------------------------------------------------
    # The deadline moves and keeps its time of day
    # ------------------------------------------------------------------

    def test_jour_garde_l_heure(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        self._deplacer(tache, tz, "day", datetime(2026, 12, 3).date(), datetime(2026, 12, 5).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 5, 14, 0))

    def test_jour_vers_le_passe(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 10, 8, 30), tz=tz)
        self._deplacer(tache, tz, "day", datetime(2026, 12, 10).date(), datetime(2026, 12, 1).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 1, 8, 30))

    def test_fuseau_d_auckland(self):
        # A person in Pacific/Auckland: their columns are NZ days, and a
        # deadline at 09:00 NZ is the previous day in UTC.
        tz = "Pacific/Auckland"
        tache = self._tache(datetime(2026, 12, 3, 9, 0), tz=tz)
        self._deplacer(tache, tz, "day", datetime(2026, 12, 3).date(), datetime(2026, 12, 4).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 4, 9, 0))
        self.assertEqual(tache.date_deadline, datetime(2026, 12, 3, 20, 0))

    def test_changement_d_heure(self):
        # Toronto moves to daylight time on 2027-03-14: 09:00 stays 09:00
        # local, so 14:00 UTC becomes 13:00 UTC.
        tz = "America/Toronto"
        tache = self._tache(datetime(2027, 3, 10, 9, 0), tz=tz)
        self.assertEqual(tache.date_deadline, datetime(2027, 3, 10, 14, 0))
        self._deplacer(tache, tz, "day", datetime(2027, 3, 10).date(), datetime(2027, 3, 17).date())
        self.assertEqual(tache.date_deadline, datetime(2027, 3, 17, 13, 0))

    def test_semaine_garde_le_jour_de_la_semaine(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 2, 16, 0), tz=tz)  # a Wednesday
        self._deplacer(tache, tz, "week", datetime(2026, 12, 2).date(), datetime(2026, 12, 16).date())
        local = self._local(tache, tz)
        self.assertEqual(local.replace(tzinfo=None), datetime(2026, 12, 16, 16, 0))
        self.assertEqual(local.weekday(), 2)

    def test_mois_borne_a_la_fin_du_mois(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2027, 1, 31, 10, 0), tz=tz)
        self._deplacer(tache, tz, "month", datetime(2027, 1, 31).date(), datetime(2027, 2, 10).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2027, 2, 28, 10, 0))

    def test_trimestre_et_annee(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2027, 2, 15, 10, 0), tz=tz)
        self._deplacer(tache, tz, "quarter", datetime(2027, 2, 15).date(), datetime(2027, 5, 1).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2027, 5, 15, 10, 0))
        self._deplacer(tache, tz, "year", datetime(2027, 5, 15).date(), datetime(2028, 1, 1).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2028, 5, 15, 10, 0))

    def test_tache_sans_echeance_prend_la_fin_de_la_colonne(self):
        tz = "America/Toronto"
        tache = self._tache(False, tz=tz)
        self._deplacer(tache, tz, "day", None, datetime(2026, 12, 8).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 8, 23, 59, 59))

    # ------------------------------------------------------------------
    # Refusals: the card goes back, nothing is written
    # ------------------------------------------------------------------

    def test_refus_vers_aucune_echeance(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        avant = tache.date_deadline
        with self.assertRaisesRegex(UserError, "clear the field"):
            self._deplacer(tache, tz, "day", datetime(2026, 12, 3).date(), None)
        self.assertEqual(tache.date_deadline, avant)

    def test_refus_tache_changee_entre_temps(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        with self.assertRaisesRegex(UserError, "changed in the meantime"):
            self._deplacer(tache, tz, "day", datetime(2026, 12, 4).date(), datetime(2026, 12, 6).date())
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 3, 14, 0))

    def test_refus_tache_sans_echeance_annoncee_datee(self):
        tz = "America/Toronto"
        tache = self._tache(False, tz=tz)
        with self.assertRaisesRegex(UserError, "changed in the meantime"):
            self._deplacer(tache, tz, "day", datetime(2026, 12, 4).date(), datetime(2026, 12, 6).date())
        self.assertFalse(tache.date_deadline)

    def test_refus_granularite_inconnue(self):
        tache = self._tache(datetime(2026, 12, 3, 14, 0))
        with self.assertRaisesRegex(UserError, "not supported"):
            tache.bf_kanban_move_deadline(
                {"from": "2026-12-03 05:00:00", "to": "2026-12-04 05:00:00"},
                {"from": "2026-12-05 05:00:00", "to": "2026-12-06 05:00:00"},
                "hour")

    def test_refus_echeance_calculee(self):
        if "bf_schedule_mode" not in self.Task._fields:
            self.skipTest("no computed deadline (bf_schedule_mode) on this database")
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        tache.bf_schedule_mode = "computed"
        avant = tache.date_deadline
        with self.assertRaisesRegex(UserError, "computed from the tasks it depends on"):
            self._deplacer(tache, tz, "day", datetime(2026, 12, 3).date(), datetime(2026, 12, 5).date())
        self.assertEqual(tache.date_deadline, avant)

    def test_droits_de_la_personne(self):
        # The write runs under the rights of the person: a portal user who
        # reads nothing of the project cannot move anything.
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        source = self._colonne("day", tz, datetime(2026, 12, 3).date())
        cible = self._colonne("day", tz, datetime(2026, 12, 5).date())
        portail = self.env["res.users"].create({
            "name": "Portal user", "login": "portal-deadline-kanban@example.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        with self.assertRaises(AccessError):
            tache.with_user(portail).with_context(tz=tz).bf_kanban_move_deadline(source, cible, "day")
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 3, 14, 0))

    # ------------------------------------------------------------------
    # Empty columns: a 14-day window, only in the kanban
    # ------------------------------------------------------------------

    def _jours(self, groupes, tz, granularite="day"):
        fuseau = pytz.timezone(tz)
        jours = []
        for groupe in groupes:
            rng = groupe.get("__range", {}).get("date_deadline:%s" % granularite)
            if rng:
                jours.append(pytz.utc.localize(
                    fields.Datetime.to_datetime(rng["from"])).astimezone(fuseau).date())
        return jours

    def test_fenetre_de_quatorze_jours(self):
        tz = "America/Toronto"
        aujourd_hui = datetime.now(pytz.timezone(tz)).date()
        loin = aujourd_hui + timedelta(days=200)
        self._tache(datetime.combine(loin, datetime.min.time()) + timedelta(hours=10), tz=tz)
        # A column of the window that already holds a task is not doubled.
        dans = aujourd_hui + timedelta(days=3)
        self._tache(datetime.combine(dans, datetime.min.time()) + timedelta(hours=10), tz=tz)
        groupes = self._colonnes("day", tz, {"bf_deadline_kanban": True})
        jours = self._jours(groupes, tz)
        attendus = [aujourd_hui + timedelta(days=n) for n in range(15)]
        self.assertEqual(jours, attendus + [loin])
        comptes = {j: g["date_deadline_count"] for j, g in zip(jours, groupes)}
        self.assertEqual(comptes[dans], 1)
        self.assertEqual(comptes[aujourd_hui], 0)

    def test_sans_le_kanban_aucune_colonne_ajoutee(self):
        # The list view and the other callers of web_read_group are untouched.
        tz = "America/Toronto"
        loin = datetime.now(pytz.timezone(tz)).date() + timedelta(days=200)
        self._tache(datetime.combine(loin, datetime.min.time()) + timedelta(hours=10), tz=tz)
        self.assertEqual(self._jours(self._colonnes("day", tz), tz), [loin])

    def test_fenetre_a_la_semaine_et_au_mois(self):
        tz = "America/Toronto"
        self._tache(datetime(2030, 6, 1, 10, 0), tz=tz)
        # A task inside the window: its week and its month are not doubled.
        dans = datetime.now(pytz.timezone(tz)).date() + timedelta(days=2)
        self._tache(datetime.combine(dans, datetime.min.time()) + timedelta(hours=10), tz=tz)
        semaines = self._jours(self._colonnes("week", tz, {"bf_deadline_kanban": True}), tz, "week")
        self.assertEqual(len(semaines), 6 + 1)
        mois = self._jours(self._colonnes("month", tz, {"bf_deadline_kanban": True}), tz, "month")
        self.assertEqual(len(mois), 3 + 1)
        annees = self._jours(self._colonnes("year", tz, {"bf_deadline_kanban": True}), tz, "year")
        # No window by the year: only the two years that hold tasks.
        self.assertEqual(len(annees), 2)

    def test_fenetre_dans_le_fuseau_de_la_personne(self):
        # Late evening in Toronto is already tomorrow in Auckland: the window
        # starts on the person's own today.
        tz = "Pacific/Auckland"
        aujourd_hui = datetime.now(pytz.timezone(tz)).date()
        jours = self._jours(self._colonnes("day", tz, {"bf_deadline_kanban": True}), tz)
        self.assertEqual(jours[0], aujourd_hui)
        self.assertEqual(len(jours), 15)

    def test_colonne_aucune_gardee(self):
        # Tasks without a deadline keep their column after the window.
        tz = "America/Toronto"
        self._tache(False, tz=tz)
        groupes = self._colonnes("day", tz, {"bf_deadline_kanban": True})
        self.assertEqual(len(groupes), 16)
        sans = [g for g in groupes if not g.get("date_deadline:day")]
        self.assertEqual(len(sans), 1)
        self.assertEqual(sans[0]["date_deadline_count"], 1)

    def test_message_en_francais(self):
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.skipTest("fr_CA is not installed")
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        source = self._colonne("day", tz, datetime(2026, 12, 3).date())
        with self.assertRaisesRegex(UserError, "ouvrez-la et videz le champ"):
            tache.with_context(tz=tz, lang="fr_CA").bf_kanban_move_deadline(source, False, "day")

    # ------------------------------------------------------------------
    # Window placement, filters, order and malformed arguments
    # ------------------------------------------------------------------

    def _plis(self, groupes):
        return [bool(g.get("__fold")) for g in groupes if g.get("date_deadline:day")]

    def test_a_vue_clairsemee_les_vraies_colonnes_restent_ouvertes(self):
        # Three far tasks: the window may only open 10 - 3 = 7 empty columns,
        # the 8 others fold, the 3 columns holding tasks never fold.
        tz = "Pacific/Auckland"
        for jour in (datetime(2027, 1, 12, 9), datetime(2027, 2, 9, 9), datetime(2027, 3, 16, 9)):
            self._tache(jour, tz=tz)
        groupes = [g for g in self._colonnes("day", tz, {"bf_deadline_kanban": True})
                   if g.get("date_deadline:day")]
        self.assertEqual(len(groupes), 18)
        pleines = [g for g in groupes if g["date_deadline_count"]]
        vides = [g for g in groupes if not g["date_deadline_count"]]
        self.assertEqual([bool(g.get("__fold")) for g in pleines], [False] * 3)
        self.assertEqual(sum(1 for g in vides if not g.get("__fold")), 7)
        self.assertEqual(sum(1 for g in vides if g.get("__fold")), 8)

    def test_a_vue_dense_toutes_les_vides_repliees(self):
        tz = "America/Toronto"
        for n in range(12):
            self._tache(datetime(2030, 1, 1 + n, 9), tz=tz)
        groupes = [g for g in self._colonnes("day", tz, {"bf_deadline_kanban": True})
                   if g.get("date_deadline:day")]
        self.assertTrue(all(g.get("__fold") for g in groupes if not g["date_deadline_count"]))
        self.assertFalse(any(g.get("__fold") for g in groupes if g["date_deadline_count"]))

    def test_d_filtre_sur_l_echeance_sans_fenetre(self):
        tz = "America/Toronto"
        loin = datetime.now(pytz.timezone(tz)).date() + timedelta(days=200)
        self._tache(datetime.combine(loin, datetime.min.time()) + timedelta(hours=10), tz=tz)
        res = self.Task.with_context(tz=tz, bf_deadline_kanban=True).web_read_group(
            [("project_id", "=", self.project.id), ("date_deadline", ">", "2026-01-01")],
            ["date_deadline"], ["date_deadline:day"])
        self.assertEqual(self._jours(res["groups"], tz), [loin])

    def test_e_ordre_decroissant_respecte(self):
        tz = "America/Toronto"
        loin = datetime.now(pytz.timezone(tz)).date() + timedelta(days=200)
        self._tache(datetime.combine(loin, datetime.min.time()) + timedelta(hours=10), tz=tz)
        res = self.Task.with_context(tz=tz, bf_deadline_kanban=True).web_read_group(
            [("project_id", "=", self.project.id)], ["date_deadline"], ["date_deadline:day"],
            orderby="date_deadline DESC")
        jours = self._jours(res["groups"], tz)
        self.assertEqual(jours, sorted(jours, reverse=True))
        self.assertEqual(jours[0], loin)
        self.assertEqual(len(jours), 16)

    def test_f_arguments_malformes_refuses_proprement(self):
        tz = "America/Toronto"
        tache = self._tache(datetime(2026, 12, 3, 14, 0), tz=tz)
        source = self._colonne("day", tz, datetime(2026, 12, 3).date())
        for cible in ("texte", {"from": "2026-13-45 00:00:00", "to": "2026-12-06 05:00:00"},
                      {"from": "a", "to": "b"}, ["2026-12-05"]):
            with self.assertRaisesRegex(UserError, "valid date range|no date range"):
                tache.with_context(tz=tz).bf_kanban_move_deadline(source, cible, "day")
        with self.assertRaisesRegex(UserError, "valid date range"):
            tache.with_context(tz=tz).bf_kanban_move_deadline(
                "texte", {"from": "2026-12-05 05:00:00", "to": "2026-12-06 05:00:00"}, "day")
        self.assertEqual(self._local(tache, tz).replace(tzinfo=None), datetime(2026, 12, 3, 14, 0))
