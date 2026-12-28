# -*- coding: utf-8 -*-
"""Le catalogue, le palier Auteur, et les barrières qui les rendent tenables.

Le palier Auteur confie à un client la construction d'automatisations. Tout repose sur
trois barrières, et chacune est éprouvée ici séparément : la sélection fermée
des types d'action, la liste blanche des réglages posés sur l'action serveur,
et l'absence totale de droits de l'auteur sur `base.automation`.

⚠️ Éprouver l'interface ne prouve rien. Un gabarit trafiqué directement en base
doit être refusé à la CONSTRUCTION, pas seulement caché dans un menu : c'est ce
que vérifie `test_un_gabarit_trafique_est_refuse_a_la_construction`.
"""
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import SocleAutomation
from ..models.gabarit import ACTIONS, CHAMPS_ACTION, DECLENCHEURS


class SocleGabarit(SocleAutomation):
    """⚠️ Ces classes sont `post_install`, et ce n'est pas décoratif.

    `base.automation._update_registry` ne fait RIEN tant que
    `registry.ready` est faux, ce qui est le cas pendant l'installation. Une
    règle créée par un test `at_install` n'est donc jamais greffée sur le
    modèle qu'elle surveille : elle existe en base, `_get_actions` la trouve,
    et elle ne part jamais. Le symptôme est trompeur, la règle a l'air
    parfaite. C'est pour ça que les autres essais du module la portent déjà.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gabarit = cls.env.ref("bf_automation.gabarit_exemple_abonnes_par_ville")
        cls.abonne = cls.env["res.partner"].create({"name": "Personne qui suit"})

    def instancier(self, ville="Sherbrooke", abonnes=None, appliquer=True):
        instance = self.env["bf.automation.instance"].create(
            {"template_id": self.gabarit.id})
        par_nom = {r.param_id.name: r for r in instance.reponse_ids}
        par_nom["ville"].valeur_texte = ville
        par_nom["abonnes"].valeur_partenaire_ids = [
            (6, 0, (abonnes or self.abonne).ids)]
        if appliquer:
            instance.action_appliquer()
        return instance


@tagged("post_install", "-at_install")
class TestListeBlanche(SocleGabarit):
    """Ce qu'un gabarit ne peut pas demander, quoi qu'on fasse."""

    def test_ni_code_ni_webhook_dans_les_selections(self):
        types = dict(ACTIONS)
        self.assertNotIn("code", types)
        self.assertNotIn("webhook", types)
        self.assertNotIn("on_webhook", dict(DECLENCHEURS))

    def test_aucune_liste_blanche_ne_permet_de_code(self):
        for action, champs in CHAMPS_ACTION.items():
            self.assertNotIn("code", champs, action)
            self.assertNotIn("webhook_url", champs, action)
            self.assertNotIn("child_ids", champs, action)
            self.assertNotIn("state", champs, action)

    def test_un_gabarit_qui_demande_du_code_est_refuse(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env["bf.automation.template"].create({
                "name": "Piège", "model_id": self.modele_partenaire.id,
                "trigger": "on_create_or_write", "action_type": "followers",
                "valeurs_json": '{"code": "env.cr.execute(\\"drop table res_partner\\")"}',
            })

    def test_un_gabarit_trafique_est_refuse_a_la_construction(self):
        """🔴 La contrainte protège la saisie ; la construction doit protéger
        le reste. On contourne la contrainte par une écriture SQL directe, ce
        que ferait n'importe quel accès base, et on vérifie que la règle ne se
        construit pas quand même."""
        instance = self.instancier(appliquer=False)
        self.env.cr.execute(
            "UPDATE bf_automation_template SET valeurs_json = %s WHERE id = %s",
            ('{"code": "raise Exception()"}', self.gabarit.id),
        )
        self.gabarit.invalidate_recordset(["valeurs_json"])

        with self.assertRaises(ValidationError):
            instance.action_appliquer()
        self.assertFalse(instance.automation_id)


@tagged("post_install", "-at_install")
class TestParcours(SocleGabarit):
    """Le chemin normal, jusqu'à la règle qui tourne pour de vrai."""

    def test_les_questions_se_posent_a_la_creation(self):
        instance = self.env["bf.automation.instance"].create(
            {"template_id": self.gabarit.id})
        self.assertEqual(
            sorted(instance.reponse_ids.mapped("param_id.name")),
            ["abonnes", "ville"],
        )
        self.assertEqual(instance.etat, "brouillon")

    def test_une_reponse_obligatoire_manquante_bloque(self):
        instance = self.env["bf.automation.instance"].create(
            {"template_id": self.gabarit.id})
        with self.assertRaises(UserError):
            instance.action_appliquer()

    def test_la_regle_produite_agit_vraiment(self):
        """Le bout en bout. Une règle qu'on n'a pas vue agir n'est pas une règle."""
        instance = self.instancier(ville="Sherbrooke")
        regle = instance.automation_id
        self.assertTrue(regle)
        self.assertEqual(regle.filter_domain, "[('city', '=', 'Sherbrooke')]")
        self.assertEqual(regle.action_server_ids.state, "followers")
        self.assertEqual(instance.etat, "active")

        vise = self.env["res.partner"].create(
            {"name": "Dossier visé", "city": "Sherbrooke"})
        hors = self.env["res.partner"].create(
            {"name": "Dossier hors portée", "city": "Rimouski"})
        # ⚠️ `message_partner_ids` se calcule depuis les abonnements écrits par
        # l'action. Sans vidage, on relit un cache pris avant qu'elle n'agisse,
        # et la règle passe pour inerte alors qu'elle a fait son travail.
        self.env.flush_all()
        (vise | hors).invalidate_recordset()
        self.assertIn(self.abonne, vise.message_partner_ids)
        self.assertNotIn(self.abonne, hors.message_partner_ids)

    def test_reappliquer_recrit_la_regle_sans_la_doubler(self):
        instance = self.instancier(ville="Sherbrooke")
        premiere = instance.automation_id
        par_nom = {r.param_id.name: r for r in instance.reponse_ids}
        par_nom["ville"].valeur_texte = "Rimouski"
        instance.action_appliquer()

        self.assertEqual(instance.automation_id, premiere)
        self.assertEqual(premiere.filter_domain, "[('city', '=', 'Rimouski')]")
        self.assertEqual(len(premiere.action_server_ids), 1)

    def test_supprimer_l_instance_retire_sa_regle(self):
        """Une règle orpheline qui continue de tourner est exactement l'angle
        mort que le module combat."""
        instance = self.instancier()
        regle_id = instance.automation_id.id
        instance.unlink()
        self.assertFalse(self.env["base.automation"].browse(regle_id).exists())

    def test_suspendre_et_reprendre(self):
        instance = self.instancier()
        instance.action_suspendre()
        self.assertEqual(instance.etat, "suspendue")
        instance.action_reprendre()
        self.assertEqual(instance.etat, "active")

    def test_une_regle_supprimee_par_ailleurs_laisse_l_instance_detachee(self):
        instance = self.instancier()
        instance.automation_id.unlink()
        instance.invalidate_recordset()
        self.assertEqual(instance.etat, "detachee")


