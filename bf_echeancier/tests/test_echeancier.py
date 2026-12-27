"""L'échéancier projette ce que les deux modules créeront, ni plus ni moins.

Chaque essai fixe « aujourd'hui » par le contexte de date du moteur plutôt que
par l'horloge : une projection dépend du jour de la semaine, et un essai qui
passe le lundi et échoue le dimanche ne dit rien.
"""

from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

# Un mercredi : la semaine commence le lundi 21.
AUJOURDHUI = date(2026, 9, 23)


@tagged("post_install", "-at_install")
class TestEcheancier(TransactionCase):

    def setUp(self):
        super().setUp()
        # The scenarios are dated around AUJOURDHUI, and Odoo refuses a
        # recurrence whose end date is already past: the whole test lives on
        # that day, or the fixtures expire with the calendar.
        demain = patch.object(fields.Date, "today", return_value=AUJOURDHUI)
        demain.start()
        self.addCleanup(demain.stop)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="America/Toronto"))
        cls.Ech = cls.env["bf.echeancier"]
        cls.projet = cls.env["project.project"].create({"name": "Admin (essai)"})
        cls.projet_perso = cls.env["project.project"].create({
            "name": "To-dos (essai)", "bf_echeancier_perso": True,
        })

    def _agenda(self, weeks=4):
        with patch.object(fields.Date, "context_today", return_value=AUJOURDHUI):
            return self.Ech.get_agenda(weeks)

    def _routine(self, nom, echeance, unite="week", intervalle=1, projet=None, **extra):
        vals = {
            "name": nom,
            "project_id": projet.id if projet else False,
            "recurring_task": True,
            "repeat_interval": intervalle,
            "repeat_unit": unite,
            "repeat_type": "forever",
            "date_deadline": echeance,
            "user_ids": [(6, 0, [self.env.uid])],
        }
        vals.update(extra)
        return self.env["project.task"].create(vals)

    def _occurrences(self, agenda, res_id, model="project.task"):
        items = agenda["en_retard"] + [i for s in agenda["semaines"] for i in s["items"]]
        return sorted((i for i in items if i["res_id"] == res_id and i["res_model"] == model),
                      key=lambda i: i["date"])

    # -------------------------------------------------------- routines
    def test_hebdomadaire_projetee_semaine_par_semaine(self):
        t = self._routine("Hebdo", datetime(2026, 9, 25, 12), projet=self.projet)
        occ = self._occurrences(self._agenda(4), t.id)
        self.assertEqual([o["date"] for o in occ],
                         ["2026-09-25", "2026-10-02", "2026-10-09", "2026-10-16"])
        self.assertFalse(occ[0]["projetee"], "la première existe en base")
        self.assertTrue(all(o["projetee"] for o in occ[1:]))

    def test_horizon_borne_au_dimanche_de_la_derniere_semaine(self):
        agenda = self._agenda(4)
        self.assertEqual(agenda["semaines"][0]["debut"], "2026-09-21")
        self.assertEqual(agenda["semaines"][-1]["fin"], "2026-10-18")
        self.assertEqual(len(agenda["semaines"]), 4)

    def test_routine_en_retard_repart_de_son_echeance(self):
        """Odoo crée la suivante à ÉCHÉANCE + intervalle : une hebdo en retard de
        dix jours a encore une occurrence dans trois jours, pas dans sept."""
        t = self._routine("En retard", datetime(2026, 9, 13, 12), projet=self.projet)
        occ = self._occurrences(self._agenda(4), t.id)
        self.assertTrue(occ[0]["en_retard"])
        self.assertEqual(occ[0]["jours_retard"], 10)
        # 13 + 7 = 20 est passé : pas affichée. 27 est à venir.
        self.assertEqual([o["date"] for o in occ[1:]],
                         ["2026-09-27", "2026-10-04", "2026-10-11", "2026-10-18"])

    def test_mensuelle_glisse_comme_odoo(self):
        """Odoo avance de proche en proche : un 31 devient un 30 et le reste.
        La projection montre le jour qu'Odoo créera, pas le jour « idéal »."""
        # 31/07 → 31/08 → 30/09 → 30/10. Un calcul « départ + k × mois » depuis
        # le 31/08 donnerait le 31/10, un jour qu'Odoo ne créera pas. Le 31/08
        # est passé le 1er septembre : seules 30/09 et 30/10 s'affichent.
        t = self._routine("Fin de mois", datetime(2026, 7, 31, 12), unite="month",
                          projet=self.projet)
        with patch.object(fields.Date, "context_today", return_value=date(2026, 9, 1)):
            agenda = self.Ech.get_agenda(12)
        dates = [o["date"] for o in self._occurrences(agenda, t.id)]
        self.assertEqual(dates, ["2026-07-31", "2026-09-30", "2026-10-30"])

    def test_repetition_bornee_par_sa_date_de_fin(self):
        t = self._routine("Bornée", datetime(2026, 9, 24, 12), projet=self.projet,
                          repeat_type="until", repeat_until=date(2026, 10, 5))
        dates = [o["date"] for o in self._occurrences(self._agenda(4), t.id)]
        self.assertEqual(dates, ["2026-09-24", "2026-10-01"])

    def test_la_plus_recente_porte_la_suite_meme_reportee(self):
        """Odoo crée la suite depuis l'occurrence au plus grand ID, et seulement
        quand on ferme CELLE-LÀ. Une ancienne occurrence reportée plus loin ne
        porte rien, même si son échéance est la plus tardive."""
        ancienne = self._routine("Double", datetime(2026, 10, 15, 12), projet=self.projet)
        recente = ancienne.copy({"date_deadline": datetime(2026, 10, 1, 12),
                                 "recurrence_id": ancienne.recurrence_id.id})
        self.assertGreater(recente.id, ancienne.id)
        agenda = self._agenda(4)
        a = [o["date"] for o in self._occurrences(agenda, ancienne.id)]
        b = [o["date"] for o in self._occurrences(agenda, recente.id)]
        self.assertEqual(a, ["2026-10-15"], "l'ancienne ne s'affiche qu'une fois")
        self.assertEqual(b, ["2026-10-01", "2026-10-08", "2026-10-15"])

    def test_derniere_fermee_rien_n_est_projete(self):
        """La dernière occurrence fermée, une plus ancienne encore ouverte :
        fermer l'ancienne ne crée rien, l'écran ne doit rien projeter."""
        ancienne = self._routine("Vieille", datetime(2026, 9, 24, 12), projet=self.projet)
        recente = ancienne.copy({"date_deadline": datetime(2026, 10, 1, 12),
                                 "recurrence_id": ancienne.recurrence_id.id})
        recente.recurrence_id.write({"repeat_type": "until",
                                     "repeat_until": date(2026, 10, 2)})
        recente.state = "1_done"      # dernière de la série : ne crée plus rien
        self.assertFalse(self.env["project.task"].search_count([
            ("recurrence_id", "=", ancienne.recurrence_id.id),
            ("id", "not in", (ancienne | recente).ids)]))
        dates = [o["date"] for o in self._occurrences(self._agenda(4), ancienne.id)]
        self.assertEqual(dates, ["2026-09-24"])

    def test_mensuelle_du_soir_calculee_en_utc_comme_odoo(self):
        """« 30 sept. 21 h » à Montréal = 1er oct. 01 h UTC. Odoo ajoute le mois
        en UTC : 1er nov. 01 h UTC = 31 oct. 21 h. Un calcul à la date locale
        afficherait le 30."""
        t = self._routine("Soir mensuel", datetime(2026, 10, 1, 1), unite="month",
                          projet=self.projet)
        dates = [o["date"] for o in self._occurrences(self._agenda(8), t.id)]
        self.assertEqual(dates, ["2026-09-30", "2026-10-31"])

    def test_interne_sans_groupe_projet_voit_ses_routines(self):
        """Il lit ses tâches, pas `project.task.recurrence` : la source ne doit
        pas disparaître pour autant."""
        interne = self.env["res.users"].create({
            "name": "Interne nu (essai)", "login": "interne-nu-ech",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        t = self._routine("À lui", datetime(2026, 9, 24, 12),
                          user_ids=[(6, 0, [interne.id])])
        with patch.object(fields.Date, "context_today", return_value=AUJOURDHUI):
            agenda = self.Ech.with_user(interne).get_agenda(4)
        self.assertTrue(agenda["sources"]["routine"])
        self.assertEqual([o["date"] for o in self._occurrences(agenda, t.id)],
                         ["2026-09-24", "2026-10-01", "2026-10-08", "2026-10-15"])

    def test_echeance_lue_dans_le_fuseau_du_lecteur(self):
        """Échéance stockée à 02 h UTC le 25 = le 24 au soir à Montréal."""
        t = self._routine("Soir", datetime(2026, 9, 25, 2), projet=self.projet)
        self.assertEqual(self._occurrences(self._agenda(4), t.id)[0]["date"], "2026-09-24")

    def test_fermee_ou_sans_recurrence_absente(self):
        fermee = self._routine("Fermée", datetime(2026, 9, 24, 12), projet=self.projet)
        fermee.state = "1_done"
        simple = self.env["project.task"].create({
            "name": "Pas récurrente", "project_id": self.projet.id,
            "date_deadline": datetime(2026, 9, 24, 12),
        })
        suivante = self.env["project.task"].search([
            ("recurrence_id", "=", fermee.recurrence_id.id), ("id", "!=", fermee.id)])
        self.assertEqual(len(suivante), 1, "fermer une récurrente crée la suivante")
        agenda = self._agenda(4)
        self.assertFalse(self._occurrences(agenda, fermee.id))
        self.assertFalse(self._occurrences(agenda, simple.id))
        # La suivante (01/10) porte la série.
        self.assertEqual([o["date"] for o in self._occurrences(agenda, suivante.id)],
                         ["2026-10-01", "2026-10-08", "2026-10-15"])

    # ---------------------------------------------------- travail / perso
    def test_perso_sans_projet_ou_projet_marque(self):
        sans = self._routine("Sans projet", datetime(2026, 9, 24, 12))
        marque = self._routine("Projet perso", datetime(2026, 9, 24, 12), projet=self.projet_perso)
        travail = self._routine("Travail", datetime(2026, 9, 24, 12), projet=self.projet)
        agenda = self._agenda(4)
        self.assertTrue(self._occurrences(agenda, sans.id)[0]["perso"])
        self.assertTrue(self._occurrences(agenda, marque.id)[0]["perso"])
        self.assertFalse(self._occurrences(agenda, travail.id)[0]["perso"])

    def test_les_miennes(self):
        autre = self.env["res.users"].create({"name": "Autre (essai)", "login": "autre-ech"})
        a_moi = self._routine("À moi", datetime(2026, 9, 24, 12), projet=self.projet)
        pas_moi = self._routine("Pas à moi", datetime(2026, 9, 24, 12), projet=self.projet,
                                user_ids=[(6, 0, [autre.id])])
        agenda = self._agenda(4)
        self.assertTrue(self._occurrences(agenda, a_moi.id)[0]["moi"])
        self.assertFalse(self._occurrences(agenda, pas_moi.id)[0]["moi"])

    # ------------------------------------------------------------ accueil
    def test_resume_de_l_accueil(self):
        self._routine("Quotidienne", datetime(2026, 9, 23, 12), unite="day", projet=self.projet)
        with patch.object(fields.Date, "context_today", return_value=AUJOURDHUI):
            resume = self.Ech.get_resume(days=7)
        # Du 23 au 29 inclus : sept occurrences d'une quotidienne.
        self.assertGreaterEqual(resume["prochains"], 7)
        self.assertTrue(resume["semaine_chargee"])

    def test_la_bande_de_l_accueil_mene_a_l_ecran(self):
        self._routine("Pour l'accueil", datetime.combine(
            fields.Date.today() + timedelta(days=1), datetime.min.time()).replace(hour=12),
            projet=self.projet)
        bandes = self.env["bf.home"].get_home_data()["bands"]
        bande = next((b for b in bandes if b["key"] == "next"), None)
        self.assertTrue(bande, "la bande « Ce qui s'en vient » manque")
        self.assertIs(bande, bandes[-1], "elle vient en dernier")
        self.assertEqual(bande["rows"][0]["action"], "bf_echeancier.action_echeancier")
        self.assertTrue(self.env.ref("bf_echeancier.action_echeancier"))

    def test_horizon_hors_liste_ramene_au_defaut(self):
        self.assertEqual(self._agenda(1000)["horizon"], 8)


@tagged("post_install", "-at_install")
class TestEcheancierHebergement(TransactionCase):
    """La maintenance repart du jour où elle est FAITE, pas de son échéance."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "hosting.maintenance.schedule" not in cls.env:
            cls.skipTest(cls, "hosting_management absent")
        cls.Ech = cls.env["bf.echeancier"]
        partner = cls.env["res.partner"].create({"name": "Client éch. (essai)"})
        software = cls.env["hosting.software"].create({
            "name": "Logiciel éch. (essai)", "code": "ECH01", "software_type": "self_hosted",
        })
        cls.service = cls.env["hosting.service"].create({
            "name": "Service éch. (essai)", "partner_id": partner.id,
            "software_id": software.id, "state": "active",
        })

    def _planif(self, derniere, frequence="weekly"):
        s = self.env["hosting.maintenance.schedule"].create({
            "name": "Vérif (essai)", "service_id": self.service.id,
            "maintenance_type": "backup_verify", "frequency": frequence,
            "last_performed": derniere,
        })
        self.env.flush_all()
        return s

    def _agenda(self, weeks=4):
        with patch.object(fields.Date, "context_today", return_value=AUJOURDHUI):
            return self.Ech.get_agenda(weeks)

    def _occ(self, agenda, s):
        items = agenda["en_retard"] + [i for w in agenda["semaines"] for i in w["items"]]
        return sorted((i for i in items if i["res_model"] == s._name and i["res_id"] == s.id),
                      key=lambda i: i["date"])

    def test_a_venir_projetee_depuis_next_due(self):
        s = self._planif(date(2026, 9, 18))           # next_due = 25
        dates = [o["date"] for o in self._occ(self._agenda(4), s)]
        self.assertEqual(dates, ["2026-09-25", "2026-10-02", "2026-10-09", "2026-10-16"])

    def test_en_retard_repart_d_aujourdhui(self):
        s = self._planif(date(2026, 9, 1))            # next_due = 8, en retard
        occ = self._occ(self._agenda(4), s)
        self.assertTrue(occ[0]["en_retard"])
        self.assertEqual(occ[0]["date"], "2026-09-08")
        # Faite aujourd'hui (23), elle revient le 30, puis le 7.
        self.assertEqual([o["date"] for o in occ[1:]], ["2026-09-30", "2026-10-07", "2026-10-14"])

    def test_mensuelle_d_hebergement_glisse_comme_le_module(self):
        """`next_due = last_performed + fréquence`, de proche en proche : le 31
        août mène au 30 septembre, puis au 30 octobre."""
        s = self._planif(date(2026, 7, 31), frequence="monthly")   # next_due = 31/08
        with patch.object(fields.Date, "context_today", return_value=date(2026, 8, 31)):
            agenda = self.Ech.get_agenda(12)
        self.assertEqual([o["date"] for o in self._occ(agenda, s)],
                         ["2026-08-31", "2026-09-30", "2026-10-30"])

    def test_service_hors_service_absent(self):
        s = self._planif(date(2026, 9, 18))
        self.service.state = "suspended"
        self.env.flush_all()
        self.assertFalse(self._occ(self._agenda(4), s))

    def test_sans_droit_de_lecture_la_source_se_tait(self):
        """Un utilisateur sans droits d'hébergement voit ses routines, et rien
        d'autre : la source absente ne lève pas, elle disparaît."""
        self._planif(date(2026, 9, 18))
        interne = self.env["res.users"].create({
            "name": "Interne (essai)", "login": "interne-ech",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("project.group_project_user").id])],
        })
        # Un refus d'accès est attendu : il ne doit pas remplir le journal
        # d'erreurs à chaque ouverture de l'écran par un non-technicien.
        with patch.object(fields.Date, "context_today", return_value=AUJOURDHUI), \
                self.assertNoLogs("odoo.addons.bf_echeancier", level="ERROR"):
            agenda = self.Ech.with_user(interne).get_agenda(4)
        self.assertFalse(agenda["sources"]["hebergement"])
        self.assertTrue(agenda["sources"]["routine"])


@tagged("post_install", "-at_install")
class TestEcheancierMenu(TransactionCase):
    """Pas de tuile d'application : un menu dans Projet."""

    def test_dans_projet_et_pas_a_la_racine(self):
        menu = self.env.ref("bf_echeancier.menu_echeancier_projet")
        self.assertEqual(menu.parent_id, self.env.ref("project.menu_main_pm"))
        self.assertEqual(menu.action, self.env.ref("bf_echeancier.action_echeancier"))
        racines = self.env["ir.ui.menu"].search([("parent_id", "=", False)])
        self.assertFalse(racines.filtered(
            lambda m: m.action == self.env.ref("bf_echeancier.action_echeancier")),
            "une tuile d'application à part existe encore")
        self.assertFalse(self.env.ref("bf_echeancier.menu_echeancier_root",
                                      raise_if_not_found=False))
