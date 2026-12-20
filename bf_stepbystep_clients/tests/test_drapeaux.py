"""Seuil sans mouvement par mandat et alarme de fin de fenêtre.

Le tableau avait 7 et 14 jours écrits en dur, et toute note comptait comme un
mouvement : sur une base réelle, les notes de ménage de l'équipe faisaient
« bouger » des mandats immobiles depuis des semaines.
"""
from datetime import date, datetime, timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestDrapeauSansMouvement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tableau = cls.env["bf.stepbystep.dashboard"]
        cls.employe = cls.env["hr.employee"].create({
            "name": "Saisie drapeau", "user_id": cls.env.user.id,
            "company_id": cls.env.company.id,
        })

    def _mandat(self, nom, **valeurs):
        projet = self.env["project.project"].create(dict(
            {"name": nom, "allow_timesheets": True}, **valeurs))
        etape = self.env["project.task.type"].create({
            "name": f"Étape 1 de {nom}", "progression_step_number": 1,
            "progression_client_visible": True, "project_ids": [(4, projet.id)],
        })
        tache = self.env["project.task"].create({
            "name": f"Intervention de {nom}", "project_id": projet.id,
            "stage_id": etape.id,
        })
        self._ouvert_il_y_a(projet, 60)
        return projet, tache

    def _ouvert_il_y_a(self, projet, jours):
        """L'ouverture du mandat compte comme son premier mouvement : un mandat
        d'essai créé aujourd'hui aurait bougé aujourd'hui."""
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE project_project SET create_date = now() - make_interval(days => %s)"
            " WHERE id = %s", (jours, projet.id))
        projet.invalidate_recordset(["create_date"])

    def _temps(self, projet, il_y_a):
        self.env["account.analytic.line"].create({
            "name": "Travail", "project_id": projet.id,
            "employee_id": self.employe.id, "unit_amount": 1,
            "date": date.today() - timedelta(days=il_y_a),
        })

    def _dater(self, message, il_y_a):
        message.sudo().write({"date": datetime.now() - timedelta(days=il_y_a)})

    def _carte(self, projet):
        return next(p for p in self.tableau.get_dashboard_data()["projects"]
                    if p["id"] == projet.id)

    # -- le seuil ---------------------------------------------------------

    def test_seuil_par_defaut_garde_sept_et_quatorze(self):
        projet, _tache = self._mandat("Mandat sept jours")
        self.assertEqual(projet.progression_stale_days, 7)
        for il_y_a, attendu in ((7, "green"), (8, "amber"), (14, "amber"), (15, "red")):
            self.env["account.analytic.line"].search(
                [("project_id", "=", projet.id)]).unlink()
            self._temps(projet, il_y_a)
            carte = self._carte(projet)
            self.assertEqual(carte["activity_status"], attendu, il_y_a)
            self.assertEqual(carte["stale_flag"], attendu != "green", il_y_a)

    def test_seuil_de_trois_jours(self):
        projet, _tache = self._mandat("Mandat trois jours", progression_stale_days=3)
        for il_y_a, attendu in ((3, "green"), (4, "amber"), (6, "amber"), (7, "red")):
            self.env["account.analytic.line"].search(
                [("project_id", "=", projet.id)]).unlink()
            self._temps(projet, il_y_a)
            carte = self._carte(projet)
            self.assertEqual(carte["activity_status"], attendu, il_y_a)
            self.assertEqual(carte["stale_days"], 3)

    def test_seuil_nul_refuse(self):
        projet, _tache = self._mandat("Mandat sans seuil")
        with self.assertRaises(ValidationError):
            projet.progression_stale_days = 0
        with self.assertRaises(ValidationError):
            projet.progression_window_alarm_days = -1

    def test_la_copie_garde_les_reglages_et_oublie_l_alarme(self):
        gabarit, _tache = self._mandat(
            "Gabarit", progression_stale_days=3, progression_window_alarm_days=10)
        gabarit.progression_window_alarm_end = date.today()
        copie = gabarit.copy()
        self.assertEqual(copie.progression_stale_days, 3)
        self.assertEqual(copie.progression_window_alarm_days, 10)
        self.assertFalse(copie.progression_window_alarm_end)

    # -- ce qui compte comme mouvement ----------------------------------

    def test_une_note_interne_ne_compte_pas(self):
        projet, tache = self._mandat("Mandat aux notes", progression_stale_days=3)
        self._temps(projet, 10)
        note = tache.message_post(body="Ménage", message_type="comment",
                                  subtype_xmlid="mail.mt_note")
        self._dater(note, 1)
        note_projet = projet.message_post(body="Ménage du projet", message_type="comment",
                                          subtype_xmlid="mail.mt_note")
        self._dater(note_projet, 1)
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 10)
        self.assertTrue(carte["stale_flag"])

    def test_un_message_envoye_compte(self):
        projet, tache = self._mandat("Mandat au message", progression_stale_days=3)
        self._temps(projet, 10)
        message = tache.message_post(body="Au client", message_type="comment",
                                     subtype_xmlid="mail.mt_comment")
        self._dater(message, 2)
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 2)
        self.assertFalse(carte["stale_flag"])

    def test_un_message_sur_le_projet_compte(self):
        projet, _tache = self._mandat("Mandat au courriel", progression_stale_days=3)
        self._temps(projet, 10)
        courriel = projet.message_post(body="Réponse du client", message_type="email",
                                       subtype_xmlid="mail.mt_comment")
        self._dater(courriel, 1)
        self.assertEqual(self._carte(projet)["last_activity_days"], 1)

    def test_un_courriel_classe_en_note_compte(self):
        projet, tache = self._mandat("Mandat au courriel versé", progression_stale_days=3)
        self._temps(projet, 10)
        courriel = tache.message_post(body="Réponse du client versée", message_type="email",
                                      subtype_xmlid="mail.mt_note")
        self._dater(courriel, 1)
        self.assertEqual(self._carte(projet)["last_activity_days"], 1)

    def test_une_tache_fermee_compte(self):
        projet, tache = self._mandat("Mandat à la tâche", progression_stale_days=3)
        self._temps(projet, 10)
        # Créée puis fermée avant le même précommit, une tâche n'aurait aucun
        # suivi : en vrai, ce sont deux transactions.
        self.env.flush_all()
        self.env.cr.precommit.run()
        # Une personne la ferme : l'usager des essais est OdooBot, dont les
        # gestes ne comptent jamais (comptes de traitement par lot).
        self.env.company.progression_batch_user_ids = [(5, 0, 0)]
        tache.with_user(self.env.ref("base.user_admin")).state = "1_done"
        self.env.flush_all()
        self.env.cr.precommit.run()  # le suivi s'écrit au précommit
        suivi = self.env["mail.message"].search([
            ("model", "=", "project.task"), ("res_id", "=", tache.id),
            ("message_type", "=", "notification"),
            ("tracking_value_ids", "!=", False)], limit=1)
        self.assertTrue(suivi, "le changement d'état laisse une trace de suivi")
        self._dater(suivi, 1)
        self.assertEqual(self._carte(projet)["last_activity_days"], 1)

    def test_un_depot_du_client_compte(self):
        projet, tache = self._mandat("Mandat au dépôt", progression_stale_days=3)
        self._temps(projet, 10)
        piece = self.env["ir.attachment"].create({
            "name": "piece.pdf", "raw": b"%PDF-1.4", "res_model": "project.task",
            "res_id": tache.id,
        })
        self.env["bf.progression.deposit"].sudo().create({
            "project_id": projet.id, "task_id": tache.id, "attachment_id": piece.id,
            "filename": "piece.pdf",
            "deposited_at": fields.Datetime.now() - timedelta(days=1),
        })
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 1)
        self.assertEqual(carte["last_activity_user"], "Client")

    # -- le drapeau de la liste du jour ---------------------------------

    def test_ni_en_pause_ni_termine_dans_la_liste(self):
        immobile, _t1 = self._mandat("Mandat immobile", progression_stale_days=3)
        self._temps(immobile, 5)
        pause = self.env["project.tags"].create({"name": "⏸️ En pause"})
        en_pause, _t2 = self._mandat("Mandat en pause", progression_stale_days=3,
                                     tag_ids=[(4, pause.id)])
        self._temps(en_pause, 5)
        termine, t3 = self._mandat("Mandat terminé", progression_stale_days=3)
        self._temps(termine, 5)
        t3.state = "1_done"
        jamais, _t4 = self._mandat("Mandat jamais bougé", progression_stale_days=3)

        cartes = {m["name"]: m for m in self.tableau._stale_mandates()}
        noms = list(cartes)
        self.assertIn("Mandat immobile", noms)
        self.assertIn("Mandat jamais bougé", noms)
        self.assertEqual(cartes["Mandat jamais bougé"]["last_activity_days"], 60,
                         "sans mouvement, l'ouverture du mandat compte")
        self.assertNotIn("Mandat en pause", noms)
        self.assertNotIn("Mandat terminé", noms)
        self.assertLess(noms.index("Mandat jamais bougé"), noms.index("Mandat immobile"),
                        "le plus longtemps immobile passe en premier")

    def test_hors_des_usagers_des_projets_rien(self):
        immobile, _t = self._mandat("Mandat caché au portail", progression_stale_days=3)
        self._temps(immobile, 5)
        portail = new_test_user(self.env, login="portail_drapeau",
                                groups="base.group_portal")
        self.assertEqual(self.tableau.with_user(portail)._stale_mandates(), [])

    def test_un_mandat_ouvert_hier_n_est_pas_en_drapeau(self):
        projet, _tache = self._mandat("Mandat ouvert hier", progression_stale_days=3)
        self._ouvert_il_y_a(projet, 1)
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 1)
        self.assertFalse(carte["stale_flag"])

    def test_un_mandat_pas_commence_n_est_pas_en_drapeau(self):
        projet, _tache = self._mandat(
            "Mandat à venir", progression_stale_days=3,
            date_start=date.today() + timedelta(days=5))
        carte = self._carte(projet)
        self.assertEqual(carte["activity_status"], "green")
        self.assertFalse(carte["stale_flag"])

    def test_un_suivi_d_echeance_ne_compte_pas(self):
        projet, tache = self._mandat("Mandat aux échéances", progression_stale_days=3)
        self._temps(projet, 10)
        champ = self.env["ir.model.fields"]._get("project.task", "date_deadline")
        suivi = tache._message_log(body="", tracking_value_ids=[(0, 0, {
            "field_id": champ.id, "old_value_datetime": False,
            "new_value_datetime": fields.Datetime.now()})])
        self._dater(suivi, 1)
        self.assertEqual(self._carte(projet)["last_activity_days"], 10)

    def test_un_commentaire_marque_interne_ne_compte_pas(self):
        projet, tache = self._mandat("Mandat au commentaire interne", progression_stale_days=3)
        self._temps(projet, 10)
        message = tache.message_post(body="Entre nous", message_type="comment",
                                     subtype_xmlid="mail.mt_comment")
        message.sudo().write({"is_internal": True})
        self._dater(message, 1)
        self.assertEqual(self._carte(projet)["last_activity_days"], 10)

    def test_rien_a_fournir_compte(self):
        projet, tache = self._mandat("Mandat au rien à fournir", progression_stale_days=3)
        self._temps(projet, 10)
        self.env["bf.progression.waiver"].sudo().create({
            "project_id": projet.id, "task_id": tache.id,
            "document_name": "Données de marché",
            "declared_at": fields.Datetime.now() - timedelta(days=2),
        })
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 2)
        self.assertEqual(carte["last_activity_user"], "Client")

    def test_un_projet_prive_reste_hors_de_la_liste_de_qui_ne_le_suit_pas(self):
        prive, _tache = self._mandat("Mandat privé immobile", progression_stale_days=3,
                                     privacy_visibility="followers")
        self._temps(prive, 5)
        usager = new_test_user(self.env, login="usager_projets_drapeau",
                               groups="base.group_user,project.group_project_user")
        noms = [m["name"] for m in self.tableau.with_user(usager)._stale_mandates()]
        self.assertNotIn("Mandat privé immobile", noms)
        self.assertIn("Mandat privé immobile",
                      [m["name"] for m in self.tableau._stale_mandates()])