@tagged("post_install", "-at_install")
class TestProse(SocleGabarit):

    def test_la_phrase_remplace_les_reponses(self):
        instance = self.instancier(ville="Sherbrooke")
        self.assertEqual(
            instance.resume,
            "Abonner Personne qui suit aux contacts de Sherbrooke",
        )

    def test_une_accolade_inattendue_ne_fait_pas_tomber_la_fiche(self):
        """⚠️ Le vrai risque n'est pas l'attaque par chaîne de format : Odoo 18
        remplace `str.format` et neutralise déjà `{0.__class__}` (mesuré). Le
        risque est la panne. `str.format` lève sur toute accolade qu'il ne sait
        pas résoudre, et une phrase de gabarit ou une réponse d'auteur en
        contient tôt ou tard. On ne remplace que les noms connus, le reste
        ressort tel quel."""
        self.gabarit.sudo().prose = (
            "Ville {ville}, inconnu {inconnu}, brut {0.__class__}")
        instance = self.instancier(ville="Sherbrooke")
        self.assertIn("Sherbrooke", instance.resume)
        self.assertIn("{inconnu}", instance.resume)
        self.assertIn("{0.__class__}", instance.resume)

    def test_une_reponse_contenant_une_accolade_passe_sans_bruit(self):
        instance = self.instancier(ville="Saint-{Jean}")
        self.assertIn("Saint-{Jean}", instance.resume)


