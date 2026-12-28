# -*- coding: utf-8 -*-
"""Une instanciation de gabarit : les réponses, et la règle qu'elles produisent.

L'auteur ne voit jamais un domaine ni une action serveur. Il répond à deux à
quatre questions, et l'instance construit la règle **en sudo**, à partir de la
forme structurée du gabarit et de ses réponses typées.

L'instance survit à l'application : c'est elle le mécanisme de réédition. On
rouvre les questions, on change une réponse, on réapplique, et la règle est
récrite plutôt que doublée.

🔴 Trois barrières, et aucune n'est décorative :
* le type d'action vient du gabarit, dont la sélection ne contient ni `code` ni
  `webhook` ;
* les champs posés sur l'action serveur sont filtrés par `CHAMPS_ACTION`, donc
  un gabarit trafiqué directement en base est refusé à la construction ;
* les réponses deviennent des **valeurs Python**, jamais du texte injecté dans
  un domaine.
"""
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .gabarit import ACTIONS, CHAMPS_ACTION, DECLENCHEURS_TEMPORELS

# Correspondance entre le type d'une question et le champ qui porte sa réponse.
CHAMP_REPONSE = {
    "texte": "valeur_texte",
    "entier": "valeur_entier",
    "champ": "valeur_champ_id",
    "selection": "valeur_selection_id",
    "reference": "valeur_reference",
    "partenaires": "valeur_partenaire_ids",
    "utilisateur": "valeur_utilisateur_id",
    "courriel": "valeur_courriel_id",
    "activite": "valeur_activite_id",
}


