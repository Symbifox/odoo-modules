# -*- coding: utf-8 -*-
"""Le catalogue livré : il tient, ou il se tait.

Un catalogue de gabarits qui produit des règles cassées serait pire que pas de
catalogue : la règle existe, elle a l'air correcte, et elle ne part jamais.
Chaque entrée est donc éprouvée jusqu'à la règle construite.

⚠️ Ces tests tournent aussi bien sur un banc minimal, où `project`, `crm`,
`sale` et `account` sont absents, que sur un banc chargé. Ils n'exigent pas
qu'une entrée soit chargeable : ils exigent que son sort soit COHÉRENT, chargée
et fonctionnelle, ou refusée pour un motif vérifiable.
"""
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from .common import SocleAutomation
from ..models import catalogue as module_catalogue
from ..models.catalogue import CATALOGUE
from ..models.gabarit import ACTIONS, CHAMPS_ACTION, DECLENCHEURS


@tagged("post_install", "-at_install")
class TestCatalogueForme(SocleAutomation):
    """Ce que le catalogue déclare, avant même de le charger."""

    def test_chaque_entree_est_bien_formee(self):
        codes = set()
        for e in CATALOGUE:
            self.assertNotIn(e["code"], codes, "code en double : %s" % e["code"])
            codes.add(e["code"])
            self.assertIn(e["trigger"], dict(DECLENCHEURS), e["code"])
            self.assertIn(e["action"], dict(ACTIONS), e["code"])
            interdits = set(e["valeurs"]) - CHAMPS_ACTION[e["action"]]
            self.assertFalse(interdits, "%s demande %s" % (e["code"], interdits))
            noms = {q[0] for q in e["questions"]}
            self.assertTrue(2 <= len(noms) <= 4,
                            "%s pose %s questions, la règle en veut 2 à 4"
                            % (e["code"], len(noms)))
            cites = self.env["bf.automation.template"]._renvois(e["domaine"]) \
                | self.env["bf.automation.template"]._renvois(e["valeurs"])
            self.assertFalse(cites - noms,
                             "%s renvoie à %s" % (e["code"], cites - noms))
            if e["trigger"] == "on_time":
                self.assertTrue(e.get("champ_date"),
                                "%s est temporel sans champ date" % e["code"])
            if e.get("delai_param"):
                self.assertIn(e["delai_param"], noms, e["code"])
        self.assertTrue(CATALOGUE)

    def test_aucun_declencheur_exigeant_une_valeur_de_reference(self):
        """🔴 `on_stage_set` et consorts dépendent d'un `trg_selection_field_id`
        que l'instanciation ne pose pas. Une règle bâtie dessus serait valide et
        ne partirait jamais : le pire résultat possible."""
        for interdit in ("on_stage_set", "on_state_set", "on_priority_set",
                         "on_tag_set", "on_user_set", "on_webhook", "on_change"):
            self.assertNotIn(interdit, dict(DECLENCHEURS))


