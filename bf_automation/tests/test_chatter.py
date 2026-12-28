# -*- coding: utf-8 -*-
"""Le fil de la règle : qui l'a changée, et quoi.

Deux mécanismes distincts se rencontrent ici. Le suivi des modifications
d'Odoo, qui s'applique aux champs de `base.automation` redéclarés avec
`tracking`. Et l'écho, qui va chercher sur `ir.actions.server` ce que le suivi
ne peut pas voir, parce que c'est un autre enregistrement.
"""
from datetime import timedelta

from odoo import fields

from .common import SocleAutomation


class TestSuiviRegle(SocleAutomation):
    """Le suivi des modifications sur `base.automation` elle-même."""

    def test_desactiver_une_regle_laisse_une_trace(self):
        """La question du 2026-08-28 : par qui, et quand, la règle 8 a-t-elle
        été éteinte ? Sans ce test, la réponse reste « on ne sait pas »."""
        regle = self.creer_regle()
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.active = False

        nouveaux = self.messages_apres(regle, connus)
        suivis = nouveaux.tracking_value_ids
        self.assertIn("active", suivis.mapped("field_id.name"))
        self.assertEqual(nouveaux.author_id, self.env.user.partner_id)

    def test_changer_la_condition_laisse_une_trace(self):
        regle = self.creer_regle()
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.filter_domain = "[('city', '=', 'Montréal')]"

        suivis = self.messages_apres(regle, connus).tracking_value_ids
        self.assertIn("filter_domain", suivis.mapped("field_id.name"))
        self.assertIn("Montréal", " ".join(suivis.mapped("new_value_char")))

    def test_un_champ_non_suivi_ne_dit_rien(self):
        """Le fil ne sert qu'à ce qui change la décision. La description est de
        la prose : la suivre noierait le reste."""
        regle = self.creer_regle()
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.description = "<p>Une note pour plus tard</p>"

        self.assertFalse(self.messages_apres(regle, connus).tracking_value_ids)

    def test_les_champs_redeclares_gardent_leur_definition(self):
        """⚠️ Le suivi est ajouté en redéclarant des champs calculés-stockés du
        coeur. Si la fusion des définitions perdait `compute` ou `required`, la
        règle continuerait de fonctionner en apparence et se comporterait mal
        partout ailleurs. On le vérifie plutôt que de l'espérer."""
        champs = self.env["base.automation"]._fields
        self.assertEqual(champs["trigger"].tracking, 40)
        self.assertTrue(champs["trigger"].compute)
        self.assertTrue(champs["trigger"].store)
        self.assertTrue(champs["trigger"].required)
        self.assertEqual(champs["filter_domain"].tracking, 70)
        self.assertTrue(champs["filter_domain"].compute)
        self.assertEqual(champs["model_id"].comodel_name, "ir.model")
        self.assertEqual(champs["trigger_field_ids"].comodel_name, "ir.model.fields")

    def test_le_modele_porte_bien_les_activites(self):
        """⚠️ `mail.thread` sans `mail.activity.mixin` laisse créer des
        activités invisibles, et une seule suffit à faire tomber le tableau des
        activités. Les deux mixins vont ensemble ou pas du tout."""
        modele = self.env["ir.model"]._get("base.automation")
        self.assertTrue(modele.is_mail_thread)
        self.assertTrue(modele.is_mail_activity)


