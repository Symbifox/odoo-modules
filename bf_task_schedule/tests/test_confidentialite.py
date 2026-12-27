# -*- coding: utf-8 -*-
"""Essais de confidentialité (1.0.2).

La relecture adverse du 2026-10-10 a prouvé au banc qu'un interne sans droits
particuliers obtenait le NOM et l'échéance d'une tâche qu'il ne peut pas lire :
il crée sa propre tâche, lui donne une échéance passée, la lie à la tâche cachée
par `depend_on_ids`, et relit « Tension due à ». Odoo accepte le lien et rend le
nom d'un many2one en superutilisateur. Scripts d'origine : rev7/a2.py, a5.py,
a9.py.

🔴 Chaque attaque a son TÉMOIN : le même geste, sur une tâche lisible, doit
aboutir. Un essai qui ne vérifie que le refus passerait aussi si le module
refusait tout.
"""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

PASSE = "2026-10-10 20:00:00"
PLUS_TARD = "2026-10-20 20:00:00"


@tagged("post_install", "-at_install")
class TestConfidentialite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        interne = cls.env.ref("base.group_user")
        projet_user = cls.env.ref("project.group_project_user")
        cls.proprio = Users.create({
            "name": "Conf : propriétaire", "login": "conf.proprio",
            "groups_id": [Command.set([interne.id, projet_user.id])]})
        cls.membre = Users.create({
            "name": "Conf : membre", "login": "conf.membre",
            "groups_id": [Command.set([interne.id, projet_user.id])]})
        # a5 et a9 : un interne SANS droits Projet (Odoo À faire lui donne la
        # création de tâches privées).
        cls.interne = Users.create({
            "name": "Conf : interne", "login": "conf.interne",
            "groups_id": [Command.set([interne.id])]})
        cls.gestionnaire = Users.create({
            "name": "Conf : gestionnaire", "login": "conf.gestionnaire",
            "groups_id": [Command.set([interne.id,
                                       cls.env.ref("project.group_project_manager").id])]})
        cls.admin = Users.create({
            "name": "Conf : administrateur", "login": "conf.admin",
            "groups_id": [Command.set([interne.id, projet_user.id,
                                       cls.env.ref("base.group_system").id])]})
        Projet = cls.env["project.project"]
        cls.rh = Projet.create({"name": "Conf : RH confidentiel",
                                "privacy_visibility": "followers",
                                "allow_task_dependencies": True})
        cls.commun = Projet.create({"name": "Conf : projet commun",
                                    "privacy_visibility": "employees",
                                    "allow_task_dependencies": True})
        cls.secret_rh = cls._creer("SECRET-RH congédiement", project_id=cls.rh.id,
                                   date_deadline=PLUS_TARD)
        cls.secret_prive = cls._creer("SECRET-PRIVE salaire", project_id=False,
                                      user_ids=[Command.set(cls.proprio.ids)],
                                      date_deadline=PLUS_TARD)
        cls.lisible = cls._creer("LISIBLE commun", project_id=cls.commun.id,
                                 date_deadline=PLUS_TARD)

    @classmethod
    def _creer(cls, nom, env=None, **vals):
        env = env or cls.env
        valeurs = {"name": nom}
        if "time_of_day_id" in env["project.task"]._fields:
            valeurs["time_of_day_id"] = False   # voir test_propagation._tache
        valeurs.update(vals)
        return env["project.task"].create(valeurs)

    def _sonde(self, user, projet=False, **vals):
        """La tâche de l'attaquant : à lui, échéance passée."""
        valeurs = {"project_id": projet.id if projet else False,
                   "user_ids": [Command.set(user.ids)], "date_deadline": PASSE}
        valeurs.update(vals)
        return self._creer("sonde", env=self.env(user=user), **valeurs)

    def _lit(self, user, tache):
        return bool(self.env["project.task"].with_user(user).search([("id", "=", tache.id)]))

    def test_00_preconditions(self):
        """Sans ces faits, aucun refus plus bas ne prouverait rien."""
        for user in (self.interne, self.membre):
            self.assertFalse(self._lit(user, self.secret_rh))
            self.assertFalse(self._lit(user, self.secret_prive))
            self.assertTrue(self._lit(user, self.lisible))
        self.assertTrue(self.env["project.task"].with_user(self.interne)
                        .browse().has_access("create"),
                        "l'interne doit pouvoir créer une tâche (Odoo À faire)")

    # ------------------------------------------------------ rev7 : a9, a5, a2
    def test_a9_interne_et_tache_d_un_projet_rh(self):
        """a9 : un interne simple, une tâche d'un projet RH « suiveurs »."""
        with self.assertRaises(AccessError):
            self._sonde(self.interne, depend_on_ids=[Command.link(self.secret_rh.id)])
        # TÉMOIN : la même sonde, vers une tâche lisible, aboutit et nomme.
        sonde = self._sonde(self.interne, depend_on_ids=[Command.link(self.lisible.id)])
        lu = sonde.with_user(self.interne).read(
            ["bf_schedule_visible_tension_source_id", "bf_schedule_visible_slack"])[0]
        self.assertEqual(lu["bf_schedule_visible_tension_source_id"],
                         (self.lisible.id, "LISIBLE commun"))
        self.assertEqual(lu["bf_schedule_visible_slack"], -10)

    def test_a5_interne_et_taches_privees(self):
        """a5 : trois tâches privées d'une autre personne, trois refus."""
        autres = self.secret_prive | self._creer(
            "SECRET-PRIVE 2", user_ids=[Command.set(self.proprio.ids)],
            date_deadline=PLUS_TARD) | self._creer(
            "SECRET-PRIVE 3", user_ids=[Command.set(self.proprio.ids)],
            date_deadline=PLUS_TARD)
        for cachee in autres:
            with self.assertRaises(AccessError):
                self._sonde(self.interne, depend_on_ids=[Command.link(cachee.id)])
        # TÉMOIN : sa propre tâche privée est lisible, le lien aboutit.
        a_moi = self._creer("à moi", env=self.env(user=self.interne),
                            user_ids=[Command.set(self.interne.ids)],
                            date_deadline=PLUS_TARD)
        sonde = self._sonde(self.interne, depend_on_ids=[Command.link(a_moi.id)])
        self.assertEqual(
            sonde.with_user(self.interne).bf_schedule_visible_tension_source_id, a_moi)

    def test_a2_membre_ajoute_le_lien_par_write(self):
        """a2 : un utilisateur Projet, sa sonde dans un projet commun, un write."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        with self.assertRaises(AccessError):
            sonde.write({"depend_on_ids": [Command.link(self.secret_prive.id)]})
        with self.assertRaises(AccessError):
            sonde.write({"depend_on_ids": [Command.link(self.secret_rh.id)]})
        self.assertFalse(sonde.sudo().depend_on_ids, "aucun lien ne doit être resté")
        # TÉMOIN
        sonde.write({"depend_on_ids": [Command.link(self.lisible.id)]})
        lu = sonde.web_read({
            "bf_schedule_visible_tension_source_id": {"fields": {"display_name": {}}},
            "bf_schedule_visible_slack": {}, "state": {}})[0]
        self.assertEqual(lu["bf_schedule_visible_tension_source_id"]["display_name"],
                         "LISIBLE commun")
        self.assertEqual(lu["state"], "04_waiting_normal")

    # --------------------------------------------- toutes les formes d'écrire
    def test_toutes_les_formes_de_commande(self):
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        formes = {
            "(6, 0, ids)": lambda i: [(6, 0, [i])],
            "Command.set": lambda i: [Command.set([i])],
            "liste nue": lambda i: [i],
            "Command.link": lambda i: [Command.link(i)],
            "(4, id)": lambda i: [(4, i)],
        }
        for nom, forme in formes.items():
            with self.subTest(forme=nom):
                with self.assertRaises(AccessError):
                    sonde.write({"depend_on_ids": forme(self.secret_rh.id)})
                self.assertFalse(sonde.sudo().depend_on_ids)
                # TÉMOIN, même forme, cible lisible
                sonde.write({"depend_on_ids": forme(self.lisible.id)})
                self.assertIn(self.lisible, sonde.depend_on_ids)
                sonde.write({"depend_on_ids": [Command.clear()]})
        # un recordset passé par du code serveur
        Tache = self.env["project.task"].with_user(self.membre)
        with self.assertRaises(AccessError):
            sonde.write({"depend_on_ids": Tache.browse(self.secret_rh.id)})
        sonde.write({"depend_on_ids": Tache.browse(self.lisible.id)})
        self.assertEqual(sonde.depend_on_ids, self.lisible)

    def test_la_valeur_par_defaut_du_contexte_est_gardee(self):
        """`default_depend_on_ids` entre dans la tâche sans paraître dans vals."""
        Tache = self.env["project.task"].with_user(self.membre)
        with self.assertRaises(AccessError):
            Tache.with_context(default_depend_on_ids=[Command.link(self.secret_rh.id)]).create(
                {"name": "par défaut", "project_id": self.commun.id})
        temoin = Tache.with_context(default_depend_on_ids=[Command.link(self.lisible.id)]).create(
            {"name": "par défaut", "project_id": self.commun.id})
        self.assertEqual(temoin.depend_on_ids, self.lisible)
        # `default_dependent_ids` : la tâche cachée deviendrait « En attente »
        with self.assertRaises(AccessError):
            Tache.with_context(default_dependent_ids=[Command.link(self.secret_rh.id)]).create(
                {"name": "par défaut", "project_id": self.commun.id})
        self.assertFalse(self.secret_rh.depend_on_ids)
        temoin = Tache.with_context(default_dependent_ids=[Command.link(self.lisible.id)]).create(
            {"name": "par défaut", "project_id": self.commun.id})
        self.assertIn(temoin, self.lisible.depend_on_ids)
        # `default_parent_id`
        with self.assertRaises(AccessError):
            Tache.with_context(default_parent_id=self.secret_rh.id).create(
                {"name": "par défaut", "project_id": self.commun.id})
        temoin = Tache.with_context(default_parent_id=self.lisible.id).create(
            {"name": "par défaut", "project_id": self.commun.id})
        self.assertEqual(temoin.parent_id, self.lisible)

    def test_dependent_ids_ne_touche_pas_une_tache_cachee(self):
        """`dependent_ids` écrit sur la tâche d'EN FACE et la met en attente."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        etat_avant = self.secret_rh.state
        with self.assertRaises(AccessError):
            sonde.write({"dependent_ids": [Command.link(self.secret_rh.id)]})
        self.assertEqual(self.secret_rh.state, etat_avant)
        self.assertFalse(self.secret_rh.depend_on_ids)
        # TÉMOIN
        sonde.write({"dependent_ids": [Command.link(self.lisible.id)]})
        self.assertIn(sonde, self.lisible.depend_on_ids)

    def test_le_superutilisateur_passe(self):
        """Scripts d'administration, remappage du cœur : la garde ne s'en mêle pas."""
        aval = self._creer("aval su", project_id=self.commun.id, date_deadline=PASSE)
        aval.write({"depend_on_ids": [Command.link(self.secret_rh.id)]})
        self.assertIn(self.secret_rh, aval.depend_on_ids)

    # ------------------------------------- un lien existant : gardé, et tu
    def _aval_lie_par_l_admin(self):
        """Un lien posé par quelqu'un qui lit les deux tâches (légitime)."""
        aval = self._creer("AVAL commun", project_id=self.commun.id, date_deadline=PASSE)
        aval.write({"depend_on_ids": [Command.link(self.secret_rh.id)]})
        return aval

    def test_un_lien_existant_reste_et_ne_dit_rien(self):
        aval = self._aval_lie_par_l_admin().with_user(self.membre)
        # éditer la tâche ne casse pas le lien qu'on ne voit pas
        aval.write({"name": "AVAL renommé", "date_deadline": "2026-10-09 20:00:00"})
        self.assertIn(self.secret_rh, aval.sudo().depend_on_ids)
        lu = aval.read(["bf_schedule_visible_tension", "bf_schedule_visible_slack",
                        "bf_schedule_visible_label",
                        "bf_schedule_visible_tension_source_id"])[0]
        self.assertEqual(lu["bf_schedule_visible_tension"], "none")
        self.assertFalse(lu["bf_schedule_visible_tension_source_id"])
        self.assertEqual(lu["bf_schedule_visible_slack"], 0)
        # la tension stockée (réseau entier) est réservée aux administrateurs
        for champ in ("bf_schedule_tension_source_id", "bf_schedule_slack",
                      "bf_schedule_tension", "bf_schedule_tension_label"):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                aval.read([champ])
        # TÉMOIN : un administrateur la lit, et elle compte bien la tâche cachée
        brut = aval.with_user(self.admin).read(
            ["bf_schedule_tension", "bf_schedule_tension_source_id"])[0]
        self.assertEqual(brut["bf_schedule_tension"], "conflict")
        self.assertEqual(brut["bf_schedule_tension_source_id"][0], self.secret_rh.id)

    def test_la_recherche_ne_rend_pas_l_echeance_cachee(self):
        """🔴 Déplacer sa propre échéance et regarder si la tâche tombe dans
        « Impossible » retrouvait l'échéance cachée au jour près."""
        aval = self._aval_lie_par_l_admin().with_user(self.membre)
        Tache = self.env["project.task"].with_user(self.membre)
        for jour in ("2026-10-15", "2026-10-19", "2026-10-21", "2026-10-25"):
            aval.write({"date_deadline": jour + " 20:00:00"})
            self.assertFalse(Tache.search([("id", "=", aval.id),
                                           ("bf_schedule_visible_tension", "=", "conflict")]))
        with self.assertRaises(AccessError):
            Tache.search([("bf_schedule_tension", "=", "conflict")])
        with self.assertRaises(AccessError):
            Tache.search([("bf_schedule_slack", "<", 0)])
        with self.assertRaises(AccessError):
            Tache.read_group([], ["bf_schedule_tension"], ["bf_schedule_tension"])
        # TÉMOIN : un prédécesseur lisible plus tardif est bien trouvé
        temoin = self._creer("TÉMOIN aval", project_id=self.commun.id, date_deadline=PASSE)
        temoin.write({"depend_on_ids": [Command.link(self.lisible.id)]})
        trouve = Tache.search([("bf_schedule_visible_tension", "=", "conflict"),
                               ("id", "in", [aval.id, temoin.id])])
        self.assertEqual(trouve.ids, [temoin.id])
        self.assertIn(aval, Tache.search([("bf_schedule_visible_tension", "=", "none"),
                                          ("id", "in", [aval.id, temoin.id])]))
        self.assertEqual(Tache.search([("bf_schedule_visible_tension", "!=", "none"),
                                       ("id", "in", [aval.id, temoin.id])]).ids,
                         [temoin.id])

    def test_le_compte_du_projet_est_celui_du_lecteur(self):
        self._aval_lie_par_l_admin()
        projet = self.commun.with_user(self.membre)
        self.assertEqual(projet.bf_schedule_conflict_count, 0)
        # TÉMOIN
        temoin = self._creer("TÉMOIN compte", project_id=self.commun.id, date_deadline=PASSE)
        temoin.write({"depend_on_ids": [Command.link(self.lisible.id)]})
        self.env.invalidate_all()
        self.assertEqual(self.commun.with_user(self.membre).bf_schedule_conflict_count, 1)
        # ⚠️ Le cache many2many d'Odoo n'est pas séparé par personne : la lecture
        # du membre y a laissé la liste FILTRÉE. On le vide avant de lire en
        # superutilisateur (voir `_bf_schedule_lisibles`).
        self.env.invalidate_all()
        self.assertEqual(self.commun.bf_schedule_conflict_count, 2,
                         "le superutilisateur, lui, voit les deux")

    # ------------------------------------------- les many2one écrits à la main
    def test_les_many2one_du_module_ne_se_posent_pas_a_la_main(self):
        """1.0.1 : `bf_schedule_source_id` (stocké) s'écrivait en XML-RPC et se
        relisait avec le nom de la cible. 1.0.2 : un champ calculé non stocké
        s'écrit encore dans le CACHE, et `web_save` relit dans le même appel."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        with self.assertRaises(AccessError):
            sonde.write({"bf_schedule_tension_source_id": self.secret_rh.id})
        for champ in ("bf_schedule_source_id", "bf_schedule_visible_tension_source_id"):
            with self.subTest(champ=champ):
                with self.assertRaises(AccessError):
                    sonde.write({champ: self.secret_rh.id})
                with self.assertRaises(AccessError):
                    sonde.web_save({champ: self.secret_rh.id},
                                   {champ: {"fields": {"display_name": {}}}})
        # TÉMOIN : un web_save ordinaire passe et relit la tension visible
        rendu = sonde.web_save(
            {"depend_on_ids": [Command.link(self.lisible.id)]},
            {"bf_schedule_visible_tension_source_id": {"fields": {"display_name": {}}}})
        self.assertEqual(
            rendu[0]["bf_schedule_visible_tension_source_id"]["display_name"],
            "LISIBLE commun")
        # TÉMOIN : une tâche calculée depuis un prédécesseur lisible le nomme
        calculee = self._creer("calculée", project_id=self.commun.id,
                               bf_schedule_mode="computed",
                               depend_on_ids=[Command.link(self.lisible.id)])
        self.assertEqual(calculee.with_user(self.membre).bf_schedule_source_id,
                         self.lisible)

    def test_la_source_calculee_ignore_une_tache_cachee(self):
        """Lien légitime (admin) vers une tâche RH : elle n'est la source de
        PERSONNE, superutilisateur compris (règle d'admissibilité, cas 1a)."""
        plus_tot = self._creer("LISIBLE plus tôt", project_id=self.commun.id,
                               date_deadline="2026-10-15 20:00:00")
        calculee = self._creer("calculée", project_id=self.commun.id,
                               bf_schedule_mode="computed",
                               depend_on_ids=[Command.link(self.secret_rh.id),
                                              Command.link(plus_tot.id)])
        self.assertEqual(calculee.bf_schedule_source_id, plus_tot,
                         "la tâche RH, plus tardive, ne doit pas gagner, même en su")
        self.assertEqual(calculee.with_user(self.membre).bf_schedule_source_id, plus_tot)

    # ----------------------------------------------------------- assistants
    def test_les_assistants_ne_visent_que_du_lisible(self):
        Assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre)
        Ligne = self.env["bf.task.schedule.wizard.line"].with_user(self.membre)
        Releve = self.env["bf.task.schedule.tension"].with_user(self.membre)
        with self.assertRaises(AccessError):
            Assistant.create({"project_id": self.rh.id})
        with self.assertRaises(AccessError):
            Releve.create({"project_id": self.rh.id})
        assistant = Assistant.create({"project_id": self.commun.id})     # TÉMOIN
        self.assertTrue(Releve.create({"project_id": self.commun.id}).report_html)
        for champ in ("task_id", "source_id"):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                Ligne.create({"wizard_id": assistant.id, "task_id": self.lisible.id,
                              champ: self.secret_rh.id})
        ligne = Ligne.create({"wizard_id": assistant.id, "task_id": self.lisible.id,
                              "source_id": self.lisible.id})
        self.assertEqual(ligne.read(["source_id"])[0]["source_id"][1], "LISIBLE commun")

    def test_l_onchange_ne_calcule_pas_avec_une_tache_cachee(self):
        """`onchange` calcule sans passer par create ni write, donc sans la garde."""
        Tache = self.env["project.task"].with_user(self.membre)
        valeurs = {"name": "onchange", "project_id": self.commun.id,
                   "date_deadline": PASSE,
                   "depend_on_ids": [Command.link(self.secret_rh.id)]}
        base = {"name": {}, "project_id": {}, "date_deadline": {}, "depend_on_ids": {}}
        spec = dict(base, **{
            "bf_schedule_visible_tension_source_id": {"fields": {"display_name": {}}},
            "bf_schedule_visible_slack": {}, "bf_schedule_visible_tension": {}})
        # Avec un lien caché, le cœur lui-même refuse (il lit `active` sur la
        # cible sous les droits de la personne) : rien ne revient.
        try:
            rendu = Tache.onchange(dict(valeurs), [], spec)["value"]
        except AccessError:
            rendu = {}
        self.assertNotIn("SECRET", str(rendu))
        # Avec un lien LISIBLE, la tension stockée reste refusée (groupe
        # administrateur) : c'est ce cas-ci qui éprouve `groups`.
        valeurs["depend_on_ids"] = [Command.link(self.lisible.id)]
        for champ in ("bf_schedule_tension_source_id", "bf_schedule_slack"):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                Tache.onchange(dict(valeurs), [], dict(base, **{champ: {}}))
        # TÉMOIN : la tension visible se calcule et nomme le lisible
        rendu = Tache.onchange(dict(valeurs), [], spec)["value"]
        self.assertIn("LISIBLE commun", str(rendu))
        self.assertEqual(rendu["bf_schedule_visible_tension"], "conflict")

    def test_l_apercu_ne_tire_pas_une_date_d_un_parent_cache(self):
        """Le cœur accepte un parent illisible. L'aperçu, ouvert par tout
        interne, en rendait l'échéance décalée d'une journée."""
        # `display_in_project` : sinon le cœur range la sous-tâche dans le
        # projet de son parent, et elle sortirait du projet de l'aperçu.
        regle = {"display_in_project": True, "bf_schedule_mode": "computed",
                 "bf_schedule_origin": "parent_end", "bf_schedule_offset": 1,
                 "bf_schedule_unit": "days"}
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        with self.assertRaises(AccessError):      # 1.0.2 : la garde le refuse
            sonde.write({"parent_id": self.secret_rh.id})
        # Le lien caché existe quand même s'il a été posé avant la 1.0.2 : l'admin
        # le pose ici. Cache chargé en superutilisateur, comme après un recalcul.
        sonde.sudo().write({"parent_id": self.secret_rh.id, **regle})
        self.secret_rh.date_deadline
        temoin = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        temoin.write({"parent_id": self.lisible.id, **regle})
        self.assertEqual((sonde | temoin).sudo().project_id, self.commun)
        assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre).create({
            "project_id": self.commun.id, "arm_roots": False, "arm_network": False,
            "arm_parents": False})
        assistant.action_preview()
        lignes = {l.task_id.id: l for l in assistant.line_ids}
        self.assertFalse(lignes[sonde.id].new_deadline)
        self.assertIn("parente", lignes[sonde.id].reason)
        # TÉMOIN : le parent lisible donne sa date, et la source le nomme
        self.assertEqual(str(lignes[temoin.id].new_deadline), "2026-10-21 20:00:00")
        self.assertEqual(lignes[temoin.id].source_id, self.lisible)

    def test_le_releve_tait_un_parent_cache(self):
        a = self._creer("SOUS commun A", project_id=self.commun.id,
                        parent_id=self.secret_rh.id, date_deadline="2026-10-30 20:00:00")
        b = self._creer("SOUS commun B", project_id=self.commun.id,
                        parent_id=self.lisible.id, date_deadline="2026-10-30 20:00:00")
        self.assertEqual((a | b).project_id, self.commun)
        self.assertTrue(self._lit(self.membre, a))
        html = self.env["bf.task.schedule.tension"].with_user(self.membre).create(
            {"project_id": self.commun.id}).report_html
        self.assertNotIn("SECRET", html)
        self.assertNotIn("SOUS commun A", html)
        # TÉMOIN : le parent lisible est nommé
        self.assertIn("SOUS commun B", html)
        self.assertIn("LISIBLE commun", html)

    # ----------------------------------------------------------------- copie
    def test_la_copie_d_un_projet_ne_casse_pas(self):
        """Le cœur remappe les liens à la copie. Un lien vers une tâche que la
        personne qui copie ne lit pas est écarté, jamais une cause d'échec."""
        aval = self._creer("AVAL à copier", project_id=self.commun.id,
                           depend_on_ids=[Command.link(self.lisible.id),
                                          Command.link(self.secret_prive.id)])
        self.assertFalse(self._lit(self.gestionnaire, self.secret_prive))
        # Cache chargé en superutilisateur : c'est le cas où le cœur, lisant
        # `depend_on_ids` sous les droits du gestionnaire, ressort la tâche cachée.
        self.assertIn(self.secret_prive, aval.depend_on_ids)
        try:
            copie = self.commun.with_user(self.gestionnaire).copy({"name": "Conf : copie"})
        except AccessError as erreur:
            self.fail("la copie du projet a échoué au lieu d'écarter le lien caché : %s"
                      % erreur)
        aval_copie = copie.sudo().task_ids.filtered(lambda t: t.name == "AVAL à copier")
        self.assertTrue(aval_copie)
        self.assertNotIn(self.secret_prive, aval_copie.depend_on_ids)
        self.assertTrue(aval_copie.depend_on_ids, "le lien lisible doit avoir voyagé")
        # TÉMOIN : la copie par le superutilisateur garde le lien externe
        copie_su = self.commun.copy({"name": "Conf : copie su"})
        aval_su = copie_su.task_ids.filtered(lambda t: t.name == "AVAL à copier")
        self.assertIn(self.secret_prive, aval_su.depend_on_ids)

    def test_une_suiveuse_de_tache_change_son_echeance(self):
        """Le write du module lit le PROJET pour savoir s'il est armé. Une
        suiveuse d'une seule tâche d'un projet « suiveurs » ne lit pas ce projet :
        son changement d'échéance doit passer. ⚠️ À cache froid, la 1.0.1 levait
        AccessError ; en écriture réelle le cœur charge déjà le projet en
        superutilisateur, et cet essai passe aussi sur la 1.0.1 (mutation
        survivante, équivalente). Il garde le comportement, pas le défaut."""
        tache = self._creer("tâche suivie", project_id=self.rh.id, date_deadline=PLUS_TARD)
        tache.message_subscribe(partner_ids=self.membre.partner_id.ids)
        self.env.invalidate_all()
        self.assertTrue(self._lit(self.membre, tache))
        self.assertFalse(self.env["project.project"].with_user(self.membre)
                         .search([("id", "=", self.rh.id)]))
        tache.with_user(self.membre).write({"date_deadline": "2026-10-22 20:00:00"})
        self.assertEqual(str(tache.date_deadline), "2026-10-22 20:00:00")

    # ------------------------------------------------------- relecture adverse
    def test_command_update_est_refuse_par_la_garde_et_par_le_coeur(self):
        """`Command.update(id, {})` ne LIE rien : il écrit sur la tâche nommée. Une
        tâche cachée est refusée par la garde, et le cœur la refuserait aussi
        (écriture sans droit). Ce n'est donc PAS une preuve de la garde (mutant
        équivalent X5 de la relecture), seulement la trace qu'aucune forme ne passe."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        with self.assertRaises(AccessError):
            sonde.write({"depend_on_ids": [Command.update(self.secret_rh.id, {})]})
        sonde.write({"depend_on_ids": [Command.update(self.lisible.id, {})]})
        self.assertFalse(sonde.depend_on_ids, "UPDATE écrit la cible, il ne lie pas")

    def test_le_parent_est_garde_comme_une_dependance(self):
        """Relecture adverse : `parent_id` vers une tâche illisible passait, et la
        règle « échéance de la tâche parente » en tirait la date."""
        Tache = self.env["project.task"].with_user(self.membre)
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        for valeur in (self.secret_rh.id, self.secret_prive.id,
                       Tache.browse(self.secret_rh.id)):
            with self.subTest(valeur=str(valeur)), self.assertRaises(AccessError):
                sonde.write({"parent_id": valeur})
        self.assertFalse(sonde.sudo().parent_id)
        with self.assertRaises(AccessError):
            self._creer("enfant", env=self.env(user=self.membre),
                        project_id=self.commun.id, parent_id=self.secret_rh.id)
        # TÉMOIN
        sonde.write({"parent_id": self.lisible.id})
        self.assertEqual(sonde.parent_id, self.lisible)
        enfant = self._creer("enfant", env=self.env(user=self.membre),
                             project_id=self.commun.id, parent_id=self.lisible.id)
        self.assertEqual(enfant.parent_id, self.lisible)

    def test_la_copie_ecarte_un_parent_cache(self):
        sous = self._creer("SOUS à copier", project_id=self.commun.id,
                           display_in_project=True, parent_id=self.secret_prive.id)
        self.assertFalse(self._lit(self.gestionnaire, self.secret_prive))
        try:
            copie = sous.with_user(self.gestionnaire).copy()
        except AccessError as erreur:
            self.fail("la copie a échoué au lieu d'écarter le parent caché : %s" % erreur)
        self.assertFalse(copie.sudo().parent_id)
        # TÉMOIN : la copie par le superutilisateur garde le parent
        self.assertEqual(sous.copy().parent_id, self.secret_prive)

    def test_le_planificateur_ignore_un_parent_d_un_autre_projet(self):
        """Relecture adverse (d_cron) : parent RH posé sur une tâche d'un projet
        armé, règle « échéance de la tâche parente » : le planificateur de nuit, en
        superutilisateur, recopiait l'échéance cachée, message de synthèse compris."""
        regle = {"bf_schedule_mode": "computed", "bf_schedule_origin": "parent_end",
                 "bf_schedule_offset": 0, "bf_schedule_unit": "days"}
        cachee = self._creer("SONDE parent RH", project_id=self.commun.id,
                             display_in_project=True, date_deadline=PASSE)
        cachee.write({"parent_id": self.secret_rh.id, **regle})   # posé avant la 1.0.2
        temoin = self._creer("TÉMOIN parent commun", project_id=self.commun.id,
                             display_in_project=True, date_deadline=PASSE)
        temoin.write({"parent_id": self.lisible.id, **regle})
        self.assertEqual((cachee | temoin).project_id, self.commun)
        self.commun.bf_schedule_auto = True
        self.env["project.project"]._bf_schedule_cron()
        self.assertEqual(str(cachee.date_deadline), PASSE,
                         "l'échéance d'un parent d'un autre projet ne doit pas passer")
        # Un parent d'un autre projet OUVERT (lisible de tous) : seule la règle « même
        # projet » l'écarte, l'admissibilité le laisserait passer.
        ailleurs = self.env["project.project"].create({
            "name": "Conf : ailleurs ouvert", "privacy_visibility": "employees"})
        parent_ouvert = self._creer("PARENT ailleurs ouvert", project_id=ailleurs.id,
                                    date_deadline="2026-11-08 20:00:00")
        ouverte = self._creer("SONDE parent ouvert", project_id=self.commun.id,
                              display_in_project=True, date_deadline=PASSE)
        ouverte.write({"parent_id": parent_ouvert.id, **regle})
        self.env["project.project"]._bf_schedule_cron()
        self.assertEqual(str(ouverte.date_deadline), PASSE,
                         "un parent d'un autre projet, même ouvert, ne donne pas sa date")
        message = self.env["mail.message"].search(
            [("model", "=", "project.project"), ("res_id", "=", self.commun.id)],
            order="id desc", limit=1)
        self.assertNotIn("SONDE parent RH", message.body or "")
        # TÉMOIN : le parent du même projet donne sa date
        self.assertEqual(str(temoin.date_deadline), PLUS_TARD)
        self.assertIn("TÉMOIN parent commun", message.body or "")

    def _suivie_dans_rh(self, nom, **vals):
        """Une tâche du projet RH que le membre SUIT : lisible, projet illisible."""
        tache = self._creer(nom, project_id=self.rh.id, **vals)
        tache.message_subscribe(partner_ids=self.membre.partner_id.ids)
        return tache

    def test_children_end_ne_lit_rien_dans_un_projet_suiveurs(self):
        """Mutant X3. Dans un projet « suiveurs », une sous-tâche peut être cachée
        à qui lit le parent : aucune n'est admise, superutilisateur compris."""
        parent = self._suivie_dans_rh("PARENT suivi", bf_schedule_mode="computed",
                                      bf_schedule_origin="children_end",
                                      bf_schedule_offset=0, bf_schedule_unit="days")
        cachee = self._creer("SECRET-ENFANT", project_id=self.rh.id,
                             parent_id=parent.id, date_deadline="2026-11-11 20:00:00")
        cachee.message_unsubscribe(partner_ids=self.membre.partner_id.ids)
        self.env.invalidate_all()
        self.assertFalse(self._lit(self.membre, cachee))
        cachee.date_deadline
        self.assertFalse(parent._bf_schedule_calculer()[0])
        self.assertFalse(parent.bf_schedule_source_id)
        self.assertFalse(parent.with_user(self.membre).bf_schedule_source_id)
        # TÉMOIN : la même forme dans un projet ouvert donne sa date
        ouvert = self._creer("PARENT commun", project_id=self.commun.id,
                             bf_schedule_mode="computed", bf_schedule_origin="children_end",
                             bf_schedule_offset=0, bf_schedule_unit="days")
        enfant = self._creer("ENFANT commun", project_id=self.commun.id,
                             parent_id=ouvert.id, date_deadline="2026-11-11 20:00:00")
        self.assertEqual(ouvert.bf_schedule_source_id, enfant)

    def test_parent_end_ne_circule_pas_dans_un_projet_suiveurs(self):
        """Cas 2a de la relecture : parent du MÊME projet « suiveurs », caché à qui
        suit l'enfant. Aucune date, pour personne."""
        parent = self._creer("SECRET-PARENT RH", project_id=self.rh.id,
                             date_deadline="2026-11-05 20:00:00")
        tache = self._suivie_dans_rh("ENFANT suivi", parent_id=parent.id,
                                     display_in_project=True,
                                     bf_schedule_mode="computed",
                                     bf_schedule_origin="parent_end",
                                     bf_schedule_offset=0, bf_schedule_unit="days")
        self.env.invalidate_all()
        self.assertFalse(self._lit(self.membre, parent))
        parent.date_deadline
        valeur, source, _motif = tache.with_user(self.membre)._bf_schedule_calculer()
        self.assertFalse(valeur, "l'échéance d'un parent illisible ne doit pas sortir")
        self.assertFalse(source)
        self.assertFalse(tache._bf_schedule_calculer()[0],
                         "ni pour le superutilisateur : la date s'écrirait sur l'enfant")
        # TÉMOIN : même forme dans un projet ouvert
        p2 = self._creer("PARENT commun", project_id=self.commun.id,
                         date_deadline="2026-11-05 20:00:00")
        e2 = self._creer("ENFANT commun", project_id=self.commun.id, parent_id=p2.id,
                         bf_schedule_mode="computed", bf_schedule_origin="parent_end",
                         bf_schedule_offset=0, bf_schedule_unit="days")
        self.assertEqual(str(e2._bf_schedule_calculer()[0]), "2026-11-05 20:00:00")

    def test_le_jalon_d_un_projet_suiveurs_ne_donne_pas_sa_date(self):
        """Jalon du même projet « suiveurs », illisible par qui suit la tâche."""
        jalon = self.env["project.milestone"].create({
            "name": "JALON-RH secret", "project_id": self.rh.id, "deadline": "2026-11-03"})
        tache = self._suivie_dans_rh("TÂCHE au jalon", milestone_id=jalon.id,
                                     bf_schedule_mode="computed",
                                     bf_schedule_origin="milestone",
                                     bf_schedule_offset=0, bf_schedule_unit="days")
        self.env.invalidate_all()
        self.assertFalse(self.env["project.milestone"].with_user(self.membre)
                         .search([("id", "=", jalon.id)]))
        jalon.deadline
        valeur, _source, motif = tache.with_user(self.membre)._bf_schedule_calculer()
        self.assertFalse(valeur, "la date d'un jalon illisible ne doit pas sortir")
        self.assertIn("jalon", motif)
        self.assertFalse(tache._bf_schedule_calculer()[0], "ni pour le superutilisateur")
        # TÉMOIN : jalon d'un projet ouvert
        jalon2 = self.env["project.milestone"].create({
            "name": "JALON commun", "project_id": self.commun.id, "deadline": "2026-11-03"})
        t2 = self._creer("AU JALON commun", project_id=self.commun.id,
                         milestone_id=jalon2.id, bf_schedule_mode="computed",
                         bf_schedule_origin="milestone", bf_schedule_offset=0,
                         bf_schedule_unit="days")
        self.assertTrue(t2._bf_schedule_calculer()[0])

    def test_predecessor_start_n_admet_pas_un_debut_cache(self):
        """Mutant X2. Le début planifié le plus TÔT gagne : le caché est plus tôt,
        et il ne doit gagner pour personne."""
        if "planned_date_begin" not in self.env["project.task"]._fields:
            self.skipTest("pas de début planifié sur cette base (bf_gantt absent)")
        self.secret_rh.planned_date_begin = "2026-10-02 13:00:00"
        self.lisible.planned_date_begin = "2026-10-05 13:00:00"
        tache = self._creer("SUIT les débuts", project_id=self.commun.id,
                            bf_schedule_mode="computed",
                            bf_schedule_origin="predecessor_start",
                            bf_schedule_offset=0, bf_schedule_unit="days",
                            depend_on_ids=[Command.link(self.secret_rh.id),
                                           Command.link(self.lisible.id)])
        self.env.invalidate_all()
        (self.secret_rh | self.lisible).mapped("planned_date_begin")
        tache.depend_on_ids
        self.assertEqual(tache.with_user(self.membre).bf_schedule_source_id, self.lisible)
        self.assertEqual(tache.bf_schedule_source_id, self.lisible,
                         "le superutilisateur non plus ne prend le début caché")

    def test_la_tension_visible_ne_depend_pas_du_contexte(self):
        """Relecture adverse : le filtre lisait les prédécesseurs
        archivés (`active_test=False`), l'affichage non."""
        archive = self._creer("ARCHIVÉ plus tard", project_id=self.commun.id,
                              date_deadline=PLUS_TARD)
        archive.active = False
        aval = self._creer("AVAL d'un archivé", project_id=self.commun.id,
                           date_deadline=PASSE,
                           depend_on_ids=[Command.link(archive.id)])
        temoin = self._creer("AVAL d'un actif", project_id=self.commun.id,
                             date_deadline=PASSE,
                             depend_on_ids=[Command.link(self.lisible.id)])
        Tache = self.env["project.task"].with_user(self.membre)
        for contexte in ({}, {"active_test": False}):
            with self.subTest(contexte=contexte):
                self.env.invalidate_all()
                T = Tache.with_context(**contexte)
                self.assertEqual(T.browse(aval.id).bf_schedule_visible_tension, "none")
                self.assertEqual(T.browse(temoin.id).bf_schedule_visible_tension, "conflict")
        self.env.invalidate_all()
        self.assertEqual(Tache.search([("bf_schedule_visible_tension", "=", "conflict"),
                                       ("id", "in", [aval.id, temoin.id])]).ids,
                         [temoin.id], "le filtre doit dire ce que l'affichage dit")

    def test_une_suiveuse_ouvre_une_tache_calculee_sans_lire_le_projet(self):
        """« Calculée depuis » se calcule à la lecture : il ne doit pas relire un
        projet illisible pour trouver le fuseau (AccessError à l'ouverture)."""
        self.rh.sudo().company_id = False
        tache = self._suivie_dans_rh("CALCULÉE suivie", bf_schedule_mode="computed",
                                     date_deadline=PASSE)
        tache.sudo().company_id = False
        self.env.invalidate_all()
        lu = tache.with_user(self.membre).read(
            ["bf_schedule_source_id", "bf_schedule_explanation",
             "bf_schedule_visible_tension"])[0]
        self.assertFalse(lu["bf_schedule_source_id"])
        self.assertEqual(lu["bf_schedule_visible_tension"], "none")

    def test_le_superutilisateur_ne_franchit_pas_la_frontiere_d_un_projet(self):
        """Sous-tâche et jalon d'un AUTRE projet : la règle ne les lit pour personne,
        planificateur de nuit compris (liens posés avant la garde ou par le cœur)."""
        parent = self._creer("PARENT commun", project_id=self.commun.id,
                             date_deadline=PASSE, bf_schedule_mode="computed",
                             bf_schedule_origin="children_end",
                             bf_schedule_offset=0, bf_schedule_unit="days")
        # Un autre projet OUVERT : l'admissibilité laisserait passer, seule la règle
        # « même projet » écarte la sous-tâche.
        ailleurs = self.env["project.project"].create({
            "name": "Conf : ailleurs ouvert", "privacy_visibility": "employees"})
        self._creer("ENFANT ailleurs", project_id=ailleurs.id, display_in_project=True,
                    parent_id=parent.id, date_deadline="2026-11-11 20:00:00")
        valeur, source, motif = parent._bf_schedule_calculer()
        self.assertFalse(valeur, "une sous-tâche d'un autre projet ne compte pas")
        self._creer("ENFANT commun", project_id=self.commun.id,
                    parent_id=parent.id, date_deadline="2026-11-01 20:00:00")
        self.assertEqual(str(parent._bf_schedule_calculer()[0]), "2026-11-01 20:00:00",
                         "TÉMOIN : la sous-tâche du même projet compte")
        jalon_rh = self.env["project.milestone"].create({
            "name": "JALON RH", "project_id": self.rh.id, "deadline": "2026-11-03"})
        jalon_commun = self.env["project.milestone"].create({
            "name": "JALON commun", "project_id": self.commun.id, "deadline": "2026-11-04"})
        tache = self._creer("AU JALON", project_id=self.commun.id,
                            bf_schedule_mode="computed", bf_schedule_origin="milestone",
                            bf_schedule_offset=0, bf_schedule_unit="days",
                            milestone_id=jalon_rh.id)
        valeur, _s, motif = tache._bf_schedule_calculer()
        self.assertFalse(valeur)
        self.assertIn("autre projet", motif)
        tache.milestone_id = jalon_commun
        self.assertTrue(tache._bf_schedule_calculer()[0], "TÉMOIN : jalon du même projet")

    # ------------------------------------------- second tour de la relecture
    def _nuit(self, projet, tache, origine, lien, **vals):
        """Arme `projet`, règle `origine` (décalage 0) sur `tache`, `lien` posé par
        l'admin, puis une passe du planificateur de nuit. Rend (date, message)."""
        regle = {"bf_schedule_mode": "computed", "bf_schedule_origin": origine,
                 "bf_schedule_offset": 0, "bf_schedule_unit": "days"}
        regle.update(lien)
        tache.write(regle)
        projet.bf_schedule_auto = True
        self.env["project.project"]._bf_schedule_cron()
        message = self.env["mail.message"].search(
            [("model", "=", "project.project"), ("res_id", "=", projet.id)],
            order="id desc", limit=1)
        return str(tache.date_deadline), message.body or ""

    def test_nuit_1a_predecesseur_rh(self):
        tache = self._creer("T-rh", project_id=self.commun.id, date_deadline=PASSE)
        date, message = self._nuit(self.commun, tache, "predecessor_end",
                                   {"depend_on_ids": [Command.link(self.secret_rh.id)]})
        self.assertEqual(date, PASSE, "l'échéance RH ne doit pas être recopiée")
        self.assertNotIn("T-rh", message)
        temoin = self._creer("T-lisible", project_id=self.commun.id, date_deadline=PASSE)
        date, message = self._nuit(self.commun, temoin, "predecessor_end",
                                   {"depend_on_ids": [Command.link(self.lisible.id)]})
        self.assertEqual(date, PLUS_TARD, "TÉMOIN : un prédécesseur ouvert donne sa date")
        self.assertIn("T-lisible", message)

    def test_nuit_1b_predecesseur_prive(self):
        tache = self._creer("T-prive", project_id=self.commun.id, date_deadline=PASSE)
        date, message = self._nuit(self.commun, tache, "predecessor_end",
                                   {"depend_on_ids": [Command.link(self.secret_prive.id)]})
        self.assertEqual(date, PASSE, "l'échéance d'une tâche privée ne doit pas passer")
        self.assertNotIn("T-prive", message)

    def test_nuit_2a_parent_cache_du_meme_projet_suiveurs(self):
        parent = self._creer("P-RH", project_id=self.rh.id,
                             date_deadline="2026-11-05 20:00:00")
        enfant = self._suivie_dans_rh("E-RH", date_deadline=PASSE)
        self.assertFalse(self._lit(self.membre, parent))
        date, _message = self._nuit(self.rh, enfant, "parent_end", {"parent_id": parent.id})
        self.assertEqual(date, PASSE)
        temoin_p = self._creer("P-commun", project_id=self.commun.id,
                               date_deadline="2026-11-05 20:00:00")
        temoin = self._creer("E-commun", project_id=self.commun.id, date_deadline=PASSE)
        date, _message = self._nuit(self.commun, temoin, "parent_end",
                                    {"parent_id": temoin_p.id})
        self.assertEqual(date, "2026-11-05 20:00:00")

    def test_nuit_2b_predecesseur_cache_du_meme_projet_suiveurs(self):
        amont = self._creer("A-RH", project_id=self.rh.id,
                            date_deadline="2026-11-05 20:00:00")
        aval = self._suivie_dans_rh("V-RH", date_deadline=PASSE)
        self.assertFalse(self._lit(self.membre, amont))
        date, _message = self._nuit(self.rh, aval, "predecessor_end",
                                    {"depend_on_ids": [Command.link(amont.id)]})
        self.assertEqual(date, PASSE)
        temoin_a = self._creer("A-commun", project_id=self.commun.id,
                               date_deadline="2026-11-05 20:00:00")
        temoin = self._creer("V-commun", project_id=self.commun.id, date_deadline=PASSE)
        date, _message = self._nuit(self.commun, temoin, "predecessor_end",
                                    {"depend_on_ids": [Command.link(temoin_a.id)]})
        self.assertEqual(date, "2026-11-05 20:00:00")

    def test_une_source_d_une_autre_societe_n_est_pas_admise(self):
        """Un interne d'une seule société lit la tâche calculée, pas la source."""
        autre = self.env["res.company"].create({"name": "Conf : autre société"})
        projet = self.env["project.project"].with_company(autre).create({
            "name": "Conf : projet de l'autre société", "company_id": autre.id,
            "privacy_visibility": "employees"})
        source = self._creer("SOURCE autre société", project_id=projet.id,
                             company_id=autre.id, date_deadline=PLUS_TARD)
        tache = self._creer("CALCULÉE", project_id=self.commun.id, date_deadline=PASSE,
                            bf_schedule_mode="computed", bf_schedule_offset=0,
                            bf_schedule_unit="days",
                            depend_on_ids=[Command.link(source.id)])
        self.assertNotEqual(tache.company_id, autre)
        self.assertFalse(tache._bf_schedule_calculer()[0])
        tache.depend_on_ids = [Command.link(self.lisible.id)]
        self.assertEqual(str(tache._bf_schedule_calculer()[0]), PLUS_TARD,
                         "TÉMOIN : même société, la date passe")

    def test_le_parent_en_tuple_ou_en_liste_est_garde(self):
        """Relecture, cas 5h et 5i : l'ORM accepte `(id, nom)` et `[id]`."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        for valeur in ((self.secret_rh.id, "x"), [self.secret_rh.id]):
            with self.subTest(valeur=valeur), self.assertRaises(AccessError):
                sonde.write({"parent_id": valeur})
        self.assertFalse(sonde.sudo().parent_id)
        sonde.write({"parent_id": (self.lisible.id, "LISIBLE")})
        self.assertEqual(sonde.parent_id, self.lisible, "TÉMOIN")

    def test_un_parent_cache_inchange_se_renvoie(self):
        """Relecture, cas 5e : un web_save qui renvoie le parent TEL QUEL n'entre
        rien de neuf ; un autre parent caché reste refusé."""
        sonde = self._sonde(self.membre, projet=self.commun).with_user(self.membre)
        sonde.sudo().parent_id = self.secret_rh
        sonde.web_save({"name": "renommée", "parent_id": self.secret_rh.id}, {"name": {}})
        self.assertEqual(sonde.sudo().parent_id, self.secret_rh)
        with self.assertRaises(AccessError):
            sonde.write({"parent_id": self.secret_prive.id})

    def test_la_tension_visible_ignore_un_parent_d_un_autre_projet(self):
        """A4 : la règle ne franchit pas un projet, la tension non plus."""
        ailleurs = self.env["project.project"].create({
            "name": "Conf : commun 2", "privacy_visibility": "employees"})
        parent = self._creer("PARENT ailleurs", project_id=ailleurs.id, date_deadline=PASSE)
        enfant = self._creer("ENFANT commun", project_id=self.commun.id,
                             display_in_project=True, parent_id=parent.id,
                             date_deadline=PLUS_TARD)
        self.assertEqual(enfant.project_id, self.commun)
        self.assertTrue(self._lit(self.membre, parent))
        self.assertEqual(enfant.with_user(self.membre).bf_schedule_visible_tension, "none")
        parent2 = self._creer("PARENT commun", project_id=self.commun.id, date_deadline=PASSE)
        enfant2 = self._creer("ENFANT commun 2", project_id=self.commun.id,
                              parent_id=parent2.id, date_deadline=PLUS_TARD)
        self.assertEqual(enfant2.with_user(self.membre).bf_schedule_visible_tension,
                         "conflict", "TÉMOIN : parent du même projet")

    def test_l_armement_ignore_un_parent_dont_les_enfants_sont_ailleurs(self):
        ailleurs = self.env["project.project"].create({
            "name": "Conf : commun 3", "privacy_visibility": "employees"})
        seul = self._creer("PARENT seul", project_id=self.commun.id)
        self._creer("ENFANT ailleurs", project_id=ailleurs.id, display_in_project=True,
                    parent_id=seul.id)
        avec = self._creer("PARENT avec", project_id=self.commun.id)
        self._creer("ENFANT ici", project_id=self.commun.id, parent_id=avec.id)
        assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre).create({
            "project_id": self.commun.id, "arm_roots": False, "arm_network": False,
            "arm_parents": True})
        assistant.action_preview()
        armees = assistant.line_ids.task_id
        self.assertNotIn(seul, armees)
        self.assertIn(avec, armees, "TÉMOIN : un parent qui a un enfant ici s'arme")

    def test_x1_la_tension_visible_tait_un_parent_cache(self):
        """Mutant X1, sur assertion : parent du même projet, caché, cache chaud."""
        parent = self._creer("SECRET-PARENT", project_id=self.rh.id, date_deadline=PASSE)
        enfant = self._suivie_dans_rh("ENFANT suivi", parent_id=parent.id,
                                      display_in_project=True, date_deadline=PLUS_TARD)
        self.env.invalidate_all()
        self.assertFalse(self._lit(self.membre, parent))
        parent.date_deadline
        self.assertEqual(enfant.with_user(self.membre).bf_schedule_visible_tension, "none")
        self.assertEqual(enfant.bf_schedule_visible_tension, "conflict",
                         "TÉMOIN : le superutilisateur voit le débordement")

    def test_n2_project_start_ne_circule_pas_dans_un_projet_suiveurs(self):
        """A-1 : l'ancrage d'un projet « suiveurs » ne circule pas, pour personne
        (comme le jalon) ; témoin dans un projet ouvert."""
        self.rh.bf_schedule_anchor = "2026-11-02 20:00:00"
        tache = self._suivie_dans_rh("AU DÉBUT du projet", bf_schedule_mode="computed",
                                     bf_schedule_origin="project_start",
                                     bf_schedule_offset=0, bf_schedule_unit="days")
        self.env.invalidate_all()
        self.rh.bf_schedule_anchor
        valeur, _s, motif = tache.with_user(self.membre)._bf_schedule_calculer()
        self.assertFalse(valeur)
        self.assertIn("projet", motif)
        self.assertFalse(tache._bf_schedule_calculer()[0], "ni pour le superutilisateur")
        self.commun.bf_schedule_anchor = "2026-11-02 20:00:00"
        ouverte = self._creer("AU DÉBUT commun", project_id=self.commun.id,
                              bf_schedule_mode="computed", bf_schedule_origin="project_start",
                              bf_schedule_offset=0, bf_schedule_unit="days")
        self.assertEqual(str(ouverte._bf_schedule_calculer()[0]), "2026-11-02 20:00:00",
                         "TÉMOIN : l'ancrage d'un projet ouvert circule")
    def test_n5_la_tension_visible_ne_se_partage_pas_entre_lecteurs(self):
        """Sans `depends_context('uid')`, le cache d'un lecteur servait l'autre."""
        aval = self._aval_lie_par_l_admin()
        self.assertEqual(aval.bf_schedule_visible_tension, "conflict")
        self.assertEqual(aval.with_user(self.membre).bf_schedule_visible_tension, "none")

    def test_n8_l_armement_ne_lit_pas_un_predecesseur_cache(self):
        cachee = self._creer("ARMÉE ?", project_id=self.commun.id,
                             depend_on_ids=[Command.link(self.secret_rh.id)])
        temoin = self._creer("ARMÉE", project_id=self.commun.id,
                             depend_on_ids=[Command.link(self.lisible.id)])
        self.env.invalidate_all()
        cachee.depend_on_ids
        assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre).create({
            "project_id": self.commun.id, "arm_roots": False, "arm_network": True,
            "arm_parents": False})
        assistant.action_preview()
        armees = assistant.line_ids.task_id
        self.assertNotIn(cachee, armees, "un prédécesseur caché ne fait pas armer")
        self.assertIn(temoin, armees, "TÉMOIN")

    # ------------------------------------------- troisième tour de la relecture
    def test_mb_l_admissibilite_vaut_aussi_pour_qui_lit_tout(self):
        """Mutant MB : un gestionnaire LIT la tâche RH. S'il calculait depuis elle, la
        date écrite fuirait vers tous les lecteurs du projet commun."""
        self.assertTrue(self._lit(self.gestionnaire, self.secret_rh))
        tache = self._creer("CALCULÉE par le gestionnaire", project_id=self.commun.id,
                            date_deadline=PASSE, bf_schedule_mode="computed",
                            bf_schedule_offset=0, bf_schedule_unit="days",
                            depend_on_ids=[Command.link(self.secret_rh.id)])
        valeur, _s, motif = tache.with_user(self.gestionnaire)._bf_schedule_calculer()
        self.assertFalse(valeur, "la date RH ne doit pas sortir, même lue par le gestionnaire")
        self.assertIn("suiveurs", motif)
        tache.depend_on_ids = [Command.link(self.lisible.id)]
        self.assertEqual(str(tache.with_user(self.gestionnaire)._bf_schedule_calculer()[0]),
                         PLUS_TARD, "TÉMOIN")

    def test_mi_la_societe_comparee_est_celle_de_la_tache(self):
        """Mutant MI : comparer à `env.company` admettait une source de la société
        courante pour une tâche d'une AUTRE société."""
        autre = self.env["res.company"].create({"name": "Conf : société de la cible"})
        projet_autre = self.env["project.project"].with_company(autre).create({
            "name": "Conf : projet de la cible", "company_id": autre.id,
            "privacy_visibility": "employees"})
        courante = self.env.company
        projet_courant = self.env["project.project"].create({
            "name": "Conf : projet de la société courante", "company_id": courante.id,
            "privacy_visibility": "employees"})
        source = self._creer("SOURCE société courante", project_id=projet_courant.id,
                             company_id=courante.id, date_deadline=PLUS_TARD)
        cible = self._creer("CIBLE autre société", project_id=projet_autre.id,
                            company_id=autre.id, date_deadline=PASSE,
                            bf_schedule_mode="computed", bf_schedule_offset=0,
                            bf_schedule_unit="days",
                            depend_on_ids=[Command.link(source.id)])
        self.assertEqual((cible.company_id, source.company_id, self.env.company),
                         (autre, courante, courante))
        self.assertFalse(cible._bf_schedule_calculer()[0])
        temoin = self._creer("SOURCE autre société", project_id=projet_autre.id,
                             company_id=autre.id, date_deadline=PLUS_TARD)
        cible.depend_on_ids = [Command.set([temoin.id])]
        self.assertEqual(str(cible._bf_schedule_calculer()[0]), PLUS_TARD,
                         "TÉMOIN : même société que la cible")

    def _ouvrir_a_froid(self, tache):
        """Lire « Calculée depuis » comme le membre, cache vide (fiche ouverte)."""
        self.env.invalidate_all()
        try:
            return tache.with_user(self.membre).read(["bf_schedule_source_id"])[0]
        except AccessError as erreur:
            self.fail("la fiche ne s'ouvre plus (AccessError à cache froid) : %s" % erreur)

    def test_e1_parent_cache_a_froid(self):
        """E1 : sans la garde de lisibilité, la règle lisait le PROJET du parent
        caché : AccessError à cache froid, la fiche ne s'ouvrait plus."""
        tache = self._creer("ENFANT d'un parent caché", project_id=self.commun.id,
                            display_in_project=True, bf_schedule_mode="computed",
                            bf_schedule_origin="parent_end", bf_schedule_offset=0,
                            bf_schedule_unit="days", parent_id=self.secret_rh.id)
        self.assertFalse(self._ouvrir_a_froid(tache)["bf_schedule_source_id"])
        temoin = self._creer("ENFANT d'un parent lisible", project_id=self.commun.id,
                             bf_schedule_mode="computed", bf_schedule_origin="parent_end",
                             bf_schedule_offset=0, bf_schedule_unit="days",
                             parent_id=self.lisible.id)
        self.assertEqual(self._ouvrir_a_froid(temoin)["bf_schedule_source_id"][0],
                         self.lisible.id)

    def test_e2_jalon_cache_a_froid(self):
        """E2 : même chose pour un jalon que la personne ne lit pas."""
        jalon = self.env["project.milestone"].create({
            "name": "JALON-RH froid", "project_id": self.rh.id, "deadline": "2026-11-03"})
        tache = self._suivie_dans_rh("SUIVIE au jalon", milestone_id=jalon.id,
                                     bf_schedule_mode="computed",
                                     bf_schedule_origin="milestone",
                                     bf_schedule_offset=0, bf_schedule_unit="days")
        self.assertFalse(self._ouvrir_a_froid(tache)["bf_schedule_source_id"])

    def test_a5_motif_et_armement_sans_source_admissible(self):
        """A-5 : un prédécesseur daté mais non admissible (projet « suiveurs » dont le
        membre est suiveur, donc LISIBLE) : motif juste, et l'assistant n'arme pas."""
        suiveurs = self.env["project.project"].create({
            "name": "Conf : suiveurs dont le membre est suiveur",
            "privacy_visibility": "followers", "allow_task_dependencies": True})
        suiveurs.message_subscribe(partner_ids=self.membre.partner_id.ids)
        amont = self._creer("AMONT suiveurs", project_id=suiveurs.id,
                            date_deadline=PLUS_TARD)
        self.assertTrue(self._lit(self.membre, amont))
        aval = self._creer("AVAL commun", project_id=self.commun.id,
                           depend_on_ids=[Command.link(amont.id)])
        temoin = self._creer("AVAL commun témoin", project_id=self.commun.id,
                             depend_on_ids=[Command.link(self.lisible.id)])
        assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre).create({
            "project_id": self.commun.id, "arm_roots": False, "arm_network": True,
            "arm_parents": False})
        assistant.action_preview()
        armees = assistant.line_ids.task_id
        self.assertNotIn(aval, armees, "rien d'où partir : pas d'armement")
        self.assertIn(temoin, armees, "TÉMOIN")
        aval.write({"bf_schedule_mode": "computed", "bf_schedule_offset": 0,
                    "bf_schedule_unit": "days"})
        _v, _s, motif = aval.with_user(self.membre)._bf_schedule_calculer()
        self.assertIn("suiveurs", motif)
        self.assertNotIn("aucun prédécesseur", motif)

    def test_n8_une_racine_se_lit_sans_le_predecesseur_cache(self):
        """N8 (4e tour) : depuis A-5, l'armement « réseau » passe par l'admissibilité ; le
        filtre de lisibilité de l'assistant compte encore pour les RACINES. Une tâche dont
        le seul prédécesseur est caché est une racine pour la personne qui arme."""
        racine = self._creer("RACINE pour le membre", project_id=self.commun.id,
                             depend_on_ids=[Command.link(self.secret_rh.id)])
        self._creer("SUITE", project_id=self.commun.id,
                    depend_on_ids=[Command.link(racine.id)])
        temoin = self._creer("RACINE évidente", project_id=self.commun.id)
        self._creer("SUITE témoin", project_id=self.commun.id,
                    depend_on_ids=[Command.link(temoin.id)])
        self.env.invalidate_all()
        racine.depend_on_ids        # cache chargé en superutilisateur
        assistant = self.env["bf.task.schedule.wizard"].with_user(self.membre).create({
            "project_id": self.commun.id, "arm_roots": True, "arm_network": False,
            "arm_parents": False})
        assistant.action_preview()
        armees = assistant.line_ids.task_id
        self.assertIn(racine, armees, "le prédécesseur caché ne doit pas compter")
        self.assertIn(temoin, armees, "TÉMOIN")
