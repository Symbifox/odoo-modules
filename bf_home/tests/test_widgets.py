# -*- coding: utf-8 -*-
"""Les widgets de l'accueil.

Ce que ces essais tiennent :

* un widget arrive masqué, partout : dans l'ordre du module comme dans une
  disposition enregistrée avant lui ;
* chacun lit SES données : ses heures, ses rendez-vous, le pipeline de son
  équipe, ses raccourcis, ses notes ;
* un raccourci ne vise qu'un menu que l'usager voit, et personne ne retire
  celui d'un autre ;
* une note de l'accueil est une vraie ``bf.note``, créée sous les droits de
  l'usager.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_home.models.bf_home_widgets import WIDGET_MODELS, _hours


@tagged("post_install", "-at_install")
class TestWidgetsAccueil(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["bf.home.layout"].sudo().search([]).unlink()
        groupes = ["base.group_user"]
        for xmlid in ("hr_timesheet.group_hr_timesheet_user", "sales_team.group_sale_salesman"):
            if cls.env.ref(xmlid, raise_if_not_found=False):
                groupes.append(xmlid)
        # Alice approuve les feuilles de temps : elle VOIT celles de Bob. Sans ça, la
        # règle d'hr_timesheet masquait les lignes des autres et l'essai de « Ma
        # semaine » passait même sans filtre sur l'usager (mutant survivant).
        approbation = ["hr_timesheet.group_hr_timesheet_approver"] \
            if cls.env.ref("hr_timesheet.group_hr_timesheet_approver", raise_if_not_found=False) else []
        cls.alice = new_test_user(cls.env, login="bfw_alice", groups=",".join(groupes + approbation),
                                  tz="America/Montreal")
        cls.bob = new_test_user(cls.env, login="bfw_bob", groups=",".join(groupes))

    def home(self, user):
        return self.env["bf.home"].with_user(user)

    def _need_timesheet(self):
        # account.analytic.line vient d'analytic, qu'installe project sans
        # hr_timesheet : le modèle existe alors sans project_id, « Ma semaine » ne
        # se calcule pas, et w valait None (erreur sur base vierge, pas un échec).
        if self.env.get("account.analytic.line") is None \
                or "project_id" not in self.env["account.analytic.line"]._fields:
            self.skipTest("hr_timesheet absent")

    def widget(self, user, key):
        found = [w for w in self.home(user)._home_widgets(keys=set(WIDGET_MODELS))
                 if w["key"] == key]
        return found[0] if found else None

    # --------------------------------------------------------- disposition
    def test_widgets_masques_d_abord(self):
        lay = self.home(self.alice).get_home_layout()
        widgets = [b for b in lay["blocks"] if b["key"].startswith("widget_")]
        self.assertIn("widget_pad", [b["key"] for b in widgets])
        self.assertTrue(all(b["hidden"] for b in widgets))
        # Après les panneaux, avant les tuiles, dans l'ordre du module.
        cles = [c["key"] for c in lay["catalogue"]]
        self.assertLess(cles.index("panel_hosting"), cles.index("widget_pad"))
        self.assertLess(cles.index("widget_pad"), cles.index("tile_overdue_tasks"))

    def test_disposition_d_hier_garde_les_widgets_masques(self):
        """Une disposition enregistrée avant 18.0.3.1.0 ne voit rien surgir."""
        self.env["bf.home.layout"].sudo().create(
            {"user_id": self.alice.id, "blocks": [{"key": "band_today", "hidden": False}]})
        lay = self.home(self.alice).get_home_layout()
        pad = next(b for b in lay["blocks"] if b["key"] == "widget_pad")
        self.assertTrue(pad["hidden"])
        # Montré, puis enregistré : il le reste.
        lay = self.home(self.alice).save_home_layout([{"key": "widget_pad", "hidden": False}])
        self.assertFalse(lay["blocks"][0]["hidden"])

    def test_un_widget_masque_n_est_pas_calcule(self):
        """Masquer n'est que du CSS : le serveur ne doit calculer que ce qui se montre."""
        self.assertEqual(self.home(self.alice).get_home_data()["widgets"], [])
        self.home(self.alice).save_home_layout([{"key": "widget_pad", "hidden": False}])
        data = self.home(self.alice).get_home_data()
        self.assertEqual([w["key"] for w in data["widgets"]], ["widget_pad"])
        # Le défaut de l'admin vaut pour Bob, qui n'a rien à lui.
        self.home(self.env.ref("base.user_admin")).save_default_home_layout(
            [{"key": "widget_pad", "hidden": False}])
        self.assertEqual([w["key"] for w in self.home(self.bob).get_home_data()["widgets"]],
                         ["widget_pad"])

    def test_heures_au_format_des_feuilles_de_temps(self):
        self.assertEqual(_hours(12.5), "12:30")
        self.assertEqual(_hours(0), "0:00")
        self.assertEqual(_hours(-0.5), "-0:30", "une correction négative")

    # -------------------------------------------------------------- semaine
    def test_ma_semaine(self):
        """Ses heures, pas celles qu'elle a le droit de voir."""
        self._need_timesheet()
        # hr_timesheet refuse une ligne de temps à un usager sans fiche d'employé.
        for user in (self.alice, self.bob):
            self.env["hr.employee"].create({"name": user.name, "user_id": user.id})
        projet = self.env["project.project"].create({"name": "BFW projet"})
        aujourd_hui = fields.Date.context_today(self.home(self.alice))
        Line = self.env["account.analytic.line"]
        Line.create({"name": "a", "project_id": projet.id, "user_id": self.alice.id,
                     "date": aujourd_hui, "unit_amount": 2.5})
        Line.create({"name": "b", "project_id": projet.id, "user_id": self.bob.id,
                     "date": aujourd_hui, "unit_amount": 7})
        w = self.widget(self.alice, "widget_week")
        self.assertEqual(w["total"], "2:30", "les heures de Bob ne sont pas les siennes")
        self.assertEqual(len(w["days"]), 7)
        self.assertEqual(sum(d["today"] for d in w["days"]), 1)
        self.assertEqual(w["projects"][0]["name"], "BFW projet")
        # La semaine affichée commence au premier jour de la langue.
        jour = next(d for d in w["days"] if d["today"])
        self.assertEqual(jour["hours"], "2:30")
        # Le premier jour est celui de la langue de l'usager.
        lang = self.env["res.lang"]._lang_get(self.alice.lang)
        premier = fields.Date.from_string(w["days"][0]["date"])
        self.assertEqual(premier.isoweekday(), int(lang.week_start))

    def test_semaine_commence_au_premier_jour_de_la_langue(self):
        self._need_timesheet()
        Lang = self.env["res.lang"].with_context(active_test=False)
        for code in ("fr_CA", "en_US"):
            lang = Lang.search([("code", "=", code)], limit=1)
            if not lang:
                continue
            lang.active = True
            self.alice.lang = code
            w = self.widget(self.alice, "widget_week")
            self.assertEqual(fields.Date.from_string(w["days"][0]["date"]).isoweekday(),
                             int(lang.week_start), code)

    def test_semaine_vide_reste_lisible(self):
        self._need_timesheet()
        w = self.widget(self.bob, "widget_week")
        if w is None:
            self.skipTest("feuilles de temps hors des droits du compte d'essai")
        self.assertEqual(w["total"], "0:00")

    # -------------------------------------------------------- rendez-vous
    def test_prochains_rendez_vous_les_miens(self):
        if self.env.get("calendar.event") is None:
            self.skipTest("calendar absent")
        Event = self.env["calendar.event"]
        demain = fields.Datetime.now() + timedelta(days=1)
        a_moi = Event.create({"name": "BFW avec Alice", "start": demain,
                              "stop": demain + timedelta(hours=1),
                              "partner_ids": [(6, 0, self.alice.partner_id.ids)]})
        Event.create({"name": "BFW sans elle", "start": demain,
                      "stop": demain + timedelta(hours=1),
                      "partner_ids": [(6, 0, self.bob.partner_id.ids)]})
        loin = fields.Datetime.now() + timedelta(days=30)
        Event.create({"name": "BFW trop loin", "start": loin, "stop": loin + timedelta(hours=1),
                      "partner_ids": [(6, 0, self.alice.partner_id.ids)]})
        w = self.widget(self.alice, "widget_agenda")
        noms = [e["name"] for e in w["events"]]
        self.assertIn("BFW avec Alice", noms)
        self.assertNotIn("BFW sans elle", noms)
        self.assertNotIn("BFW trop loin", noms)
        self.assertIn(a_moi.id, [e["id"] for e in w["events"]])

    def test_journee_entiere_se_lit_en_dates(self):
        """Odoo range le stop d'une journée entière à 18 h UTC : on lit les dates."""
        if self.env.get("calendar.event") is None:
            self.skipTest("calendar absent")
        Event = self.env["calendar.event"]
        aujourd_hui = fields.Date.context_today(self.home(self.alice))
        hier = aujourd_hui - timedelta(days=1)
        mien = [(6, 0, self.alice.partner_id.ids)]
        du_jour = Event.create({"name": "BFW journée", "allday": True, "start_date": aujourd_hui,
                                "stop_date": aujourd_hui, "partner_ids": mien})
        d_hier = Event.create({"name": "BFW hier", "allday": True, "start_date": hier,
                               "stop_date": hier, "partner_ids": mien})
        # Rendre l'essai indépendant de l'heure où il tourne : on place les `stop`
        # comme après 18 h UTC (journée du jour « finie » pour un filtre sur stop)
        # et, pour celle d'hier, comme vue d'un fuseau UTC+13 (stop encore à venir).
        maintenant = fields.Datetime.now()
        self.env.cr.execute("UPDATE calendar_event SET stop = %s WHERE id = %s",
                            (maintenant - timedelta(minutes=1), du_jour.id))
        self.env.cr.execute("UPDATE calendar_event SET stop = %s WHERE id = %s",
                            (maintenant + timedelta(hours=1), d_hier.id))
        Event.invalidate_model(["stop"])
        w = self.widget(self.alice, "widget_agenda")
        ids = [e["id"] for e in w["events"]]
        self.assertIn(du_jour.id, ids, "la journée d'aujourd'hui reste jusqu'au soir")
        self.assertNotIn(d_hier.id, ids, "celle d'hier ne reste pas")
        e = next(e for e in w["events"] if e["id"] == du_jour.id)
        self.assertIn(e["day"], ("Today", "Aujourd'hui"))

    def test_rendez_vous_decline_et_passe(self):
        if self.env.get("calendar.event") is None:
            self.skipTest("calendar absent")
        Event = self.env["calendar.event"]
        maintenant = fields.Datetime.now()
        demain = maintenant + timedelta(days=1)
        decline = Event.create({"name": "BFW déclinée", "start": demain,
                                "stop": demain + timedelta(hours=1),
                                "partner_ids": [(6, 0, self.alice.partner_id.ids)]})
        decline.attendee_ids.filtered(
            lambda a: a.partner_id == self.alice.partner_id).state = "declined"
        passe = Event.create({"name": "BFW passée", "start": maintenant - timedelta(hours=3),
                              "stop": maintenant - timedelta(hours=2),
                              "partner_ids": [(6, 0, self.alice.partner_id.ids)]})
        ids = [e["id"] for e in self.widget(self.alice, "widget_agenda")["events"]]
        self.assertNotIn(decline.id, ids)
        self.assertNotIn(passe.id, ids)

    # ------------------------------------------------------------ pipeline
    def test_pipeline_de_mon_equipe(self):
        if self.env.get("crm.lead") is None:
            self.skipTest("crm absent")
        Team = self.env["crm.team"]
        equipe = Team.create({"name": "BFW ventes"})
        autre = Team.create({"name": "BFW recrutement"})
        self.alice.sale_team_id = equipe
        Stage = self.env["crm.stage"]
        ouverte = Stage.create({"name": "BFW ouverte", "sequence": 1})
        gagnee = Stage.create({"name": "BFW gagnée", "sequence": 2, "is_won": True})
        Lead = self.env["crm.lead"]
        for nom, team, stage, montant in (
                ("o1", equipe, ouverte, 1000), ("o2", equipe, ouverte, 500),
                ("g", equipe, gagnee, 9999), ("x", autre, ouverte, 7777)):
            Lead.create({"name": nom, "type": "opportunity", "team_id": team.id,
                         "stage_id": stage.id, "expected_revenue": montant,
                         "user_id": self.alice.id})
        w = self.widget(self.alice, "widget_pipeline")
        self.assertIn("BFW ventes", w["title"])
        etapes = {s["name"]: s for s in w["stages"]}
        self.assertEqual(etapes["BFW ouverte"]["count"], 2, "ni la gagnée, ni l'autre équipe")
        self.assertNotIn("BFW gagnée", etapes)
        self.assertEqual(w["count"], 2)
        self.assertTrue(w["count_label"].startswith("2"), w["count_label"])
        # Une seule ouverte : au singulier (« 1 ouvertes » se lisait faux).
        Lead.search([("name", "=", "o2"), ("team_id", "=", equipe.id)]).action_set_lost()
        seule = self.widget(self.alice, "widget_pipeline")
        self.assertEqual(seule["count"], 1)
        attendu = "1 ouverte" if (self.alice.lang or "").startswith("fr") else "1 open"
        self.assertEqual(seule["count_label"], attendu)
        # Au dollar près : 1 500, sans décimales.
        chiffres = "".join(c for c in w["total"] if c.isdigit())
        self.assertEqual(chiffres, "1500", w["total"])

    def test_pipeline_sans_equipe_mais_chef_d_equipe(self):
        """Un chef d'équipe qui n'en est pas membre voit son équipe, pas tous les pipelines."""
        if self.env.get("crm.lead") is None:
            self.skipTest("crm absent")
        equipe = self.env["crm.team"].create({"name": "BFW dirigée", "user_id": self.alice.id})
        self.env["crm.team.member"].search([("user_id", "=", self.alice.id)]).unlink()
        self.alice.invalidate_recordset(["sale_team_id"])
        if self.alice.sale_team_id:
            self.skipTest("adhésion d'équipe résiduelle")
        w = self.widget(self.alice, "widget_pipeline")
        self.assertIn("BFW dirigée", w["title"])
        self.assertIn(("team_id", "=", equipe.id), [tuple(x) for x in w["domain"] if isinstance(x, (list, tuple))])

    # ---------------------------------------------- raccourcis et notes
    def menu_visible(self, user):
        visibles = self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()
        menu = self.env["ir.ui.menu"].search(
            [("id", "in", list(visibles)), ("action", "!=", False)], limit=1)
        self.assertTrue(menu)
        return menu

    def test_raccourci_ajoute_puis_retire(self):
        menu = self.menu_visible(self.alice)
        pad = self.home(self.alice).add_home_shortcut(menu.id)[0]
        self.assertEqual([s["menu_id"] for s in pad["shortcuts"]], [menu.id])
        # Deux fois le même : un seul.
        pad = self.home(self.alice).add_home_shortcut(menu.id)[0]
        self.assertEqual(len(pad["shortcuts"]), 1)
        # Bob ne les voit pas, ni ne les retire.
        self.assertEqual(self.widget(self.bob, "widget_pad")["shortcuts"], [])
        sid = pad["shortcuts"][0]["id"]
        self.home(self.bob).remove_home_shortcut(sid)
        self.assertTrue(self.env["bf.home.shortcut"].browse(sid).exists())
        self.assertFalse(self.env["bf.home.shortcut"].with_user(self.bob).search([]))
        pad = self.home(self.alice).remove_home_shortcut(sid)[0]
        self.assertEqual(pad["shortcuts"], [])

    def test_raccourci_devenu_invisible(self):
        """Son menu m'est devenu invisible : il ne s'affiche plus et ne compte plus."""
        cache = self.env.ref("base.menu_administration")
        perdu = self.env["bf.home.shortcut"].sudo().create(
            {"user_id": self.alice.id, "menu_id": cache.id})
        self.assertEqual(self.widget(self.alice, "widget_pad")["shortcuts"], [])
        self.home(self.alice).add_home_shortcut(self.menu_visible(self.alice).id)
        self.assertFalse(perdu.exists(), "purgé à l'ajout suivant")

    def test_raccourci_vers_un_menu_cache_refuse(self):
        visibles = self.env["ir.ui.menu"].with_user(self.alice)._visible_menu_ids()
        cache = self.env.ref("base.menu_administration")
        self.assertNotIn(cache.id, visibles)
        with self.assertRaises(AccessError):
            self.home(self.alice).add_home_shortcut(cache.id)
        with self.assertRaises(AccessError):
            self.home(self.alice).add_home_shortcut("1; drop")

    def test_raccourci_pas_d_ecriture_directe(self):
        menu = self.menu_visible(self.bob)
        with self.assertRaises(AccessError):
            self.env["bf.home.shortcut"].with_user(self.bob).create(
                {"user_id": self.alice.id, "menu_id": menu.id})

    def test_note_creee_dans_le_bloc_notes(self):
        if self.env.get("bf.note") is None:
            self.skipTest("bf_bloc_notes absent")
        pad = self.home(self.alice).add_home_note("Rappeler <Dana>\nlundi")[0]
        self.assertTrue(pad["can_note"])
        note = self.env["bf.note"].search([("user_id", "=", self.alice.id)])
        self.assertEqual(len(note), 1)
        # Son autrice est elle. (Créer en sudo ne changerait rien de visible ici :
        # tout interne a le droit de créer une note, et l'auteur par défaut reste
        # l'usager ; c'est _check_internal qui ferme la porte au portail.)
        self.assertEqual(note.user_id, self.alice)
        self.assertIn("&lt;Dana&gt;", note.body, "le texte est échappé, pas interprété")
        self.assertEqual(note.name, "Rappeler <Dana>", "le titre est du texte, pas du HTML")
        self.assertIn(note.id, [n["id"] for n in pad["notes"]])
        # Bob ne la voit pas sur son accueil.
        self.assertNotIn(note.id, [n["id"] for n in self.widget(self.bob, "widget_pad")["notes"]])
        with self.assertRaises(ValidationError):
            self.home(self.alice).add_home_note("   ")

    def test_portail_sans_widgets_ni_ecriture(self):
        portail = new_test_user(self.env, login="bfw_portail", groups="base.group_portal")
        # _check_internal lui-même : sans lui, get_home_pad rendrait [] (via _safe)
        # au lieu de refuser.
        with self.assertRaises(AccessError):
            self.home(portail).get_home_pad()
        with self.assertRaises(AccessError):
            self.home(portail).add_home_note("x")
        with self.assertRaises(AccessError):
            self.home(portail).add_home_shortcut(1)
        self.assertFalse(self.home(portail)._safe(self.home(portail)._w_pad))