class TestEchoAction(SocleAutomation):
    """L'écho de `ir.actions.server` vers le fil de la règle."""

    def test_modifier_le_code_se_voit_sans_recopier_le_code(self):
        regle = self.creer_regle(code="pass")
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.action_server_ids.write({"code": "record.write({'comment': 'x'})"})

        corps = "".join(self.messages_apres(regle, connus).mapped("body"))
        self.assertIn("Code Python", corps)
        self.assertIn("modifié", corps)
        # Le corps du code ne doit jamais atterrir dans le fil : trop long, et
        # sans intérêt pour la question posée.
        self.assertNotIn("record.write", corps)

    def test_changer_le_type_d_action_montre_les_deux_valeurs(self):
        regle = self.creer_regle(code="pass")
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.action_server_ids.write({"state": "object_write"})

        corps = "".join(self.messages_apres(regle, connus).mapped("body"))
        self.assertIn("Type d", corps)
        self.assertIn("→", corps)

    def test_ajouter_puis_retirer_une_action(self):
        regle = self.creer_regle(avec_action=False)
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        action = self.env["ir.actions.server"].create({
            "name": "Sonde : ajoutée après coup",
            "model_id": self.modele_partenaire.id,
            "base_automation_id": regle.id,
            "state": "code",
            "code": "pass",
        })
        corps = "".join(self.messages_apres(regle, connus).mapped("body"))
        self.assertIn("Action ajoutée", corps)

        connus = set(regle.message_ids.ids)
        action.unlink()
        corps = "".join(self.messages_apres(regle, connus).mapped("body"))
        self.assertIn("Action retirée", corps)

    def test_detacher_une_action_se_voit_des_deux_cotes(self):
        source = self.creer_regle(name="Source", code="pass")
        cible = self.creer_regle(name="Cible", avec_action=False)
        action = source.action_server_ids
        self.vider_suivi()
        connus_source = set(source.message_ids.ids)
        connus_cible = set(cible.message_ids.ids)

        action.write({"base_automation_id": cible.id})

        self.assertIn(
            "Action détachée",
            "".join(self.messages_apres(source, connus_source).mapped("body")),
        )
        self.assertIn(
            "Action rattachée",
            "".join(self.messages_apres(cible, connus_cible).mapped("body")),
        )

    def test_reecrire_la_meme_valeur_ne_dit_rien(self):
        """Un enregistrement de formulaire renvoie tous les champs, changés ou
        non. Sans comparaison, chaque sauvegarde poserait une fausse note."""
        regle = self.creer_regle(code="pass")
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.action_server_ids.write({"code": "pass", "state": "code"})

        self.assertFalse(self.messages_apres(regle, connus))

    def test_un_chargement_de_donnees_ne_dit_rien(self):
        """⚠️ `install_mode` est posé par `_load_records` : sans cette garde,
        chaque mise à jour d'un module livrant des règles remplirait leur fil
        de modifications qui n'en sont pas."""
        regle = self.creer_regle(code="pass")
        self.vider_suivi()
        connus = set(regle.message_ids.ids)

        regle.action_server_ids.with_context(install_mode=True).write(
            {"code": "record.write({})"}
        )

        self.assertFalse(self.messages_apres(regle, connus))

    def test_une_action_sans_regle_ne_dit_rien(self):
        """Les actions serveur ordinaires du parc ne passent pas par ici."""
        action = self.env["ir.actions.server"].create({
            "name": "Sonde : action libre",
            "model_id": self.modele_partenaire.id,
            "state": "code",
            "code": "pass",
        })
        # Rien à vérifier sur un fil, il n'y en a pas : le test tient si
        # l'écriture n'explose pas et ne cherche pas de règle inexistante.
        action.write({"code": "record.write({})"})
        self.assertFalse(action.base_automation_id)


class TestConfidentialiteJournal(SocleAutomation):
    """Ce que le journal laisse voir, et à qui.

    🔴 Le message d'une exception n'est pas écrit par nous : un `UserError`
    métier, une contrainte de base qui recopie la valeur fautive ou un
    `ValidationError` qui nomme un client y déposent des données. Vérifié le
    2026-08-28, un faux IBAN glissé dans un `UserError` se retrouvait en base
    et se lisait avec le seul groupe Utilisateur.
    """

    def test_le_message_d_exception_est_reserve_au_systeme(self):
        from odoo.exceptions import AccessError
        from odoo.tests import new_test_user

        run = self.env["bf.automation.run"].create({
            "automation_nom": "Escalade", "model_name": "res.partner",
            "etat": "echec", "erreur_type": "UserError",
            "erreur": "le client Untel doit 4 200 $",
        })
        employe = new_test_user(
            self.env, login="bfa_lecteur_journal",
            groups="base.group_user,bf_automation.group_lecteur",
        )
        self.env.flush_all()
        self.env.invalidate_all()

        # Le type reste lisible : le journal garde son utilité.
        self.assertEqual(
            self.env["bf.automation.run"].with_user(employe).browse(run.id).erreur_type,
            "UserError",
        )
        # ⚠️ Une lecture séparée, et après invalidation : le cache ORM appartient
        # à la transaction, pas à l'environnement, et une lecture antérieure
        # rendrait la valeur sans revérifier le moindre droit.
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env["bf.automation.run"].with_user(employe).browse(run.id).read(["erreur"])

    def test_une_retention_non_positive_ne_rase_pas_le_journal(self):
        """🔴 `max(1, int(brut))` faisait d'une valeur absurde une purge à un
        jour. Une valeur qu'on ne comprend pas doit ramener au défaut."""
        run = self.env["bf.automation.run"].create({
            "automation_nom": "à garder", "model_name": "res.partner",
        })
        self.env.cr.execute(
            "UPDATE bf_automation_run SET date = now() - interval '30 days' WHERE id = %s",
            (run.id,),
        )
        run.invalidate_recordset()
        for brut in ("abc", "", "-5", "0", "  "):
            self.env["ir.config_parameter"].sudo().set_param(
                "bf_automation.retention_jours", brut)
            self.env["bf.automation.run"]._purger_selon_parametre()
            self.assertTrue(
                run.exists(),
                "une rétention %r a purgé une évaluation de 30 jours" % brut,
            )

    def test_un_compteur_en_echec_ne_condamne_pas_la_transaction(self):
        """🔴 Avaler l'exception ne suffit pas : PostgreSQL a déjà avorté la
        transaction, et l'écriture métier échoue ensuite malgré le `try`."""
        self.env["bf.automation.counter"]._incrementer(999999999, considerees=1)
        # Si la transaction avait été avortée, cette lecture lèverait
        # `InFailedSqlTransaction`.
        self.assertIsInstance(self.env["res.partner"].search_count([]), int)