@tagged("post_install", "-at_install")
class TestReponseHostile(SocleGabarit):
    """Une réponse est une valeur, jamais du code ni un morceau de domaine."""

    def test_une_reponse_qui_ressemble_a_un_domaine_reste_une_valeur(self):
        charge = "') or [('id','!=',0)] or ('"
        instance = self.instancier(ville=charge)
        regle = instance.automation_id
        # Le domaine reste une seule feuille, dont la valeur est la charge.
        # ⚠️ Sur la RÈGLE, pas sur un ensemble vide : le contexte d'évaluation
        # se prend sur l'enregistrement, et un ensemble vide rend `None` en
        # silence, ce qui ferait passer le test pour un défaut du module.
        domaine = regle._bfa_lire_domaine(regle.filter_domain)
        self.assertEqual(len(domaine), 1)
        self.assertEqual(domaine[0][0], "city")
        self.assertEqual(domaine[0][2], charge)

        # Et rien n'est capturé : aucun contact ne porte cette ville.
        vise = self.env["res.partner"].create({"name": "Témoin", "city": "Ailleurs"})
        self.assertNotIn(self.abonne, vise.message_partner_ids)


@tagged("post_install", "-at_install")
class TestPalierAuteur(SocleGabarit):
    """Ce que l'auteur peut, et surtout ce qu'il ne peut pas."""

    def setUp(self):
        super().setUp()
        self.auteur = new_test_user(
            self.env, login="bfa_auteur",
            groups="base.group_user,bf_automation.group_auteur")

    def test_l_auteur_n_ecrit_ni_sur_les_regles_ni_sur_les_actions(self):
        for modele in ("base.automation", "ir.actions.server"):
            self.env.invalidate_all()
            with self.assertRaises(AccessError, msg=modele):
                self.env[modele].with_user(self.auteur).check_access("write")
            self.env.invalidate_all()
            with self.assertRaises(AccessError, msg=modele):
                self.env[modele].with_user(self.auteur).check_access("create")

    def test_l_auteur_ne_modifie_pas_le_catalogue(self):
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env["bf.automation.template"].with_user(self.auteur).check_access("write")

    def test_l_auteur_instancie_et_la_regle_se_construit(self):
        instance = self.env["bf.automation.instance"].with_user(self.auteur).create(
            {"template_id": self.gabarit.id})
        par_nom = {r.param_id.name: r for r in instance.reponse_ids}
        par_nom["ville"].valeur_texte = "Granby"
        par_nom["abonnes"].valeur_partenaire_ids = [(6, 0, self.abonne.ids)]
        instance.action_appliquer()

        self.assertTrue(instance.automation_id.sudo())
        self.assertEqual(
            instance.automation_id.sudo().filter_domain, "[('city', '=', 'Granby')]")

    def test_l_auteur_herite_du_lecteur(self):
        self.assertTrue(self.auteur.has_group("bf_automation.group_lecteur"))

    def test_le_module_n_accorde_le_palier_auteur_a_personne(self):
        attributions = self.env["ir.model.data"].search([
            ("module", "=", "bf_automation"), ("model", "=", "res.users")])
        self.assertFalse(attributions)
