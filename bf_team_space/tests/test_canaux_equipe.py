from unittest.mock import patch

from psycopg2 import IntegrityError
from psycopg2 import errors as pg_errors

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.bf_team_space.models import discuss_channel as module_canal
from odoo.addons.bf_team_space.models.discuss_channel import (
    PARAM_DEPARTEMENT,
    PARAM_PROJET,
    PARAM_SEUIL,
)


class CanauxEquipeCommun(TransactionCase):
    """Les fixtures, sans essais : les ponts et l'écran d'équipe en héritent sans
    rejouer ceux des canaux."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, no_reset_password=True, tracking_disable=True))
        cls.Canal = cls.env["discuss.channel"]
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param(PARAM_DEPARTEMENT, "True")
        icp.set_param(PARAM_PROJET, "True")
        icp.set_param(PARAM_SEUIL, "2")
        cls.societe = cls.env.company
        interne = cls.env.ref("base.group_user")

        def usager(login, groupes=interne, societe=None):
            societe = societe or cls.societe
            return cls.env["res.users"].create({
                "name": f"Essai {login}", "login": f"essai-{login}",
                "email": f"essai-{login}@example.invalid",
                "company_id": societe.id, "company_ids": [Command.set(societe.ids)],
                "groups_id": [Command.set(groupes.ids)],
            })

        cls.usager = staticmethod(usager)
        cls.a, cls.b, cls.c, cls.d = (usager(x) for x in "abcd")
        cls.admin = usager("admin", interne | cls.env.ref("base.group_system"))
        cls.portail = usager("portail", cls.env.ref("base.group_portal"))
        cls.dep = cls.env["hr.department"].create({"name": "Atelier essai", "company_id": cls.societe.id})
        Employe = cls.env["hr.employee"]
        cls.ea = Employe.create({"name": "Essai a", "user_id": cls.a.id, "department_id": cls.dep.id,
                                 "company_id": cls.societe.id})
        cls.eb = Employe.create({"name": "Essai b", "user_id": cls.b.id, "department_id": cls.dep.id,
                                 "company_id": cls.societe.id})
        cls.ec = Employe.create({"name": "Essai c", "user_id": cls.c.id, "company_id": cls.societe.id})
        cls.dep.manager_id = cls.ec
        cls._valider()

    @classmethod
    def _valider(cls):
        cls.env.flush_all()
        cls.env.cr.precommit.run()

    def canal_de(self, record):
        champ = "bf_department_id" if record._name == "hr.department" else "bf_project_id"
        return self.Canal.sudo().with_context(active_test=False).search([(champ, "=", record.id)])

    def membres(self, canal):
        return self.env["discuss.channel.member"].sudo().search([("channel_id", "=", canal.id)])


@tagged("post_install", "-at_install", "bf_team_space")
class TestCanauxEquipe(CanauxEquipeCommun):

    # ------------------------------------------------------------------ départements

    def test_canal_du_departement_naît_avec_son_equipe_et_sans_son_createur(self):
        canal = self.canal_de(self.dep)
        self.assertEqual(len(canal), 1)
        self.assertEqual(canal.channel_type, "channel")
        self.assertTrue(canal.bf_equipe_privee)
        self.assertEqual(canal.bf_equipe_source, "department")
        self.assertIn("Atelier essai", canal.name)
        membres = self.membres(canal)
        self.assertEqual(membres.partner_id, (self.a | self.b | self.c).partner_id,
                         "les employés du département et son gestionnaire, rangé ailleurs")
        self.assertTrue(all(membres.mapped("bf_equipe_geree")))
        self.assertNotIn(self.env.user.partner_id, membres.partner_id,
                         "create() inscrit l'usager courant : le canal appartient à l'équipe seule")

    def test_un_non_membre_ne_voit_ni_le_canal_ni_ses_membres(self):
        canal = self.canal_de(self.dep)
        self.assertFalse(self.Canal.with_user(self.d).search([("id", "=", canal.id)]))
        with self.assertRaises(AccessError):
            self.Canal.with_user(self.d).browse(canal.id).read(["name"])
        self.assertFalse(self.env["discuss.channel.member"].with_user(self.d).search(
            [("channel_id", "=", canal.id)]))
        with self.assertRaises(AccessError):
            self.membres(canal)[:1].with_user(self.d).read(["partner_id"])
        # Le contrôle : un membre, lui, le voit (sinon la règle refuserait tout le monde).
        self.assertEqual(self.Canal.with_user(self.a).search([("id", "=", canal.id)]), canal)
        self.assertEqual(len(self.env["discuss.channel.member"].with_user(self.a).search(
            [("channel_id", "=", canal.id)])), 3)

    def test_un_administrateur_non_membre_ne_le_voit_pas_non_plus(self):
        canal = self.canal_de(self.dep)
        self.assertFalse(self.Canal.with_user(self.admin).search([("id", "=", canal.id)]))

    def test_un_canal_ordinaire_reste_visible_de_tous_les_internes(self):
        ordinaire = self.Canal.with_user(self.a).create({"name": "Ouvert essai", "channel_type": "channel"})
        self.assertEqual(self.Canal.with_user(self.d).search([("id", "=", ordinaire.id)]), ordinaire)

    def test_personne_ne_s_inscrit_soi_meme(self):
        canal = self.canal_de(self.dep)
        with self.assertRaises(AccessError):
            self.env["discuss.channel.member"].with_user(self.d).create(
                {"channel_id": canal.id, "partner_id": self.d.partner_id.id})
        with self.assertRaises(AccessError):
            self.Canal.with_user(self.d).browse(canal.id).add_members(partner_ids=self.d.partner_id.ids)

    def test_un_fil_du_canal_d_equipe_reste_dans_l_equipe(self):
        """Un fil naît sans le drapeau, et Odoo
        l'ouvre au groupe autorisé de son parent (les internes)."""
        canal = self.canal_de(self.dep)
        fil = canal.with_user(self.a)._create_sub_channel(name="Fil essai")
        self.assertFalse(self.Canal.with_user(self.d).search([("id", "=", fil.id)]))
        self.assertFalse(self.env["discuss.channel.member"].with_user(self.d).search(
            [("channel_id", "=", fil.id)]))
        with self.assertRaises(AccessError):
            self.env["discuss.channel.member"].with_user(self.d).create(
                {"channel_id": fil.id, "partner_id": self.d.partner_id.id})
        # Le contrôle : un membre de l'équipe le voit et y entre en écrivant.
        self.assertEqual(self.Canal.with_user(self.b).search([("id", "=", fil.id)]), fil)
        self.env["discuss.channel.member"].with_user(self.b).create(
            {"channel_id": fil.id, "partner_id": self.b.partner_id.id})

    def test_le_lien_d_invitation_n_ouvre_pas_un_canal_d_equipe(self):
        """Défaut n° 3 : le lien `/chat/<id>/<uuid>` inscrit en sudo. Qui a quitté
        l'équipe, et gardé le lien, ne revient pas par lui."""
        canal = self.canal_de(self.dep)
        self.eb.department_id = False
        self._valider()
        self.assertNotIn(self.b.partner_id, self.membres(canal).partner_id)
        # En sudo, comme le contrôleur `/chat/<id>/<uuid>` : le sudo traverse les règles,
        # et `AccessError` hérite de `UserError` (sans sudo, l'essai mesurait la règle).
        with self.assertRaises(UserError) as refus:
            canal.with_user(self.b).sudo()._find_or_create_persona_for_channel(
                guest_name="Invité", timezone="UTC", country_code=False)
        self.assertNotIsInstance(refus.exception, AccessError)
        self.assertNotIn(self.b.partner_id, self.membres(canal).partner_id)
        # Le contrôle : un membre rouvre son propre lien sans erreur.
        partenaire, _invite = canal.with_user(self.a).sudo()._find_or_create_persona_for_channel(
            guest_name="Invité", timezone="UTC", country_code=False)
        self.assertEqual(partenaire, self.a.partner_id)

    def test_un_membre_du_canal_d_equipe_ouvre_le_lien_d_un_fil(self):
        """Relecture n° 2 : un membre de l'équipe, pas encore inscrit au fil, l'ouvre
        par son lien ; une non-membre, non."""
        canal = self.canal_de(self.dep)
        fil = canal.with_user(self.a)._create_sub_channel(name="Fil essai-f")
        partenaire, _invite = fil.with_user(self.b).sudo()._find_or_create_persona_for_channel(
            guest_name="Invité", timezone="UTC", country_code=False)
        self.assertEqual(partenaire, self.b.partner_id)
        with self.assertRaises(UserError):
            fil.with_user(self.d).sudo()._find_or_create_persona_for_channel(
                guest_name="Invité", timezone="UTC", country_code=False)

    def test_seul_un_administrateur_archive_un_canal_d_equipe(self):
        canal = self.canal_de(self.dep)
        with self.assertRaises(AccessError):
            canal.with_user(self.a).active = False
        # Ni n'y inscrit un groupe entier, ni ne change qui le lit.
        with self.assertRaises(AccessError):
            canal.with_user(self.a).group_ids = [Command.link(self.env.ref("base.group_user").id)]
        with self.assertRaises(AccessError):
            canal.with_user(self.a).group_public_id = self.env.ref("base.group_user")
        ordinaire = self.Canal.with_user(self.a).create({"name": "Ouvert essai-b", "channel_type": "channel"})
        ordinaire.with_user(self.a).write({"description": "toujours modifiable"})

    def test_la_source_et_la_confidentialite_ne_se_posent_pas_a_la_main(self):
        canal = self.canal_de(self.dep)
        with self.assertRaises(AccessError):
            canal.with_user(self.a).write({"bf_equipe_privee": False})
        dep2 = self.env["hr.department"].create({"name": "Vide essai"})
        with self.assertRaises(AccessError):
            self.Canal.with_user(self.d).create({
                "name": "Piège", "channel_type": "channel", "bf_department_id": dep2.id,
                "bf_equipe_source": "department"})

    def test_changer_de_departement_change_de_canal(self):
        dep2 = self.env["hr.department"].create({"name": "Quai essai"})
        self.eb.department_id = dep2
        self._valider()
        self.assertNotIn(self.b.partner_id, self.membres(self.canal_de(self.dep)).partner_id)
        self.assertFalse(self.canal_de(dep2), "une personne seule n'atteint pas le seuil de 2")
        self.env["hr.employee"].create({"name": "Essai d", "user_id": self.d.id, "department_id": dep2.id})
        self._valider()
        self.assertEqual(self.membres(self.canal_de(dep2)).partner_id, (self.b | self.d).partner_id)

    def test_le_canal_d_un_departement_compte_ses_sous_departements(self):
        sous = self.env["hr.department"].create({"name": "Sous-atelier essai", "parent_id": self.dep.id})
        self.env["hr.employee"].create({"name": "Essai d", "user_id": self.d.id, "department_id": sous.id})
        self._valider()
        self.assertIn(self.d.partner_id, self.membres(self.canal_de(self.dep)).partner_id)
        sous.parent_id = False
        self._valider()
        self.assertNotIn(self.d.partner_id, self.membres(self.canal_de(self.dep)).partner_id,
                         "détaché, le sous-département quitte le canal de son ancien parent")
        sous.parent_id = self.dep
        self._valider()
        self.assertIn(self.d.partner_id, self.membres(self.canal_de(self.dep)).partner_id)

    def test_un_membre_ajoute_a_la_main_n_est_jamais_retire(self):
        canal = self.canal_de(self.dep)
        canal.sudo()._add_members(partners=self.d.partner_id, post_joined_message=False)
        self.Canal._bf_equipe_tout_synchroniser()
        membre_d = self.membres(canal).filtered(lambda m: m.partner_id == self.d.partner_id)
        self.assertTrue(membre_d)
        self.assertFalse(membre_d.bf_equipe_geree)

    def test_qui_quitte_n_est_pas_reinscrit_tant_qu_il_reste_dans_l_equipe(self):
        canal = self.canal_de(self.dep)
        canal.with_user(self.b).action_unfollow()
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertNotIn(self.b.partner_id, self.membres(canal).partner_id)
        # Il sort de l'équipe : le retrait s'oublie ; il revient : il retrouve le canal.
        self.eb.department_id = False
        self._valider()
        self.assertNotIn(self.b.partner_id, canal.sudo().bf_equipe_retrait_partner_ids)
        self.eb.department_id = self.dep
        self._valider()
        self.assertIn(self.b.partner_id, self.membres(canal).partner_id)

    def test_retire_par_quelqu_un_d_autre_compte_comme_un_retrait(self):
        canal = self.canal_de(self.dep)
        self.membres(canal).filtered(lambda m: m.partner_id == self.a.partner_id).unlink()
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertNotIn(self.a.partner_id, self.membres(canal).partner_id)

    def test_desinstaller_ferme_les_canaux_d_equipe(self):
        """Défaut n° 8 : sans le module, ses règles tombent ; le crochet archive les
        canaux d'équipe et leurs fils, et les réserve aux administrateurs."""
        from odoo.addons.bf_team_space import uninstall_hook
        canal = self.canal_de(self.dep)
        fil = canal.with_user(self.a)._create_sub_channel(name="Fil essai-d")
        ordinaire = self.Canal.create({"name": "Ouvert essai-d", "channel_type": "channel"})
        uninstall_hook(self.env)
        # VIDER : sans, l'essai lisait le cache et ne voyait pas la contrainte du cœur
        # `sub_channel_no_group_public_id`.
        self.env.flush_all()
        self.env.invalidate_all()
        systeme = self.env.ref("base.group_system")
        self.assertFalse(canal.active)
        self.assertEqual(canal.group_public_id, systeme)
        self.assertFalse(fil.sudo().active)
        self.assertFalse(fil.sudo().group_public_id, "un fil suit le groupe de son parent")
        self.assertTrue(ordinaire.active)
        self.assertEqual(ordinaire.group_public_id, self.env.ref("base.group_user"))

    def test_un_invite_a_la_main_qui_s_en_va_n_est_pas_reinscrit(self):
        """Défaut n° 6 : invité à la main (non géré), puis entré dans l'équipe, il quitte
        le canal : son départ vaut retrait."""
        canal = self.canal_de(self.dep)
        canal.sudo()._add_members(partners=self.d.partner_id, post_joined_message=False)
        self.env["hr.employee"].create({"name": "Essai d", "user_id": self.d.id,
                                        "department_id": self.dep.id, "company_id": self.societe.id})
        self._valider()
        canal.with_user(self.d).action_unfollow()
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertNotIn(self.d.partner_id, self.membres(canal).partner_id)

    def test_la_file_ne_reprend_pas_le_contexte_de_son_premier_appelant(self):
        """Défaut n° 4 : la file ouverte par res.users (`active_test=False`) comptait
        les employés archivés ; ici l'employé a est archivé, son compte reste actif."""
        canal = self.canal_de(self.dep)
        self.c.write({"active": True})  # ouvre la file, en premier, depuis res.users
        self.ea.active = False
        self._valider()
        self.assertNotIn(self.a.partner_id, self.membres(canal).partner_id)

    def test_une_synchronisation_en_panne_ne_laisse_rien_en_base(self):
        """Défaut n° 5 : après l'annulation, rien de ce que la synchronisation avait
        écrit en mémoire ne doit finir en base."""
        canal = self.canal_de(self.dep)

        def casse(self_, *args, **kwargs):
            self_.env["discuss.channel"].sudo().browse(canal.id).name = "Fantôme essai"
            raise ValueError("panne simulée")
        with patch.object(type(self.Canal), "_bf_equipe_synchroniser", casse), \
                self.assertLogs(module_canal.__name__, level="ERROR"):
            self.ec.department_id = self.dep
            self._valider()
        self.env.flush_all()
        self.env.cr.execute("SELECT name FROM discuss_channel WHERE id = %s", [canal.id])
        self.assertNotEqual(self.env.cr.fetchone()[0], "Fantôme essai")

    def test_passer_au_portail_par_la_fiche_usager(self):
        """Défaut n° 7 : la fiche écrit les groupes réifiés (`sel_groups_*`)."""
        canal = self.canal_de(self.dep)
        cle = next((k for k in self.env["res.users"].fields_get()
                    if k.startswith("sel_groups_")
                    and str(self.env.ref("base.group_portal").id) in k.split("_")), None)
        if not cle:
            self.skipTest("pas de sélection Interne/Portail sur cette base")
        self.a.write({cle: self.env.ref("base.group_portal").id})
        self.assertTrue(self.a.share)
        self._valider()
        self.assertNotIn(self.a.partner_id, self.membres(canal).partner_id)

    def test_employe_archive_et_usager_desactive_sortent_du_canal(self):
        canal = self.canal_de(self.dep)
        self.ea.active = False
        self.c.active = False
        self._valider()
        self.assertEqual(self.membres(canal).partner_id, self.b.partner_id)

    def test_usager_passe_au_portail_sort_du_canal(self):
        canal = self.canal_de(self.dep)
        self.a.groups_id = [Command.set(self.env.ref("base.group_portal").ids)]
        self._valider()
        self.assertNotIn(self.a.partner_id, self.membres(canal).partner_id)

    def test_departement_archive_puis_rallume(self):
        canal = self.canal_de(self.dep)
        self.dep.active = False
        self._valider()
        self.assertFalse(canal.active)
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertFalse(canal.active, "la passe de nuit ne rallume rien")
        self.dep.active = True
        self._valider()
        self.assertTrue(canal.active)
        self.assertEqual(len(self.canal_de(self.dep)), 1, "le même canal revient, pas un second")

    def _enregistrer_reglages(self, **vals):
        """`set_values` réel pour notre classe ; la suite de la chaîne (les autres
        modules, dont OnlyOffice qui appelle son serveur) est remplacée par la seule
        écriture de nos paramètres."""
        reglages = self.env["res.config.settings"].create({})
        reglages.update(vals)
        mro = type(reglages).__mro__
        rang = next(i for i, c in enumerate(mro)
                    if c.__module__ == "odoo.addons.bf_team_space.models.res_config_settings")
        icp = self.env["ir.config_parameter"].sudo()

        def suite(rec):
            for champ, param in (("bf_equipe_canaux_departement", PARAM_DEPARTEMENT),
                                 ("bf_equipe_canaux_projet", PARAM_PROJET),
                                 ("bf_equipe_seuil", PARAM_SEUIL)):
                icp.set_param(param, rec[champ])
        with patch.object(mro[rang + 1], "set_values", suite, create=True):
            reglages.set_values()

    def test_un_canal_archive_a_la_main_ne_revient_pas_la_nuit(self):
        """Mutant « rallumage sans demande » : source admissible, canal archivé par un
        administrateur ; la passe de nuit ne le rallume pas."""
        canal = self.canal_de(self.dep)
        canal.active = False
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertFalse(canal.active)
        self.ea.department_id = self.dep  # un geste ordinaire ne le rallume pas non plus
        self.ec.department_id = self.dep
        self._valider()
        self.assertFalse(canal.active)

    def test_reglage_eteint_archive_et_rallume_rend_le_canal(self):
        canal = self.canal_de(self.dep)
        self._enregistrer_reglages(bf_equipe_canaux_departement=False)
        self.assertFalse(canal.active)
        self.assertFalse(self.env["res.config.settings"].create({}).bf_equipe_canaux_departement)
        self._enregistrer_reglages(bf_equipe_canaux_departement=True)
        self.assertTrue(canal.active)

    def test_la_case_du_projet_suit_le_reglage(self):
        """18.0.1.1.1 : la case « Canal d'équipe » sort de la vue servie quand les canaux
        par projet sont éteints (les vidéos filmées ne la montrent pas), et y revient
        quand on les rallume ; le groupe ne s'accorde qu'aux internes."""
        vue = self.env.ref("project.edit_project").id
        groupe = self.env.ref("bf_team_space.group_canal_projet")

        def case_visible(usager):
            arch = self.env["project.project"].with_user(usager).get_view(vue, "form")["arch"]
            return 'name="bf_canal_equipe"' in arch

        self._enregistrer_reglages(bf_equipe_canaux_projet=False)
        self.assertFalse(case_visible(self.admin))
        self.assertNotIn(self.a, groupe.users)
        self._enregistrer_reglages(bf_equipe_canaux_projet=True)
        self.assertTrue(case_visible(self.admin))
        self.assertIn(self.a, groupe.users)
        self.assertNotIn(self.portail, groupe.users)
        neuf = self.usager("neuf")
        self.assertIn(neuf, groupe.users, "un interne créé après le réglage a la case")
        self._enregistrer_reglages(bf_equipe_canaux_departement=False)
        self.assertTrue(case_visible(self.admin), "éteindre les départements ne touche pas la case")
        self._enregistrer_reglages(bf_equipe_canaux_projet=False)
        self.assertFalse(case_visible(self.admin))
        self.assertNotIn(neuf, groupe.users)

    def test_renommer_le_departement_renomme_le_canal(self):
        self.dep.name = "Fonderie essai"
        self.assertIn("Fonderie essai", self.canal_de(self.dep).name)

    def test_le_nom_s_ecrit_dans_la_langue_de_la_maison(self):
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.skipTest("fr_CA inactif sur cette base")
        self.societe.partner_id.lang = "fr_CA"
        dep = self.env["hr.department"].with_context(lang="en_US").create(
            {"name": "Langue essai", "company_id": self.societe.id})
        self.ea.with_context(lang="en_US").department_id = dep
        self.eb.with_context(lang="en_US").department_id = dep
        self._valider()
        self.assertEqual(self.canal_de(dep).name, "Équipe · Langue essai")

    def test_la_synchronisation_est_idempotente_et_le_canal_unique(self):
        canal = self.canal_de(self.dep)
        avant = self.membres(canal)
        self.Canal._bf_equipe_tout_synchroniser()
        self.Canal._bf_equipe_tout_synchroniser()
        self.assertEqual(self.canal_de(self.dep), canal)
        self.assertEqual(self.membres(canal), avant)
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.Canal.sudo().create({"name": "Double", "channel_type": "channel",
                                      "bf_equipe_source": "department", "bf_department_id": self.dep.id})

    def test_departement_supprime_son_canal_est_archive(self):
        dep = self.env["hr.department"].create({"name": "Éphémère essai"})
        self.ea.department_id = dep
        self.eb.department_id = dep
        self._valider()
        canal = self.canal_de(dep)
        self.ea.department_id = self.eb.department_id = False
        dep.unlink()
        self.assertFalse(canal.active)
        self.assertTrue(canal.exists(), "les messages restent")

    def test_la_societe_de_la_source_borne_l_equipe(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_SEUIL, "1")
        autre = self.env["res.company"].create({"name": "Autre essai"})
        e = self.usager("e", societe=autre)
        dep = self.env["hr.department"].create({"name": "Filiale essai", "company_id": autre.id})
        self.env["hr.employee"].create({"name": "Essai e", "user_id": e.id, "department_id": dep.id,
                                        "company_id": autre.id})
        # Gestionnaire rangé dans l'autre société, mais son usager n'y a pas accès.
        dep.manager_id = self.ec
        self._valider()
        self.assertEqual(self.membres(self.canal_de(dep)).partner_id, e.partner_id)

    def test_une_erreur_de_synchronisation_ne_bloque_pas_le_geste(self):
        def casse(*args, **kwargs):
            raise ValueError("panne simulée")
        with patch.object(type(self.Canal), "_bf_equipe_synchroniser", casse), \
                self.assertLogs(module_canal.__name__, level="ERROR"):
            self.ec.department_id = self.dep
            self._valider()
        self.assertEqual(self.ec.department_id, self.dep)

    def test_une_collision_remonte_pour_que_la_requete_soit_rejouee(self):
        def collision(*args, **kwargs):
            raise pg_errors.SerializationFailure("could not serialize access")
        with patch.object(type(self.Canal), "_bf_equipe_synchroniser", collision), \
                self.assertRaises(pg_errors.SerializationFailure):
            self.ec.department_id = self.dep
            self._valider()

    def test_une_source_en_panne_n_arrete_pas_les_autres(self):
        """Relecture n° 2 : un point par source ; une panne n'emporte ni les autres
        sources ni les notifications du bus de ce qui a été annulé."""
        dep2 = self.env["hr.department"].create({"name": "Atelier essai-b", "company_id": self.societe.id})
        vrai = type(self.Canal)._bf_equipe_tenir

        def tenir(self_, source, enregistrement, *args, **kwargs):
            if enregistrement == self.dep:
                self_.env["bus.bus"]._sendone("essai-annule", "test", {})
                raise ValueError("panne simulée")
            return vrai(self_, source, enregistrement, *args, **kwargs)
        self.ed = self.env["hr.employee"].create({"name": "Essai d", "user_id": self.d.id,
                                                  "department_id": dep2.id, "company_id": self.societe.id})
        self.ec.department_id = dep2
        with patch.object(type(self.Canal), "_bf_equipe_tenir", tenir), \
                self.assertLogs(module_canal.__name__, level="ERROR"):
            self.env.flush_all()
            self.Canal._bf_equipe_vider_file()
        self.assertEqual(self.membres(self.canal_de(dep2)).partner_id, (self.c | self.d).partner_id)
        en_attente = self.env.cr.precommit.data.get("bus.bus.values") or []
        self.assertFalse([v for v in en_attente if "essai-annule" in v["channel"]])

    def test_rien_sans_le_reglage(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_DEPARTEMENT, "False")
        dep = self.env["hr.department"].create({"name": "Éteint essai"})
        self.ea.department_id = dep
        self.eb.department_id = dep
        self._valider()
        self.assertFalse(self.canal_de(dep))

    # ------------------------------------------------------------------ projets

    def _projet(self, **vals):
        projet = self.env["project.project"].create({"name": "Chantier essai", "user_id": self.a.id, **vals})
        self._valider()
        return projet

    def test_equipe_du_projet_responsable_assignes_ouverts_abonnes_internes(self):
        projet = self._projet()
        self.assertFalse(self.canal_de(projet), "le responsable seul n'atteint pas le seuil")
        Tache = self.env["project.task"]
        ouverte = Tache.create({"name": "Ouverte", "project_id": projet.id, "user_ids": [Command.set(self.b.ids)]})
        Tache.create({"name": "Faite", "project_id": projet.id, "user_ids": [Command.set(self.c.ids)],
                      "state": "1_done"})
        projet.message_subscribe(partner_ids=(self.d | self.portail).partner_id.ids)
        self._valider()
        canal = self.canal_de(projet)
        self.assertEqual(self.membres(canal).partner_id, (self.a | self.b | self.d).partner_id)
        ouverte.state = "1_done"
        self._valider()
        self.assertNotIn(self.b.partner_id, self.membres(canal).partner_id)
        projet.message_unsubscribe(partner_ids=self.d.partner_id.ids)
        self._valider()
        self.assertEqual(self.membres(canal).partner_id, self.a.partner_id,
                         "sous le seuil, le canal reste et garde son équipe")

    def test_s_abonner_au_projet_suffit_pour_entrer(self):
        """Mutant « abonnés sans déclencheur » : un abonnement SEUL, dans sa propre
        transaction, fait entrer au canal (aucune tâche créée en même temps)."""
        projet = self._projet()
        self.env["project.task"].create({"name": "T", "project_id": projet.id,
                                         "user_ids": [Command.set(self.b.ids)]})
        self._valider()
        canal = self.canal_de(projet)
        projet.message_subscribe(partner_ids=self.d.partner_id.ids)
        self._valider()
        self.assertIn(self.d.partner_id, self.membres(canal).partner_id)
        projet.message_unsubscribe(partner_ids=self.d.partner_id.ids)
        self._valider()
        self.assertNotIn(self.d.partner_id, self.membres(canal).partner_id)

    def test_projet_qui_refuse_le_canal_puis_l_accepte(self):
        projet = self._projet()
        self.env["project.task"].create({"name": "T", "project_id": projet.id, "user_ids": [Command.set(self.b.ids)]})
        self._valider()
        canal = self.canal_de(projet)
        self.assertTrue(canal.active)
        projet.bf_canal_equipe = False
        self._valider()
        self.assertFalse(canal.active)
        projet.bf_canal_equipe = True
        self._valider()
        self.assertTrue(canal.active)

    def test_tache_deplacee_resynchronise_les_deux_projets(self):
        p1 = self._projet()
        p2 = self._projet(name="Autre chantier essai", user_id=self.c.id)
        tache = self.env["project.task"].create({"name": "T", "project_id": p1.id, "user_ids": [Command.set(self.b.ids)]})
        self._valider()
        self.assertIn(self.b.partner_id, self.membres(self.canal_de(p1)).partner_id)
        tache.project_id = p2
        self._valider()
        self.assertNotIn(self.b.partner_id, self.membres(self.canal_de(p1)).partner_id)
        self.assertIn(self.b.partner_id, self.membres(self.canal_de(p2)).partner_id)
