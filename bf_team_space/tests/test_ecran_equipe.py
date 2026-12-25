from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.bf_team_space.tests.test_canaux_equipe import CanauxEquipeCommun
from odoo.addons.mail.tools.discuss import Store


@tagged("post_install", "-at_install", "bf_team_space")
class TestEcranEquipe(CanauxEquipeCommun):
    """L'écran d'équipe, sur les fixtures des canaux d'équipe."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Un sous-département : le canal du parent compte ses gens.
        cls.sous = cls.env["hr.department"].create({
            "name": "Finition essai", "parent_id": cls.dep.id, "company_id": cls.societe.id})
        cls.ed = cls.env["hr.employee"].create({
            "name": "Essai d", "user_id": cls.d.id, "department_id": cls.sous.id,
            "company_id": cls.societe.id})
        # Responsable a, abonné b : le seuil d'essai (2) donne son canal au projet.
        cls.projet = cls.env["project.project"].create({
            "name": "Comptoir essai", "privacy_visibility": "employees", "user_id": cls.a.id})
        cls.projet.message_subscribe(partner_ids=cls.b.partner_id.ids)
        cls._valider()
        cls.canal_dep = cls.Canal.sudo().search([("bf_department_id", "=", cls.dep.id)])
        cls.canal_prj = cls.Canal.sudo().search([("bf_project_id", "=", cls.projet.id)])

    def _espace(self, canal, usager):
        """`bf_espace` tel que `_to_store` le pousse, calculé pour `usager`."""
        res = Store(canal.with_user(usager)).get_result()
        lignes = [x for x in res.get("discuss.channel", []) if x.get("id") == canal.id]
        return lignes[0].get("bf_espace") if lignes else None

    def test_ecran_le_canal_d_equipe_annonce_ses_boutons(self):
        espace = self._espace(self.canal_dep, self.a)
        self.assertEqual(espace["source"], "department")
        self.assertTrue(espace["taches"])
        self.assertEqual(espace["babillard"], "bf.babillard.post" in self.env)

    def test_ecran_l_annonce_est_la_meme_pour_tous_les_membres(self):
        """`_to_store` part chez tous les membres tel que calculé pour un seul :
        rien de propre à la personne ne doit y entrer."""
        self.assertEqual(self._espace(self.canal_dep, self.a), self._espace(self.canal_dep, self.c))

    def test_ecran_un_canal_ordinaire_et_un_fil_n_ont_pas_de_boutons(self):
        ordinaire = self.Canal.with_user(self.a).create({"name": "Ouvert essai", "channel_type": "channel"})
        self.assertIsNone(self._espace(ordinaire, self.a))
        fil = self.canal_dep.with_user(self.a)._create_sub_channel(name="Fil essai")
        self.assertIsNone(self._espace(fil, self.a))
        with self.assertRaises(UserError):
            fil.with_user(self.a).bf_espace_nombre_taches()

    def _tache(self, nom, **vals):
        return self.env["project.task"].sudo().create({"name": nom, **vals})

    def test_ecran_les_taches_ouvertes_du_projet(self):
        canal = self.canal_prj
        self.assertTrue(canal)
        self._tache("Ouverte", project_id=self.projet.id, user_ids=[Command.set(self.a.ids)])
        self._tache("Fermée", project_id=self.projet.id, state="1_done")
        self._tache("Ailleurs", project_id=self.env["project.project"].sudo().create(
            {"name": "Autre essai"}).id)
        self.assertEqual(canal.with_user(self.a).bf_espace_nombre_taches(), 1)
        action = canal.with_user(self.a).bf_espace_action_taches()
        self.assertEqual(
            self.env["project.task"].with_user(self.a).search(action["domain"]).mapped("name"),
            ["Ouverte"])
        self.assertEqual(action["context"].get("default_project_id"), self.projet.id)
        liste = self.env.ref("bf_team_space.view_task_list_equipe").id
        self.assertEqual(action["views"][0], (liste, "list"),
                         "un projet SANS étapes : la liste, pas un tableau d'une colonne repliée")
        self.projet.sudo().type_ids = [Command.create({"name": "À faire essai"})]
        action = canal.with_user(self.a).bf_espace_action_taches()
        self.assertEqual(action["views"][0], (False, "kanban"), "un projet à étapes : son tableau")
        self.assertNotIn("id", action, "une action neuve : pas les favoris d'une autre")

    def test_ecran_les_taches_du_departement_comptent_ses_sous_departements(self):
        autre = self.env["project.project"].sudo().create({"name": "Chantier essai"})
        self._tache("De a", project_id=autre.id, user_ids=[Command.set(self.a.ids)])
        self._tache("De d (sous-département)", project_id=autre.id, user_ids=[Command.set(self.d.ids)])
        self._tache("Personnelle de a", user_ids=[Command.set(self.a.ids)])
        self._tache("Hors équipe", project_id=autre.id)
        self._tache("De c (gestionnaire, rangé ailleurs)", project_id=autre.id,
                    user_ids=[Command.set(self.c.ids)])
        action = self.canal_dep.with_user(self.a).bf_espace_action_taches()
        noms = set(self.env["project.task"].sudo().search(action["domain"]).mapped("name"))
        self.assertEqual(noms, {"De a", "De d (sous-département)", "De c (gestionnaire, rangé ailleurs)"},
                         "les mêmes gens que le canal, gestionnaire compris")
        self.assertEqual(action["views"][0],
                         (self.env.ref("bf_team_space.view_task_list_equipe").id, "list"),
                         "plusieurs projets : la liste groupée par projet, groupes ouverts")

    def test_ecran_un_non_membre_ne_compte_rien(self):
        with self.assertRaises(AccessError):
            self.canal_dep.with_user(self.portail).bf_espace_nombre_taches()
        etranger = self.usager("e")
        with self.assertRaises(AccessError):
            self.canal_dep.with_user(etranger).bf_espace_nombre_taches()
        with self.assertRaises(AccessError):
            self.canal_dep.with_user(etranger).bf_espace_action_taches()

    def test_ecran_le_babillard_de_l_equipe(self):
        if "bf.babillard.post" not in self.env:
            self.skipTest("bf_babillard absent")
        Post = self.env["bf.babillard.post"].sudo()

        def publier(titre, deps):
            post = Post.create({"name": titre, "audience": "departements",
                                "department_ids": [Command.set(deps.ids)]})
            post.action_publier()
            return post

        publier("Au parent", self.dep)
        publier("Au sous-département", self.sous)
        ailleurs = self.env["hr.department"].create({"name": "Ailleurs essai"})
        publier("Ailleurs", ailleurs)
        action = self.canal_dep.with_user(self.a).bf_espace_action_babillard()
        noms = set(self.env["bf.babillard.post"].with_user(self.a).search(action["domain"]).mapped("name"))
        self.assertEqual(noms, {"Au parent"},
                         "a est au parent : ni le sous-département ni ailleurs")
        # Le seuil d'essai est de 2 : un second employé au sous-département lui donne son canal.
        f = self.usager("f")
        self.env["hr.employee"].create({"name": "Essai f", "user_id": f.id,
                                        "department_id": self.sous.id, "company_id": self.societe.id})
        self._valider()
        canal_sous = self.Canal.sudo().search([("bf_department_id", "=", self.sous.id)])
        self.assertTrue(canal_sous)
        action = canal_sous.with_user(self.d).bf_espace_action_babillard()
        noms = set(self.env["bf.babillard.post"].with_user(self.d).search(action["domain"]).mapped("name"))
        self.assertEqual(noms, {"Au parent", "Au sous-département"})

    def test_ecran_un_canal_de_projet_n_a_pas_de_babillard(self):
        canal = self.canal_prj
        self.assertTrue(canal)
        self.assertFalse(self._espace(canal, self.a)["babillard"])
        with self.assertRaisesRegex(UserError, "Only a department channel|Seul un canal de département"):
            canal.with_user(self.a).bf_espace_action_babillard()

    def test_ecran_un_canal_archive_ne_sert_plus(self):
        self.canal_dep.sudo().active = False
        with self.assertRaises(UserError):
            self.canal_dep.with_user(self.a).bf_espace_nombre_taches()