@tagged("post_install", "-at_install")
class TestAlarmeDeFin(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gestionnaire = new_test_user(
            cls.env, login="gestionnaire_alarme",
            groups="project.group_project_manager")
        cls.Activite = cls.env["mail.activity"]

    def _mandat(self, nom, fin_dans, **valeurs):
        projet = self.env["project.project"].create(dict({
            "name": nom, "user_id": self.gestionnaire.id,
            "date_start": date.today() - timedelta(days=80),
            "date": date.today() + timedelta(days=fin_dans),
            "progression_window_alarm_days": 10,
        }, **valeurs))
        etape = self.env["project.task.type"].create({
            "name": f"Étape de {nom}", "progression_step_number": 1,
            "progression_client_visible": True, "project_ids": [(4, projet.id)],
        })
        tache = self.env["project.task"].create({
            "name": f"Rapport de {nom}", "project_id": projet.id, "stage_id": etape.id,
        })
        return projet, tache

    def _alarmes(self, projet):
        return self.Activite.search([
            ("res_model", "=", "project.project"), ("res_id", "=", projet.id)])

    def _tourner(self):
        self.env["project.project"]._cron_progression_window_alarm()

    def test_sonne_dix_jours_avant_la_fin_une_seule_fois(self):
        projet, tache = self._mandat("Mandat à dix jours", 10)
        self._tourner()
        alarme = self._alarmes(projet)
        self.assertEqual(len(alarme), 1)
        self.assertEqual(alarme.user_id, self.gestionnaire)
        self.assertEqual(alarme.date_deadline, date.today())
        self.assertIn("10", alarme.summary)
        self.assertIn(tache.name, alarme.note)
        self.assertEqual(projet.progression_window_alarm_end, projet.date)
        self._tourner()
        self.assertEqual(len(self._alarmes(projet)), 1, "une seule fois par fin")

    def test_le_nom_d_une_tache_est_echappe_dans_la_note(self):
        projet, tache = self._mandat("Mandat piégé", 10)
        tache.name = "<img src=x onerror=alert(1)>Rapport"
        self._tourner()
        note = str(self._alarmes(projet).note)
        self.assertNotIn("<img", note)
        self.assertIn("&lt;img", note)

    def test_une_fin_repoussee_sonne_de_nouveau(self):
        projet, _tache = self._mandat("Mandat prolongé", 5)
        self._tourner()
        projet.date = date.today() + timedelta(days=8)
        self._tourner()
        self.assertEqual(len(self._alarmes(projet)), 2)

    def test_pas_avant_la_fenetre(self):
        projet, _tache = self._mandat("Mandat à onze jours", 11)
        self._tourner()
        self.assertFalse(self._alarmes(projet))
        self.assertFalse(projet.progression_window_alarm_end)

    def test_rien_sans_reglage_ni_apres_la_fin(self):
        sans, _t1 = self._mandat("Mandat sans alarme", 3, progression_window_alarm_days=0)
        fini, _t2 = self._mandat("Mandat échu", -1)
        self._tourner()
        self.assertFalse(self._alarmes(sans))
        self.assertFalse(self._alarmes(fini))

    def test_rien_en_pause_ni_cache(self):
        pause = self.env["project.tags"].create({"name": "En pause"})
        en_pause, _t1 = self._mandat("Mandat suspendu", 5, tag_ids=[(4, pause.id)])
        cache, _t2 = self._mandat("Gabarit daté", 5, progression_dashboard_hidden=True)
        self._tourner()
        self.assertFalse(self._alarmes(en_pause))
        self.assertFalse(self._alarmes(cache))

    def test_rien_quand_tout_est_fait(self):
        projet, tache = self._mandat("Mandat bouclé", 5)
        tache.state = "1_done"
        self._tourner()
        self.assertFalse(self._alarmes(projet))
        self.assertEqual(projet.progression_window_alarm_end, projet.date,
                         "rien à presser : la fin est consignée")

    def test_sans_gestionnaire_on_attend(self):
        projet, _tache = self._mandat("Mandat orphelin", 5, user_id=False)
        self._tourner()
        self.assertFalse(self._alarmes(projet))
        self.assertFalse(projet.progression_window_alarm_end)
        projet.user_id = self.gestionnaire
        self._tourner()
        self.assertEqual(len(self._alarmes(projet)), 1)