class BfAutomationInstance(models.Model):
    """Un gabarit, des réponses, et la règle qui en découle."""

    _name = "bf.automation.instance"
    _description = "Automatisation instanciée"
    _order = "id desc"
    _rec_name = "resume"

    template_id = fields.Many2one(
        "bf.automation.template", string="Gabarit", required=True,
        ondelete="restrict", index=True,
    )
    model_id = fields.Many2one(related="template_id.model_id", readonly=True)
    description = fields.Text(related="template_id.description", readonly=True)
    reponse_ids = fields.One2many(
        "bf.automation.instance.reponse", "instance_id", string="Réponses",
    )
    automation_id = fields.Many2one(
        "base.automation", string="Règle produite", readonly=True,
        ondelete="set null", copy=False,
        help="Posée par l'application. L'auteur n'y touche jamais directement.",
    )
    resume = fields.Char(string="En clair", compute="_compute_resume", store=True)
    etat = fields.Selection(
        [("brouillon", "Brouillon"), ("active", "Active"),
         ("suspendue", "Suspendue"), ("detachee", "Détachée")],
        string="État", compute="_compute_etat",
    )
    applique = fields.Boolean(
        string="Déjà appliquée", readonly=True, copy=False,
        help="Vraie dès la première construction. Sert à distinguer un brouillon "
             "d'une instance dont la règle a été supprimée par ailleurs.",
    )
    note = fields.Text(string="Notes")

    # ------------------------------------------------------------------
    # Cycle de vie
    # ------------------------------------------------------------------

    # Posés par l'application seule (`_appliquer`, en superutilisateur). `readonly`
    # ne tient que dans l'interface : par RPC, un Auteur pointerait son instance
    # sur n'importe quelle règle, puis la suspendrait, la récrirait ou la
    # supprimerait (avec l'instance) en superutilisateur.
    CHAMPS_POSES_PAR_L_APPLICATION = ("automation_id", "applique")

    def _refuser_les_champs_poses(self, vals):
        if self.env.su or self.env.is_system():
            return
        if any(champ in vals for champ in self.CHAMPS_POSES_PAR_L_APPLICATION):
            raise AccessError(_(
                "La règle produite se pose par « Appliquer », jamais à la main."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._refuser_les_champs_poses(vals)
        instances = super().create(vals_list)
        instances._poser_les_questions()
        return instances

    def write(self, vals):
        self._refuser_les_champs_poses(vals)
        res = super().write(vals)
        if "template_id" in vals:
            self._poser_les_questions()
        return res

    def unlink(self):
        """Retirer l'instance retire la règle qu'elle a produite.

        Sans ça, une règle continuerait de tourner sans que rien ne dise d'où
        elle vient : exactement l'angle mort que le module entier combat.
        """
        regles = self.sudo().mapped("automation_id")
        res = super().unlink()
        if regles:
            regles.exists().unlink()
        return res

    def _poser_les_questions(self):
        """Aligne les lignes de réponse sur les questions du gabarit."""
        for instance in self:
            params = instance.template_id.sudo().param_ids
            existantes = {r.param_id.id: r for r in instance.reponse_ids}
            for param in params:
                if param.id not in existantes:
                    self.env["bf.automation.instance.reponse"].create({
                        "instance_id": instance.id, "param_id": param.id,
                    })
            perimees = [r.id for r in instance.reponse_ids
                        if r.param_id not in params]
            if perimees:
                self.env["bf.automation.instance.reponse"].browse(perimees).unlink()

    @api.depends("automation_id", "automation_id.active", "applique")
    def _compute_etat(self):
        """Quatre états, dont un qui n'existe que parce que la règle peut
        disparaître par ailleurs : « détachée » distingue une instance dont
        quelqu'un a supprimé la règle d'un simple brouillon jamais appliqué."""
        for instance in self:
            regle = instance.automation_id.sudo()
            if regle:
                instance.etat = "active" if regle.active else "suspendue"
            elif instance.applique:
                instance.etat = "detachee"
            else:
                instance.etat = "brouillon"

    @api.depends("template_id", "template_id.prose", "reponse_ids",
                 *["reponse_ids." + c for c in CHAMP_REPONSE.values()])
    def _compute_resume(self):
        for instance in self:
            instance.resume = instance._rendre_prose()

    def _rendre_prose(self):
        """Remplace les {nom} de la phrase du gabarit par les réponses.

        ⚠️ Substitution explicite, jamais `str.format`, et la raison n'est pas
        celle qu'on croit. Odoo 18 **remplace `str.format`** par une fonction
        Python qui neutralise l'accès aux attributs : `"{0.__class__}".format()`
        rend la chaîne inchangée dans le processus Odoo, là où le Python nu du
        même conteneur lève. L'attaque par chaîne de format est donc déjà
        émoussée par la plateforme (mesuré le 2026-08-29).

        Ce qui reste, et qui arriverait pour de vrai : `str.format` lève sur
        **toute** accolade qu'il ne sait pas résoudre. Un marqueur inconnu lève
        `KeyError`, une accolade seule lève `ValueError`, `{0}` lève
        `IndexError`. Une phrase de gabarit ou une réponse d'auteur contenant
        une accolade ferait tomber le calcul du résumé, donc la fiche entière.
        On ne remplace que les noms qu'on connaît, et le reste ressort tel quel.
        """
        self.ensure_one()
        gabarit = self.template_id.sudo()
        phrase = gabarit.prose or gabarit.name or ""
        for reponse in self.reponse_ids:
            marqueur = "{%s}" % reponse.param_id.name
            if marqueur in phrase:
                phrase = phrase.replace(marqueur, reponse.valeur_affichee or "…")
        return phrase

    # ------------------------------------------------------------------
    # Construction de la règle
    # ------------------------------------------------------------------

    def action_appliquer(self):
        """Construit ou récrit la règle. Le seul geste qui touche le moteur."""
        # Même barrière que suspendre et reprendre : la construction passe en
        # superutilisateur, et le bouton n'a pas de groupe.
        self.check_access("write")
        for instance in self:
            instance._verifier_reponses()
            instance._appliquer()
        return True

    def action_suspendre(self):
        # La bascule passe en superutilisateur, l'Auteur n'ayant aucun droit sur
        # `base.automation` : le droit d'ÉCRITURE de l'appelant sur l'instance
        # est la seule barrière. Un Lecteur voit le bouton, et l'appelle par RPC.
        self.check_access("write")
        for instance in self:
            instance.automation_id.sudo().active = False
        return True

    def action_reprendre(self):
        self.check_access("write")
        for instance in self:
            instance.automation_id.sudo().with_context(active_test=False).active = True
        return True

    def _verifier_reponses(self):
        self.ensure_one()
        manquantes = [
            r.param_id.question for r in self.reponse_ids
            if r.param_id.requis and not r._a_une_valeur()
        ]
        if manquantes:
            raise UserError(_(
                "Il manque une réponse à : %s.", "\n- ".join([""] + manquantes),
            ))

    def _appliquer(self):
        self.ensure_one()
        gabarit = self.template_id.sudo()
        valeurs = {r.param_id.name: r._valeur() for r in self.reponse_ids}
        domaine = self._construire_domaine(gabarit, valeurs)
        reglages = self._construire_reglages(gabarit, valeurs)

        regle = self.automation_id.sudo().with_context(active_test=False)
        valeurs_regle = {
            "name": self.resume or gabarit.name,
            "model_id": gabarit.model_id.id,
            "trigger": gabarit.trigger,
            "filter_domain": domaine,
        }
        valeurs_regle.update(self._reglages_declencheur(gabarit, valeurs))
        if regle:
            regle.write(valeurs_regle)
        else:
            regle = self.env["base.automation"].sudo().create(valeurs_regle)
            self.sudo().automation_id = regle.id
        self.sudo().applique = True

        action = regle.action_server_ids[:1]
        valeurs_action = dict(
            reglages,
            name=self.resume or gabarit.name,
            model_id=gabarit.model_id.id,
            state=gabarit.action_type,
        )
        if action:
            action.sudo().write(valeurs_action)
        else:
            self.env["ir.actions.server"].sudo().create(
                dict(valeurs_action, base_automation_id=regle.id))
        return regle

    def _reglages_declencheur(self, gabarit, valeurs):
        """Champs surveillés et fenêtre temporelle, résolus depuis le gabarit.

        ⚠️ Sans `trigger_field_ids`, une règle `on_create_or_write` se réveille à
        CHAQUE écriture du modèle. Sur un modèle très écrit, c'est le coût qu'on
        ne voit pas et que le journal finit par montrer.

        ⚠️ Un délai « avant » se pose en `trg_date_range` NÉGATIF. C'est la
        porte 7 : sur une échéance déjà passée, la fenêtre est refermée et la
        règle ne partira jamais. L'essai le dit, la règle non.
        """
        reglages = {}
        champs = [n.strip() for n in (gabarit.champs_surveilles or "").split(",") if n.strip()]
        if champs:
            ids = self.env["ir.model.fields"].sudo().search([
                ("model_id", "=", gabarit.model_id.id), ("name", "in", champs)])
            manquants = set(champs) - set(ids.mapped("name"))
            if manquants:
                raise ValidationError(_(
                    "Le gabarit surveille des champs absents de %(modele)s : %(champs)s.",
                    modele=gabarit.model_name, champs=", ".join(sorted(manquants))))
            reglages["trigger_field_ids"] = [(6, 0, ids.ids)]

        if gabarit.trigger not in DECLENCHEURS_TEMPORELS:
            return reglages

        if gabarit.champ_date:
            champ = self.env["ir.model.fields"].sudo().search([
                ("model_id", "=", gabarit.model_id.id),
                ("name", "=", gabarit.champ_date.strip())], limit=1)
            if not champ:
                raise ValidationError(_(
                    "Le champ date « %(champ)s » n'existe pas sur %(modele)s.",
                    champ=gabarit.champ_date, modele=gabarit.model_name))
            reglages["trg_date_id"] = champ.id

        if gabarit.delai_param:
            brut = valeurs.get(gabarit.delai_param)
            if not isinstance(brut, int):
                raise ValidationError(_(
                    "La question « %s » doit donner un nombre de délai.",
                    gabarit.delai_param))
            reglages["trg_date_range"] = -abs(brut) if gabarit.delai_avant else abs(brut)
            reglages["trg_date_range_type"] = gabarit.delai_unite or "day"
        return reglages

    def _construire_domaine(self, gabarit, valeurs):
        """Assemble le domaine par valeurs Python, jamais par concaténation."""
        feuilles = []
        for brute in gabarit._lire_domaine_json():
            if isinstance(brute, str):
                if brute not in ("&", "|", "!"):
                    raise ValidationError(_(
                        "Opérateur de domaine inattendu dans le gabarit : %s", brute))
                feuilles.append(brute)
                continue
            if not isinstance(brute, (list, tuple)) or len(brute) != 3:
                raise ValidationError(_(
                    "Feuille de domaine mal formée dans le gabarit : %s", brute))
            champ, operateur, valeur = brute
            feuilles.append((
                self._resoudre(champ, valeurs),
                self._resoudre(operateur, valeurs),
                self._resoudre(valeur, valeurs),
            ))
        return repr(feuilles) if feuilles else "[]"

    def _construire_reglages(self, gabarit, valeurs):
        """Filtre les réglages de l'action par la liste blanche du type d'action.

        🔴 C'est ici que la garantie tient. Un gabarit modifié directement en
        base pour demander `code` ou `webhook_url` est refusé, et l'auteur n'a
        de toute façon aucun droit d'écriture sur le catalogue.
        """
        permis = CHAMPS_ACTION.get(gabarit.action_type)
        if permis is None:
            raise ValidationError(_(
                "Type d'action inconnu : %s.", gabarit.action_type))
        reglages = gabarit._lire_valeurs_json()
        interdits = set(reglages) - permis
        if interdits:
            raise ValidationError(_(
                "Le gabarit demande des réglages interdits pour « %(action)s » : "
                "%(champs)s.",
                action=dict(ACTIONS).get(gabarit.action_type, gabarit.action_type),
                champs=", ".join(sorted(interdits)),
            ))
        return {cle: self._resoudre(valeur, valeurs)
                for cle, valeur in reglages.items()}

    def _resoudre(self, forme, valeurs):
        """Remplace un renvoi {"param": "nom"} par la valeur Python répondue."""
        if isinstance(forme, dict) and set(forme) == {"param"}:
            nom = forme["param"]
            if nom not in valeurs:
                raise ValidationError(_(
                    "Le gabarit renvoie au paramètre « %s », sans réponse.", nom))
            return valeurs[nom]
        if isinstance(forme, list):
            return [self._resoudre(x, valeurs) for x in forme]
        return forme

    def action_voir_la_regle(self):
        """Réservé au système : l'auteur n'a aucun droit sur `base.automation`."""
        self.ensure_one()
        if not self.automation_id:
            raise UserError(_("Cette instance n'a pas encore produit de règle."))
        return {
            "type": "ir.actions.act_window",
            "res_model": "base.automation",
            "res_id": self.automation_id.id,
            "view_mode": "form",
        }


class BfAutomationInstanceReponse(models.Model):
    """La réponse à une question, dans le champ que son type impose."""

    _name = "bf.automation.instance.reponse"
    _description = "Réponse d'une automatisation instanciée"
    _order = "sequence, id"

    instance_id = fields.Many2one(
        "bf.automation.instance", string="Instance", required=True,
        ondelete="cascade", index=True,
    )
    param_id = fields.Many2one(
        "bf.automation.template.param", string="Question", required=True,
        ondelete="cascade", readonly=True,
    )
    sequence = fields.Integer(related="param_id.sequence", store=True)
    question = fields.Char(related="param_id.question", readonly=True)
    aide = fields.Char(related="param_id.aide", readonly=True)
    type = fields.Selection(related="param_id.type", readonly=True)
    requis = fields.Boolean(related="param_id.requis", readonly=True)
    model_name = fields.Char(related="instance_id.template_id.model_name", readonly=True)

    valeur_texte = fields.Char(string="Texte")
    valeur_entier = fields.Integer(string="Nombre")
    valeur_champ_id = fields.Many2one("ir.model.fields", string="Champ")
    valeur_selection_id = fields.Many2one("ir.model.fields.selection", string="Valeur")
    # ⚠️ Un `Many2oneReference` n'a pas de widget d'édition en 18.0 : on prend
    # un `Reference`, comme `ir.actions.server.resource_ref` lui-même, et on
    # rétablit la contrainte par un contrôle. La sélection large sert
    # l'interface ; c'est le contrôle qui borne, pas la liste déroulante.
    valeur_reference = fields.Reference(
        selection="_selection_modeles", string="Enregistrement",
    )
    valeur_partenaire_ids = fields.Many2many("res.partner", string="Personnes")
    valeur_utilisateur_id = fields.Many2one("res.users", string="Utilisateur")
    valeur_courriel_id = fields.Many2one("mail.template", string="Modèle de courriel")
    valeur_activite_id = fields.Many2one("mail.activity.type", string="Type d'activité")

    valeur_affichee = fields.Char(string="Réponse", compute="_compute_valeur_affichee")
    domaine_champ = fields.Char(compute="_compute_domaines")
    domaine_selection = fields.Char(compute="_compute_domaines")

    # ------------------------------------------------------------------

    @api.model
    def _selection_modeles(self):
        return [(m.model, m.name) for m in self.env["ir.model"].sudo().search(
            [("transient", "=", False)], order="model")]

    @api.constrains("valeur_reference", "param_id")
    def _verifier_reference(self):
        """L'enregistrement choisi doit appartenir au modèle que la question vise."""
        for reponse in self:
            if reponse.type != "reference" or not reponse.valeur_reference:
                continue
            champ = reponse._champ_source()
            if champ and reponse.valeur_reference._name != champ.relation:
                raise ValidationError(_(
                    "« %(question)s » attend un enregistrement de type %(attendu)s, "
                    "pas de type %(recu)s.",
                    question=reponse.question, attendu=champ.relation,
                    recu=reponse.valeur_reference._name,
                ))

    @api.depends("param_id", "instance_id")
    def _compute_domaines(self):
        """Restreint les listes déroulantes au modèle du gabarit.

        Sans ça, l'auteur choisirait un champ d'un autre modèle et la règle
        produite serait incohérente sans que rien ne le dise.
        """
        for reponse in self:
            modele = reponse.instance_id.template_id.sudo().model_id
            reponse.domaine_champ = repr([("model_id", "=", modele.id)])
            champ = reponse._champ_source()
            reponse.domaine_selection = repr(
                [("field_id", "=", champ.id)] if champ else [("id", "=", 0)]
            )

    def _champ_source(self):
        """Le champ qui donne les valeurs possibles, quand la question en cite un."""
        self.ensure_one()
        nom = self.param_id.sudo().champ_source
        modele = self.instance_id.template_id.sudo().model_id
        if not nom or not modele:
            return self.env["ir.model.fields"].browse()
        return self.env["ir.model.fields"].sudo().search(
            [("model_id", "=", modele.id), ("name", "=", nom)], limit=1)

    def _a_une_valeur(self):
        self.ensure_one()
        champ = CHAMP_REPONSE.get(self.type)
        return bool(champ and self[champ])

    def _valeur(self):
        """La valeur Python à poser dans le domaine ou sur l'action serveur."""
        self.ensure_one()
        if self.type == "texte":
            return self.valeur_texte or ""
        if self.type == "entier":
            return self.valeur_entier
        if self.type == "champ":
            return self.valeur_champ_id.name or ""
        if self.type == "selection":
            return self.valeur_selection_id.value or ""
        if self.type == "reference":
            return self.valeur_reference.id if self.valeur_reference else False
        if self.type == "partenaires":
            return [(6, 0, self.valeur_partenaire_ids.ids)]
        if self.type == "utilisateur":
            return self.valeur_utilisateur_id.id
        if self.type == "courriel":
            return self.valeur_courriel_id.id
        if self.type == "activite":
            return self.valeur_activite_id.id
        return False

    @api.depends(*(["type"] + list(CHAMP_REPONSE.values())))
    def _compute_valeur_affichee(self):
        for reponse in self:
            champ = CHAMP_REPONSE.get(reponse.type)
            valeur = reponse[champ] if champ else False
            if isinstance(valeur, models.BaseModel):
                reponse.valeur_affichee = ", ".join(
                    n for n in valeur.mapped("display_name") if n) or False
            else:
                reponse.valeur_affichee = str(valeur) if valeur not in (False, None, "") else False
