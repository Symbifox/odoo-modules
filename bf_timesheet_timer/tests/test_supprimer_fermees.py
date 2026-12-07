"""« Supprimer les fermées » : jeter sans saisie les timers des tâches fermées.

Fermée = état complété ou annulé, quelle que soit la colonne. Seulement les timers
actifs (en marche ou en pause) de l'usager courant ; un timer arrêté qui attend sa
saisie, les timers des autres et ceux des tâches ouvertes ne bougent pas.
"""
from odoo.tests import TransactionCase, tagged


@tagged("bf_timesheet_timer", "bf_timer", "post_install", "-at_install")
class TestSupprimerFermees(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Timer = cls.env["bf.timer"]
        cls.Line = cls.env["account.analytic.line"]
        cls.user = cls.env["res.users"].create({
            "name": "Usager Closed", "login": "usager_closed", "email": "u.closed@example.com",
        })
        cls.env["hr.employee"].create({"name": "Usager Closed", "user_id": cls.user.id})
        cls.autre = cls.env["res.users"].create({
            "name": "Autre Closed", "login": "autre_closed", "email": "a.closed@example.com",
        })
        cls.env["hr.employee"].create({"name": "Autre Closed", "user_id": cls.autre.id})
        cls.project = cls.env["project.project"].create({
            "name": "Projet Closed", "allow_timesheets": True,
        })
        Task = cls.env["project.task"]
        cls.ouverte = Task.create({"name": "Ouverte", "project_id": cls.project.id})
        cls.complete = Task.create({"name": "Complétée", "project_id": cls.project.id})
        cls.annulee = Task.create({"name": "Annulée", "project_id": cls.project.id})
        cls.attente = Task.create({"name": "En attente", "project_id": cls.project.id})

    def _demarrer(self, task, user=None):
        return self.Timer.with_user(user or self.user).start_timer(task.id)["id"]

    def _fermer(self):
        self.complete.state = "1_done"
        self.annulee.state = "1_canceled"

    def test_supprime_completees_et_annulees_epargne_les_ouvertes(self):
        t_ouv = self._demarrer(self.ouverte)
        t_comp = self._demarrer(self.complete)
        t_ann = self._demarrer(self.annulee)
        self._fermer()
        n = self.Timer.with_user(self.user).discard_closed_task_timers()
        self.assertEqual(n, 2)
        self.assertFalse(self.Timer.browse(t_comp).exists())
        self.assertFalse(self.Timer.browse(t_ann).exists())
        self.assertTrue(self.Timer.browse(t_ouv).exists())

    def test_un_timer_en_pause_est_aussi_supprime(self):
        tid = self._demarrer(self.complete)
        self.Timer.with_user(self.user).pause_timer(tid)
        self.assertTrue(self.Timer.browse(tid).is_paused)
        self._fermer()
        self.assertEqual(self.Timer.with_user(self.user).discard_closed_task_timers(), 1)
        self.assertFalse(self.Timer.browse(tid).exists())

    def test_les_timers_des_autres_ne_bougent_pas(self):
        mien = self._demarrer(self.complete)
        sien = self._demarrer(self.complete, self.autre)
        self._fermer()
        self.assertEqual(self.Timer.with_user(self.user).discard_closed_task_timers(), 1)
        self.assertFalse(self.Timer.browse(mien).exists())
        self.assertTrue(self.Timer.browse(sien).exists())

    def test_un_timer_qui_attend_sa_saisie_ne_bouge_pas(self):
        tid = self._demarrer(self.complete)
        self.Timer.with_user(self.user).stop_timer(tid)
        self.assertFalse(self.Timer.browse(tid).is_active)
        self._fermer()
        self.assertEqual(self.Timer.with_user(self.user).discard_closed_task_timers(), 0)
        self.assertTrue(self.Timer.browse(tid).exists())

    def test_l_etat_compte_pas_la_colonne(self):
        # Une tâche « en attente » n'est pas fermée, même si elle est rangée loin.
        tid = self._demarrer(self.attente)
        self.attente.state = "04_waiting_normal"
        self.assertEqual(self.Timer.with_user(self.user).discard_closed_task_timers(), 0)
        self.assertTrue(self.Timer.browse(tid).exists())

    def test_aucune_saisie_de_temps_n_est_creee(self):
        self._demarrer(self.complete)
        self._demarrer(self.annulee)
        avant = self.Line.search_count([("task_id", "in", (self.complete | self.annulee).ids)])
        self._fermer()
        self.Timer.with_user(self.user).discard_closed_task_timers()
        apres = self.Line.search_count([("task_id", "in", (self.complete | self.annulee).ids)])
        self.assertEqual(avant, apres)

    def test_rien_a_supprimer_rend_zero(self):
        self._demarrer(self.ouverte)
        self.assertEqual(self.Timer.with_user(self.user).discard_closed_task_timers(), 0)

    def test_get_active_timers_dit_si_la_tache_est_fermee(self):
        self._demarrer(self.ouverte)
        self._demarrer(self.complete)
        self._demarrer(self.annulee)
        self._fermer()
        lu = {t["task_id"]: t["is_closed"] for t in self.Timer.with_user(self.user).get_active_timers()}
        self.assertEqual(lu, {self.ouverte.id: False, self.complete.id: True, self.annulee.id: True})
