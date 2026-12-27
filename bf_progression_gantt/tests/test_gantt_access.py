"""Le Gantt ne montre que ce que l'appelant peut lire (18.0.1.0.4).

Jusqu'en 18.0.1.0.3, `get_portfolio` et `get_project_gantt` lisaient en SQL
brut sans garde : tout usager connecté listait les projets actifs et leurs
clients, et lisait les tâches, les heures et les assignés de n'importe quel
projet par son identifiant. Les refus sont écrits d'abord, sur une base qui
PORTE des projets et des tâches.
"""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestGanttAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        client = cls.env["res.partner"].create({"name": "Client essai inc."})
        cls.ouvert = cls.env["project.project"].create({
            "name": "Mandat ouvert essai", "partner_id": client.id,
            "privacy_visibility": "employees"})
        cls.ferme = cls.env["project.project"].create({
            "name": "Mandat fermé essai", "partner_id": client.id,
            "privacy_visibility": "followers"})
        for projet in (cls.ouvert, cls.ferme):
            cls.env["project.task"].create({
                "name": "Tâche de %s" % projet.name, "project_id": projet.id})
        cls.Gantt = cls.env["bf.progression.gantt"]

    def _user(self, login, *groups):
        return self.env["res.users"].create({
            "name": login, "login": login,
            "groups_id": [(6, 0, [self.env.ref(g).id for g in groups])],
        })

    def test_employe_suit_les_regles_d_odoo(self):
        """Un employé lit les projets ouverts à tous les employés, comme dans
        l'application Projets ; un projet réservé à ses abonnés lui est fermé."""
        user = self._user("essai.employe", "base.group_user")
        Gantt = self.Gantt.with_user(user)
        ids = [p["id"] for p in Gantt.get_portfolio()]
        self.assertNotIn(self.ferme.id, ids)
        with self.assertRaises(AccessError):
            Gantt.get_project_gantt(self.ferme.id)

    def test_projet_ferme_absent_de_la_liste_et_refuse(self):
        user = self._user("essai.projet", "base.group_user", "project.group_project_user")
        Gantt = self.Gantt.with_user(user)
        ids = [p["id"] for p in Gantt.get_portfolio()]
        self.assertIn(self.ouvert.id, ids)
        self.assertNotIn(self.ferme.id, ids)
        with self.assertRaises(AccessError):
            Gantt.get_project_gantt(self.ferme.id)

    def test_portail_ne_lit_pas_un_projet_qui_ne_lui_est_pas_partage(self):
        user = self._user("essai.portail", "base.group_portal")
        Gantt = self.Gantt.with_user(user)
        self.assertNotIn(self.ouvert.id, [p["id"] for p in Gantt.get_portfolio()])
        with self.assertRaises(AccessError):
            Gantt.get_project_gantt(self.ouvert.id)

    def test_usager_projet_lit_le_projet_ouvert(self):
        user = self._user("essai.lecteur", "base.group_user", "project.group_project_user")
        donnees = self.Gantt.with_user(user).get_project_gantt(self.ouvert.id)
        self.assertEqual(donnees["project"]["id"], self.ouvert.id)
        self.assertEqual([t["name"] for t in donnees["tasks"]],
                         ["Tâche de Mandat ouvert essai"])

    def test_tache_cachee_d_un_projet_lisible_ne_sort_pas(self):
        """Le projet se lit, pas forcément chacune de ses tâches : une tâche
        que les règles cachent à l'appelant ne doit pas sortir du Gantt."""
        user = self._user("essai.cachee", "base.group_user", "project.group_project_user")
        cachee = self.env["project.task"].create({
            "name": "Tâche cachée essai", "project_id": self.ouvert.id})
        regle = self.env["ir.rule"].create({
            "name": "essai : cacher une tâche",
            "model_id": self.env.ref("project.model_project_task").id,
            # Globale (sans groupe) : elle s'ajoute en ET aux règles du
            # module Projet, là où une règle de groupe s'y ajouterait en OU.
            "domain_force": "[('id', '!=', %d)]" % cachee.id,
        })
        self.assertTrue(regle)
        donnees = self.Gantt.with_user(user).get_project_gantt(self.ouvert.id)
        noms = [t["name"] for t in donnees["tasks"]]
        self.assertNotIn("Tâche cachée essai", noms)
        self.assertIn("Tâche de Mandat ouvert essai", noms)
