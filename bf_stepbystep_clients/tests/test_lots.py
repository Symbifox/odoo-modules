"""Les comptes de traitement par lot ne font pas bouger un mandat.

Une passe scriptée avait fermé cinq tâches de cinq mandats en une minute : les
cinq mandats sortaient du drapeau sans que rien n'ait avancé.
"""
from datetime import date, datetime, timedelta

from odoo import SUPERUSER_ID
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestComptesDeLot(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tableau = cls.env["bf.stepbystep.dashboard"]
        groupes = "base.group_user,project.group_project_user"
        cls.lot = new_test_user(cls.env, login="compte_de_lot_progression", groups=groupes)
        cls.humain = new_test_user(cls.env, login="humain_progression", groups=groupes)
        cls.env.company.progression_batch_user_ids = [(6, 0, [cls.lot.id])]
        cls.employe = cls.env["hr.employee"].create({
            "name": "Saisie lot", "user_id": cls.env.user.id,
            "company_id": cls.env.company.id,
        })

    def _mandat(self, nom):
        projet = self.env["project.project"].create({
            "name": nom, "allow_timesheets": True, "progression_stale_days": 3,
            "company_id": self.env.company.id,
        })
        etape = self.env["project.task.type"].create({
            "name": f"Étape 1 de {nom}", "progression_step_number": 1,
            "progression_client_visible": True, "project_ids": [(4, projet.id)],
        })
        tache = self.env["project.task"].create({
            "name": f"Intervention de {nom}", "project_id": projet.id,
            "stage_id": etape.id,
        })
        # Une seconde intervention reste ouverte : un mandat dont tout est fait
        # ne sort jamais en drapeau, quoi qu'il ait bougé.
        self.env["project.task"].create({
            "name": f"Suite de {nom}", "project_id": projet.id, "stage_id": etape.id,
        })
        self.env["account.analytic.line"].create({
            "name": "Travail", "project_id": projet.id,
            "employee_id": self.employe.id, "unit_amount": 1,
            "date": date.today() - timedelta(days=10),
        })
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE project_project SET create_date = now() - interval '60 days'"
            " WHERE id = %s", (projet.id,))
        projet.invalidate_recordset(["create_date"])
        # Créée puis fermée avant le même précommit, une tâche n'aurait aucun
        # suivi : en vrai, ce sont deux transactions.
        self.env.cr.precommit.run()
        return projet, tache

    def _fermer_hier(self, tache, usager):
        tache.with_user(usager).state = "1_done"
        self.env.flush_all()
        self.env.cr.precommit.run()  # le suivi s'écrit au précommit
        suivi = self.env["mail.message"].search([
            ("model", "=", "project.task"), ("res_id", "=", tache.id),
            ("message_type", "=", "notification"),
            ("tracking_value_ids", "!=", False)], order="id desc", limit=1)
        self.assertTrue(suivi, "le changement d'état laisse une trace de suivi")
        self.assertEqual(suivi.author_id, usager.partner_id)
        suivi.sudo().write({"date": datetime.now() - timedelta(days=1)})

    def _carte(self, projet):
        return next(p for p in self.tableau.get_dashboard_data()["projects"]
                    if p["id"] == projet.id)

    def test_une_tache_fermee_par_un_compte_de_lot_ne_compte_pas(self):
        projet, tache = self._mandat("Mandat fermé par lot")
        self._fermer_hier(tache, self.lot)
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 10)
        self.assertTrue(carte["stale_flag"])

    def test_la_meme_fermeture_par_une_personne_compte(self):
        projet, tache = self._mandat("Mandat fermé à la main")
        self._fermer_hier(tache, self.humain)
        carte = self._carte(projet)
        self.assertEqual(carte["last_activity_days"], 1)
        self.assertFalse(carte["stale_flag"])

    def test_odoobot_ne_compte_jamais(self):
        projet, tache = self._mandat("Mandat fermé par OdooBot")
        self._fermer_hier(tache, self.env["res.users"].browse(SUPERUSER_ID))
        self.assertEqual(self._carte(projet)["last_activity_days"], 10)

    def test_un_compte_d_une_autre_societe_compte(self):
        """La liste est celle de la société du mandat."""
        self.assertTrue(self.env.company.id)
        autre = self.env["res.company"].create({"name": "Autre société lot"})
        self.env.company.progression_batch_user_ids = [(5, 0, 0)]
        autre.progression_batch_user_ids = [(6, 0, [self.lot.id])]
        projet, tache = self._mandat("Mandat d'une autre liste")
        self._fermer_hier(tache, self.lot)
        self.assertEqual(self._carte(projet)["last_activity_days"], 1)

    def test_un_mandat_sans_societe_suit_toutes_les_listes(self):
        projet, tache = self._mandat("Mandat sans société")
        projet.company_id = False
        self.assertFalse(tache.company_id)
        self._fermer_hier(tache, self.lot)
        self.assertEqual(self._carte(projet)["last_activity_days"], 10)

    def test_le_message_public_d_un_lot_compte(self):
        projet, tache = self._mandat("Mandat au message du lot")
        message = tache.with_user(self.lot).message_post(
            body="Discutée en rencontre", message_type="comment",
            subtype_xmlid="mail.mt_comment")
        message.sudo().write({"date": datetime.now() - timedelta(days=2)})
        self.assertEqual(self._carte(projet)["last_activity_days"], 2)

    def test_le_courriel_automatique_d_un_lot_compte(self):
        """Le gabarit d'une étape écrit au client : c'est un message au client."""
        projet, tache = self._mandat("Mandat au courriel automatique")
        message = tache.with_user(self.lot).message_post(
            body="Votre dossier avance", message_type="auto_comment",
            subtype_xmlid="mail.mt_note")
        message.sudo().write({"date": datetime.now() - timedelta(days=2)})
        self.assertEqual(self._carte(projet)["last_activity_days"], 2)

    def test_le_reglage_s_ecrit_par_les_parametres(self):
        self.env.company.progression_batch_user_ids = [(5, 0, 0)]
        with Form(self.env["res.config.settings"]) as reglages:
            reglages.progression_batch_user_ids.add(self.lot)
        reglages.save().execute()
        self.assertEqual(self.env.company.progression_batch_user_ids, self.lot)
        # Rouvrir les paramètres ne vide pas la liste.
        self.assertEqual(
            self.env["res.config.settings"].create({}).progression_batch_user_ids,
            self.lot)