class TestPorteeDuGroupeLecteur(SocleAutomation):
    """Le groupe qui borne la lecture de la configuration des règles.

    Odoo réserve `base.automation` au groupe Paramètres. Le journal, l'essai et
    la gouvernance rendent lisibles les noms et les conditions des règles : les
    laisser au groupe Utilisateur défaisait ce choix du coeur sans le dire.
    Le groupe existe donc, et il n'est accordé à personne par défaut.
    """

    def setUp(self):
        super().setUp()
        from odoo.tests import new_test_user
        self.simple = new_test_user(
            self.env, login="bfa_simple", groups="base.group_user")
        self.lecteur = new_test_user(
            self.env, login="bfa_lecteur",
            groups="base.group_user,bf_automation.group_lecteur")

    def test_un_employe_ordinaire_ne_voit_ni_le_journal_ni_les_assistants(self):
        from odoo.exceptions import AccessError

        for modele in ("bf.automation.run", "bf.automation.counter",
                       "bf.automation.trace"):
            self.env.invalidate_all()
            with self.assertRaises(AccessError, msg=modele):
                self.env[modele].with_user(self.simple).search([], limit=1).read(["id"])

        regle = self.creer_regle()
        partenaire = self.env["res.partner"].create({"name": "hors portée"})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env["bf.automation.gouvernance"].with_user(self.simple).create({
                "model_id": self.modele_partenaire.id, "res_id": partenaire.id})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env["bf.automation.essai"].with_user(self.simple).create({
                "automation_id": regle.id, "res_id": partenaire.id})

    def test_le_lecteur_voit_le_journal_sans_pouvoir_ouvrir_de_trace(self):
        from odoo.exceptions import AccessError

        self.env["bf.automation.run"].create({
            "automation_nom": "R", "model_name": "res.partner"})
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertTrue(
            self.env["bf.automation.run"].with_user(self.lecteur).search_count([]))
        # ⚠️ Lire n'est pas armer : ouvrir une session de trace fait écrire le
        # détail de chaque évaluation du parc, et reste réservé au système.
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env["bf.automation.trace"].with_user(self.lecteur).create({
                "name": "trace", "date_debut": fields.Datetime.now(),
                "date_fin": fields.Datetime.now() + timedelta(hours=1)})

    def test_le_groupe_parametres_obtient_tout_d_office(self):
        """⚠️ On mesure l'APPARTENANCE effective, pas le câblage.

        Depuis le palier Auteur, Paramètres implique Auteur, qui implique Lecteur :
        l'implication est transitive, plus directe. Un test qui cherchait
        Lecteur dans `implied_ids` de Paramètres passait sur une base mise à
        jour, où l'ancienne ligne subsiste, et tombait sur une installation
        neuve. `implied_ids` s'accumule par `(4, ref)` et ne se nettoie jamais.
        """
        from odoo.tests import new_test_user
        systeme = new_test_user(
            self.env, login="bfa_systeme",
            groups="base.group_user,base.group_system")
        self.assertTrue(systeme.has_group("bf_automation.group_lecteur"))
        self.assertTrue(systeme.has_group("bf_automation.group_auteur"))

    def test_le_module_n_accorde_ce_groupe_a_personne(self):
        """⚠️ L'invariant porte sur ce que le module LIVRE, pas sur qui existe
        au moment du test : compter les porteurs ferait échouer le contrôle sur
        sa propre fixture, et le faire passer sur un locataire déjà peuplé.

        Accorder le palier libre-service est une décision d'exploitation, prise
        locataire par locataire. Le module ne la prend pas à la place de l'administrateur.
        """
        lecteur = self.env.ref("bf_automation.group_lecteur")
        attributions = self.env["ir.model.data"].search([
            ("module", "=", "bf_automation"), ("model", "=", "res.users")])
        self.assertFalse(
            attributions,
            "le module livre des attributions d'utilisateur : %s"
            % attributions.mapped("name"))
        # Le lecteur est impliqué par le groupe Paramètres et par le palier
        # Auteur, qui est lui-même un groupe du module. Rien d'autre ne doit
        # l'accorder : c'est ça, l'invariant.
        attendus = (self.env.ref("base.group_system")
                    | self.env.ref("bf_automation.group_auteur"))
        implicateurs = self.env["res.groups"].search([("implied_ids", "in", lecteur.ids)])
        self.assertFalse(
            implicateurs - attendus,
            "un groupe inattendu accorde le lecteur : %s"
            % (implicateurs - attendus).mapped("name"))