@tagged("post_install", "-at_install")
class TestCatalogueChargement(SocleAutomation):

    def test_le_sort_de_chaque_entree_est_coherent(self):
        """Chargée ET fonctionnelle, ou refusée pour un motif vérifiable.

        C'est le contrôle qui tient sur les deux bancs : sur une installation
        minimale tout est refusé pour modèle absent, et c'est correct.
        """
        T = self.env["bf.automation.template"]
        T.charger_le_catalogue()
        examinees = 0
        for e in CATALOGUE:
            examinees += 1
            refus = T._catalogue_refus(e)
            gabarit = T.with_context(active_test=False).search([("code", "=", e["code"])])
            if refus:
                self.assertFalse(gabarit, "%s refusé (%s) mais posé quand même"
                                 % (e["code"], refus))
                # le motif doit être vrai : modèle réellement absent, ou champ
                # réellement manquant
                self.assertTrue(
                    e["modele"] not in self.env or "champs absents" in refus, refus)
                continue
            self.assertTrue(gabarit, "%s acceptable mais non posé" % e["code"])
            self.assertFalse(gabarit.avertissement, gabarit.avertissement)
            self.assertEqual(len(gabarit.param_ids), len(e["questions"]))
        self.assertEqual(examinees, len(CATALOGUE))

    def test_le_chargement_est_idempotent(self):
        T = self.env["bf.automation.template"]
        T.charger_le_catalogue()
        avant = T.with_context(active_test=False).search_count([])
        poses, _sautes, presents = T.charger_le_catalogue()
        self.assertFalse(poses, "un second passage a reposé %s" % poses)
        self.assertEqual(T.with_context(active_test=False).search_count([]), avant)
        self.assertTrue(presents or not [e for e in CATALOGUE if not T._catalogue_refus(e)])

    def test_un_gabarit_ajuste_a_la_main_n_est_jamais_recrit(self):
        """Le locataire qui adapte un gabarit livré doit le garder tel quel."""
        T = self.env["bf.automation.template"]
        T.charger_le_catalogue()
        gabarit = T.search([("code", "!=", False)], limit=1)
        if not gabarit:
            gabarit = T.create({
                "code": "sonde_idempotence", "name": "Sonde",
                "model_id": self.modele_partenaire.id,
                "trigger": "on_create_or_write", "action_type": "followers"})
        gabarit.write({"name": "Nom choisi par le locataire", "sequence": 999})
        T.charger_le_catalogue()
        self.assertEqual(gabarit.name, "Nom choisi par le locataire")
        self.assertEqual(gabarit.sequence, 999)

    def test_une_entree_dont_le_modele_manque_est_sautee_sans_casser(self):
        T = self.env["bf.automation.template"]
        faux = dict(CATALOGUE[0], code="sonde_modele_absent",
                    modele="modele.qui.n.existe.pas")
        self.assertIn("absent", T._catalogue_refus(faux) or "")


@tagged("post_install", "-at_install")
class TestCatalogueConstruction(SocleAutomation):
    """Chaque gabarit chargeable doit produire une règle qui tient debout."""

    def _repondre(self, instance):
        typ = self.env["mail.activity.type"].search([], limit=1)
        resp = self.env["res.users"].search([("share", "=", False)], limit=1)
        part = self.env["res.partner"].search([], limit=1)
        for r in instance.reponse_ids:
            t = r.param_id.type
            if t == "entier":
                r.valeur_entier = 3
            elif t == "texte":
                r.valeur_texte = "Sonde"
            elif t == "utilisateur":
                r.valeur_utilisateur_id = resp.id
            elif t == "activite":
                r.valeur_activite_id = typ.id
            elif t == "partenaires":
                r.valeur_partenaire_ids = [(6, 0, part.ids)]
            elif t == "selection":
                champ = r._champ_source()
                sel = self.env["ir.model.fields.selection"].search(
                    [("field_id", "=", champ.id)], limit=1)
                r.valeur_selection_id = sel.id
            elif t == "reference":
                # ⚠️ Une base neuve n'a pas forcément d'enregistrement du modèle
                # visé : sans en créer un, la réponse reste vide et le parcours
                # échoue sur « il manque une réponse », ce qui ressemble à un
                # défaut du gabarit alors que c'est le décor qui manque.
                champ = r._champ_source()
                cible = self.env[champ.relation].search([], limit=1)
                if not cible:
                    cible = self.env[champ.relation].create({"name": "Sonde catalogue"})
                r.valeur_reference = "%s,%s" % (champ.relation, cible.id)

    def test_chaque_gabarit_chargeable_produit_une_regle_applicable(self):
        T = self.env["bf.automation.template"]
        T.charger_le_catalogue()
        gabarits = T.search([("code", "!=", False)])
        construits = 0
        for gabarit in gabarits:
            entree = next(e for e in CATALOGUE if e["code"] == gabarit.code)
            instance = self.env["bf.automation.instance"].create(
                {"template_id": gabarit.id})
            self._repondre(instance)
            instance.action_appliquer()
            regle = instance.automation_id.sudo()
            self.assertTrue(regle, gabarit.code)
            construits += 1

            # le domaine construit doit être applicable au modèle visé
            domaine = regle._bfa_lire_domaine(regle.filter_domain)
            self.env[regle.model_name].search_count(domaine or [])

            # les réglages du déclencheur doivent refléter la déclaration
            attendus = [n.strip() for n in (entree.get("champs_surveilles") or "").split(",") if n.strip()]
            self.assertEqual(sorted(regle.trigger_field_ids.mapped("name")),
                             sorted(attendus), gabarit.code)
            if entree.get("champ_date"):
                self.assertEqual(regle.trg_date_id.name, entree["champ_date"], gabarit.code)
            if entree.get("delai_param"):
                signe = -1 if entree.get("delai_avant") else 1
                self.assertEqual(regle.trg_date_range, signe * 3, gabarit.code)

            # ⚠️ L'action doit porter le type déclaré. On ne contrôle PAS que
            # `code` soit vide : Odoo y met un bloc de commentaires d'aide par
            # défaut sur toute action serveur, quel que soit son type. Ce texte
            # est inerte tant que `state` ne vaut pas `code`, et l'exiger vide
            # ferait échouer le test sur du code parfaitement sain.
            action = regle.action_server_ids
            self.assertEqual(action.state, entree["action"], gabarit.code)
            self.assertNotIn(action.state, ("code", "webhook"), gabarit.code)
            self.assertFalse(action.webhook_url, gabarit.code)
            self.assertFalse(action.child_ids, gabarit.code)

        self.assertEqual(construits, len(gabarits))


