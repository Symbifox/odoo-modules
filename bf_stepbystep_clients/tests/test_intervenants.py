"""Les intervenants d'un mandat (18.0.2.16.0).

Ce qui compte : la liste groupée par intervenant donne le tableau d'équité
(nombre de mandats, heures, dernière attribution) ; une personne ne tient pas
deux fois le même rôle dans un mandat, mais peut en tenir deux ; la copie d'un
gabarit repart sans intervenants ; on les lit comme le projet et seul un
administrateur de projets les écrit ; attribuer n'ouvre aucun accès.
"""
from datetime import date

from lxml import etree

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestIntervenants(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partenaire = cls.env["res.partner"]
        cls.alix = Partenaire.create({"name": "Alix Essai"})
        cls.benoit = Partenaire.create({"name": "Benoît Essai"})
        cls.louise = Partenaire.create({"name": "Louise Essai"})
        Projet = cls.env["project.project"]
        cls.m1 = Projet.create({"name": "Mandat un", "privacy_visibility": "employees"})
        cls.m2 = Projet.create({"name": "Mandat deux", "privacy_visibility": "employees"})
        cls.m3 = Projet.create({"name": "Mandat trois", "privacy_visibility": "employees"})
        cls.Ligne = cls.env["bf.progression.assignment"]

    def _ligne(self, projet, personne, role="expert", heures=6.0, quand=date(2026, 12, 1)):
        return self.Ligne.create({"project_id": projet.id, "partner_id": personne.id,
                                  "role": role, "hours": heures, "date_assigned": quand})

    # ------------------------------------------------------------------ le tableau d'équité

    def _equite(self, personne, role="expert", Modele=None):
        # `is None`, pas `or` : un modèle est un recordset VIDE, donc faux, et
        # `Modele or …` retombait sur le superusager au lieu de l'usager visé.
        if Modele is None:
            Modele = self.env["bf.progression.assignment.equity"]
        Modele.flush_model()
        return Modele.search([("partner_id", "=", personne.id), ("role", "=", role)])

    def test_le_tableau_compte_des_mandats_distincts(self):
        self._ligne(self.m1, self.alix, heures=5.0, quand=date(2026, 12, 8))
        self._ligne(self.m2, self.alix, heures=5.0, quand=date(2026, 12, 11))
        # Louise experte ET aviseure du même mandat : un mandat, pas deux.
        self._ligne(self.m3, self.louise, role="expert", heures=5.0, quand=date(2026, 12, 13))
        self._ligne(self.m3, self.louise, role="advisor", heures=1.0, quand=date(2026, 12, 13))
        self.env.flush_all()
        alix = self._equite(self.alix)
        self.assertEqual(len(alix), 1)
        self.assertEqual(alix.mandate_count, 2)
        self.assertEqual(alix.hours, 10.0)
        # La DERNIÈRE attribution, pas la première : c'est ce que regarde le comité.
        self.assertEqual(alix.last_assigned, date(2026, 12, 11))
        self.assertEqual(self._equite(self.louise).mandate_count, 1)
        self.assertEqual(self._equite(self.louise, "advisor").hours, 1.0)

    def test_un_doublon_laisse_par_une_fusion_compte_un_seul_mandat(self):
        # La fusion de contacts réécrit la clé en SQL, sans contrainte Python :
        # deux fiches d'une même personne au même mandat laissent deux lignes
        # du même rôle. Le tableau compte un mandat, pas deux.
        ligne = self._ligne(self.m1, self.alix, heures=5.0)
        doublon = self._ligne(self.m1, self.benoit, heures=5.0)
        self.env.flush_all()
        self.env.cr.execute("UPDATE bf_progression_assignment SET partner_id = %s WHERE id = %s",
                            (self.alix.id, doublon.id))
        self.env.invalidate_all()
        self.assertEqual(self.Ligne.search_count(
            [("project_id", "=", self.m1.id), ("partner_id", "=", self.alix.id)]), 2)
        alix = self._equite(self.alix)
        self.assertEqual(alix.mandate_count, 1)
        self.assertEqual(alix.hours, 10.0)
        self.assertTrue(ligne.exists())

    def test_le_tableau_ne_montre_que_des_champs_ordinaires(self):
        # Le client web n'agrège pas une date dans l'en-tête d'un groupe : la
        # dernière attribution doit être une COLONNE de la ligne, pas un agrégat.
        vue = self.env.ref("bf_stepbystep_clients.bf_progression_assignment_equity_list")
        for champ in ("partner_id", "role", "mandate_count", "hours", "last_assigned"):
            self.assertIn(f'name="{champ}"', vue.arch)
        self.assertEqual(
            self.env["bf.progression.assignment.equity"]._fields["last_assigned"].type, "date")

    def test_l_action_s_ouvre_sur_les_experts(self):
        self._ligne(self.m1, self.alix, role="expert")
        self._ligne(self.m1, self.louise, role="advisor")
        self.env.flush_all()
        action = self.env.ref("bf_stepbystep_clients.bf_progression_assignment_equity_action")
        self.assertTrue(safe_eval(action.context).get("search_default_role_expert"))
        # Le domaine que le filtre applique VRAIMENT, lu dans la vue de recherche.
        arch = etree.fromstring(action.search_view_id.arch)
        domaine = safe_eval(arch.xpath("//filter[@name='role_expert']")[0].get("domain"))
        lues = self.env["bf.progression.assignment.equity"].search(
            domaine + [("partner_id", "in", (self.alix | self.louise).ids)])
        self.assertEqual(lues.partner_id, self.alix)

    def test_le_tableau_est_reserve_aux_administrateurs_de_projets(self):
        self._ligne(self.m1, self.alix)
        self.env.flush_all()
        usager = new_test_user(self.env, login="usager_equite",
                               groups="project.group_project_user")
        with self.assertRaises(AccessError):
            self.env["bf.progression.assignment.equity"].with_user(usager).search([])
        chef = new_test_user(self.env, login="chef_equite",
                             groups="project.group_project_manager")
        self.assertTrue(self._equite(
            self.alix, Modele=self.env["bf.progression.assignment.equity"].with_user(chef)))

    def test_le_tableau_d_une_autre_societe_est_cache(self):
        ici = self.env.company
        ailleurs = self.env["res.company"].create({"name": "Société de l'équité"})
        voisin = self.env["project.project"].with_company(ailleurs).create(
            {"name": "Mandat voisin", "company_id": ailleurs.id})
        self._ligne(voisin, self.benoit)
        self.env.flush_all()
        chef = new_test_user(self.env, login="chef_equite_societe",
                             groups="project.group_project_manager",
                             company_id=ici.id, company_ids=[(6, 0, ici.ids)])
        Equite = self.env["bf.progression.assignment.equity"]
        self.assertTrue(self._equite(self.benoit, Modele=Equite))
        self.assertFalse(self._equite(self.benoit, Modele=Equite.with_user(chef)))

    # ------------------------------------------------------------------ les rôles

    def test_deux_roles_pour_une_meme_personne(self):
        self._ligne(self.m1, self.louise, role="expert", heures=5.0)
        self._ligne(self.m1, self.louise, role="advisor", heures=1.0)
        self.assertEqual(len(self.m1.progression_assignment_ids), 2)

    def test_le_meme_role_deux_fois_est_refuse(self):
        self._ligne(self.m1, self.alix)
        with self.assertRaises(ValidationError):
            self._ligne(self.m1, self.alix, heures=1.0)

    def test_le_doublon_par_ecriture_est_refuse_aussi(self):
        self._ligne(self.m1, self.alix, role="expert")
        aviseur = self._ligne(self.m1, self.alix, role="advisor")
        with self.assertRaises(ValidationError):
            aviseur.role = "expert"

    def test_le_meme_role_dans_un_autre_mandat_passe(self):
        self._ligne(self.m1, self.alix)
        self._ligne(self.m2, self.alix)
        self.assertEqual(self.Ligne.search_count([("partner_id", "=", self.alix.id)]), 2)

    def test_des_heures_negatives_sont_refusees(self):
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self._ligne(self.m1, self.alix, heures=-1.0)

    def test_la_date_d_attribution_a_un_defaut(self):
        ligne = self.Ligne.create({"project_id": self.m1.id, "partner_id": self.alix.id})
        self.assertTrue(ligne.date_assigned)
        self.assertEqual(ligne.role, "expert")

    # ------------------------------------------------------------------ le mandat

    def test_la_copie_d_un_gabarit_repart_sans_intervenants(self):
        self._ligne(self.m1, self.alix)
        copie = self.m1.copy()
        self.assertFalse(copie.progression_assignment_ids)
        self.assertEqual(len(self.m1.progression_assignment_ids), 1)

    def test_supprimer_le_mandat_supprime_ses_lignes(self):
        ligne = self._ligne(self.m1, self.alix)
        self.m1.unlink()
        self.assertFalse(ligne.exists())

    def test_une_fiche_attribuee_ne_se_supprime_pas(self):
        self._ligne(self.m1, self.alix)
        # `restrict` : la clé étrangère refuse ; l'assertRaises d'Odoo ne prend
        # qu'une classe, pas un tuple.
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.alix.unlink()

    def test_attribuer_n_ouvre_aucun_acces(self):
        self._ligne(self.m1, self.alix)
        self.assertNotIn(self.alix, self.m1.message_partner_ids)
        self.assertNotIn(self.alix, self.m1.collaborator_ids.partner_id)

    def test_un_contact_d_une_autre_societe_est_refuse(self):
        ailleurs = self.env["res.company"].create({"name": "Société du contact"})
        etranger = self.env["res.partner"].create({"name": "Contact d'ailleurs",
                                                   "company_id": ailleurs.id})
        self.m1.company_id = self.env.company
        with self.assertRaises(ValidationError):
            self._ligne(self.m1, etranger)
        # Un contact partagé (sans société) passe.
        self._ligne(self.m1, self.alix)
        # Un contact de la société du mandat passe.
        maison = self.env["res.partner"].create({"name": "Contact maison",
                                                 "company_id": self.env.company.id})
        self._ligne(self.m1, maison)

    def test_un_mandat_sans_societe_accepte_tout_contact(self):
        # `check_company` exigeait un contact sans société : un contact rattaché
        # à une société (celui d'un usager interne, souvent) était refusé.
        sans = self.env["project.project"].create({"name": "Mandat sans société",
                                                   "company_id": False})
        maison = self.env["res.partner"].create({"name": "Contact d'une société",
                                                 "company_id": self.env.company.id})
        self._ligne(sans, maison)
        self.assertEqual(len(sans.progression_assignment_ids), 1)

    def test_le_champ_du_projet_est_reserve_aux_usagers_de_projet(self):
        champ = self.env["project.project"]._fields["progression_assignment_ids"]
        self.assertEqual(champ.groups, "project.group_project_user")

    # ------------------------------------------------------------------ les droits

    def test_un_usager_de_projet_lit_sans_ecrire(self):
        ligne = self._ligne(self.m1, self.alix)
        usager = new_test_user(self.env, login="usager_lit",
                               groups="project.group_project_user")
        self.assertEqual(ligne.with_user(usager).partner_id, self.alix)
        with self.assertRaises(AccessError):
            ligne.with_user(usager).hours = 2.0
        with self.assertRaises(AccessError):
            self.Ligne.with_user(usager).create(
                {"project_id": self.m1.id, "partner_id": self.benoit.id})
        with self.assertRaises(AccessError):
            ligne.with_user(usager).unlink()

    def test_un_administrateur_de_projets_ecrit(self):
        chef = new_test_user(self.env, login="chef_ecrit",
                             groups="project.group_project_manager")
        ligne = self.Ligne.with_user(chef).create(
            {"project_id": self.m1.id, "partner_id": self.benoit.id, "hours": 6.0})
        ligne.with_user(chef).hours = 5.0
        self.assertEqual(ligne.hours, 5.0)
        ligne.with_user(chef).unlink()
        self.assertFalse(ligne.exists())

    def test_un_mandat_prive_cache_ses_intervenants(self):
        prive = self.env["project.project"].create(
            {"name": "Mandat privé", "privacy_visibility": "followers"})
        cachee = self._ligne(prive, self.alix)
        visible = self._ligne(self.m1, self.alix)
        usager = new_test_user(self.env, login="usager_prive",
                               groups="project.group_project_user")
        lues = self.Ligne.with_user(usager).search([("partner_id", "=", self.alix.id)])
        self.assertIn(visible, lues)
        self.assertNotIn(cachee, lues)
        # Abonné au mandat privé, il le voit.
        prive.message_subscribe(partner_ids=usager.partner_id.ids)
        lues = self.Ligne.with_user(usager).search([("partner_id", "=", self.alix.id)])
        self.assertIn(cachee, lues)

    def test_une_autre_societe_cache_ses_intervenants(self):
        ici = self.env.company
        ailleurs = self.env["res.company"].create({"name": "Société voisine"})
        voisin = self.env["project.project"].with_company(ailleurs).create(
            {"name": "Mandat voisin", "company_id": ailleurs.id,
             "privacy_visibility": "employees"})
        cachee = self._ligne(voisin, self.alix)
        self.assertEqual(cachee.company_id, ailleurs)
        usager = new_test_user(self.env, login="usager_societe",
                               groups="project.group_project_manager",
                               company_id=ici.id, company_ids=[(6, 0, ici.ids)])
        lues = self.Ligne.with_user(usager).search([("partner_id", "=", self.alix.id)])
        self.assertNotIn(cachee, lues)

    def test_la_fiche_du_mandat_s_ouvre_a_un_usager_de_projet(self):
        self._ligne(self.m1, self.alix)
        usager = new_test_user(self.env, login="usager_fiche",
                               groups="project.group_project_user")
        Projet = self.env["project.project"].with_user(usager)
        vues = Projet.get_views([(False, "form")])
        self.assertIn("progression_assignment_ids", vues["views"]["form"]["arch"])
        lu = Projet.browse(self.m1.id).web_read(
            {"progression_assignment_ids": {"fields": {"partner_id": {}, "hours": {}}}})
        self.assertEqual(lu[0]["progression_assignment_ids"][0]["hours"], 6.0)