@tagged("post_install", "-at_install")
class TestSeuilObservations(SocleAutomation):
    """🔴 « Sans effet » sur une seule observation ne veut rien dire."""

    def test_une_seule_evaluation_ne_suffit_pas_a_declarer_morte(self):
        """Vécu en production le 2026-08-29, quinze minutes après l'installation :
        une règle saine dont la condition ne s'était pas encore présentée était
        signalée sans effet sur UNE évaluation. Le défaut était dans le
        détecteur, pas dans la règle."""
        regle = self.creer_regle(name="Jeune", code="pass")
        self.env["bf.automation.counter"]._incrementer(regle.id, considerees=1)
        # ⚠️ Le calcul lit un AUTRE modèle : invalider la règle seule laisse la
        # ligne de compteur en cache.
        self.env.invalidate_all()
        self.assertFalse(regle.bfa_morte)

    def test_au_dela_du_seuil_le_signal_compte(self):
        from ..models.automation import SEUIL_OBSERVATIONS
        regle = self.creer_regle(name="Éprouvée", code="pass")
        self.env["bf.automation.counter"]._incrementer(
            regle.id, considerees=SEUIL_OBSERVATIONS)
        self.env.invalidate_all()
        self.assertTrue(regle.bfa_morte)

    def test_l_absence_d_action_reste_une_certitude_immediate(self):
        """Aucun échantillon n'est nécessaire : une règle sans action serveur
        ne peut rien faire, et ça se sait dès la première seconde."""
        regle = self.creer_regle(name="Coquille", avec_action=False)
        self.assertTrue(regle.bfa_morte)


# ⚠️ Entrées synthétiques visant un modèle du module lui-même, donc TOUJOURS
# chargeables. Sans elles, les contrôles de construction tournent à vide sur une
# installation minimale, où `project`, `crm`, `sale` et `account` sont absents :
# la boucle ne s'exécute pas, l'assertion finale compare 0 à 0, et quatre
# mutations survivent sans que rien ne le signale. C'est exactement le piège du
# harnais muet, retrouvé dans mes propres tests neufs le 2026-08-29.
#
# ⚠️ L'action est `object_write` et pas `next_activity` : `bf.automation.run`
# ne porte pas `mail.activity.mixin`, et Odoo refuse alors une activité avec
# « A next activity can only be planned on models that use activities ».
_SOCLE = {
    "modele": "bf.automation.run", "action": "object_write",
    "description": "Existe pour que les contrôles aient toujours un gabarit à bâtir.",
    "valeurs": {"update_path": "erreur_type", "evaluation_type": "value",
                "value": {"param": "texte"}},
    "domaine": [["etat", "=", "echec"]],
}

ENTREE_TEMPORELLE = dict(
    _SOCLE, code="sonde_temporelle", name="Sonde : délai avant une date",
    trigger="on_time", champ_date="date", delai_param="jours", delai_avant=True,
    prose="Marquer {jours} jours avant, avec {texte}",
    questions=[("jours", "Combien de jours avant ?", "entier", None, None),
               ("texte", "Quoi écrire ?", "texte", None, None)],
)

# ⚠️ Le champ surveillé est VOLONTAIREMENT absent du domaine. Odoo dérive tout
# seul les champs surveillés du `filter_domain` (`DOMAIN_FIELDS_RE` dans
# `_compute_trigger_field_ids`) : déclarer `etat`, qui est déjà dans le domaine,
# donne le même résultat avec ou sans notre code. Le contrôle ne mesurait donc
# rien, et la mutation qui retirait la pose survivait. Mesuré le 2026-08-29.
ENTREE_ECRITURE = dict(
    _SOCLE, code="sonde_ecriture", name="Sonde : champs surveillés",
    trigger="on_create_or_write", champs_surveilles="erreur_type",
    prose="Marquer avec {texte} quand l'état change",
    questions=[("texte", "Quoi écrire ?", "texte", None, None),
               ("jours", "Inutilisé, pour tenir le minimum de deux questions",
                "entier", None, None)],
)


@tagged("post_install", "-at_install")
class TestConstructionSynthetique(SocleAutomation):
    """Les contrôles de construction, sur des gabarits toujours disponibles."""

    def _poser(self, entree):
        T = self.env["bf.automation.template"]
        with patch.object(module_catalogue, "CATALOGUE", [entree]):
            T.charger_le_catalogue()
        return T.search([("code", "=", entree["code"])])

    def _instancier(self, gabarit):
        instance = self.env["bf.automation.instance"].create({"template_id": gabarit.id})
        for r in instance.reponse_ids:
            if r.param_id.type == "entier":
                r.valeur_entier = 5
            elif r.param_id.type == "texte":
                r.valeur_texte = "marqué par la sonde"
        instance.action_appliquer()
        return instance

    def test_le_delai_avant_se_pose_en_negatif(self):
        """🔴 C'est la porte 7. Un délai « avant » mal signé transforme
        « rappelle-moi cinq jours avant » en « cinq jours après », et rien ne
        le signale : la règle part, simplement trop tard."""
        regle = self._instancier(self._poser(ENTREE_TEMPORELLE)).automation_id.sudo()
        self.assertEqual(regle.trg_date_range, -5)
        self.assertEqual(regle.trg_date_range_type, "day")

    def test_le_champ_date_est_pose_sur_la_regle(self):
        """Sans lui, c'est la porte 6 : le cron passe au suivant sans un mot."""
        regle = self._instancier(self._poser(ENTREE_TEMPORELLE)).automation_id.sudo()
        self.assertEqual(regle.trg_date_id.name, "date")

    def test_les_champs_surveilles_sont_poses_sur_la_regle(self):
        """Sans eux, la règle se réveille à CHAQUE écriture du modèle."""
        regle = self._instancier(self._poser(ENTREE_ECRITURE)).automation_id.sudo()
        self.assertEqual(
            regle.trigger_field_ids.mapped("name"), ["erreur_type"],
            "sans la pose explicite, Odoo ne laisse ici que ce qu'il dérive du domaine",
        )

    def test_un_gabarit_livre_deja_ajuste_n_est_pas_recrit(self):
        gabarit = self._poser(ENTREE_TEMPORELLE)
        gabarit.write({"name": "Nom du locataire", "sequence": 777})
        avant = self.env["bf.automation.template"].search_count([])
        with patch.object(module_catalogue, "CATALOGUE", [ENTREE_TEMPORELLE]):
            poses, _s, presents = self.env["bf.automation.template"].charger_le_catalogue()
        self.assertFalse(poses)
        self.assertEqual(presents, ["sonde_temporelle"])
        self.assertEqual(self.env["bf.automation.template"].search_count([]), avant)
        self.assertEqual(gabarit.name, "Nom du locataire")
        self.assertEqual(gabarit.sequence, 777)

    def test_le_domaine_construit_reste_applicable(self):
        regle = self._instancier(self._poser(ENTREE_TEMPORELLE)).automation_id.sudo()
        domaine = regle._bfa_lire_domaine(regle.filter_domain)
        self.assertEqual(domaine, [("etat", "=", "echec")])
        self.env[regle.model_name].search_count(domaine)

    def test_l_action_produite_n_est_ni_code_ni_webhook(self):
        action = self._instancier(self._poser(ENTREE_ECRITURE)).automation_id.sudo().action_server_ids
        self.assertEqual(action.state, "object_write")
        self.assertFalse(action.webhook_url)
