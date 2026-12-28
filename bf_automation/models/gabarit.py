# -*- coding: utf-8 -*-
"""Le catalogue de gabarits : un objet, quatre métiers.

Une règle d'automatisation se configure aujourd'hui avec un modèle, un
déclencheur, deux domaines et une action serveur. Deux de ces cases sont des
armes : `code` exécute du Python arbitraire en root, `webhook` ouvre une sortie
réseau libre. Aucune des deux ne se met entre les mains d'un client, et aucune
liste de bonnes intentions ne remplace un mécanisme.

D'où le catalogue. Un gabarit décrit ce qu'on peut faire et comment on le
demande, et il sert quatre choses à la fois :

1. **liste blanche** : le déclencheur et le type d'action viennent d'une
   sélection fermée, jamais d'une saisie ;
2. **schéma de paramètres** : les 2 à 4 questions métier posées à l'auteur, et
   le type de chaque réponse ;
3. **source de prose** : la phrase qui décrit ce que la règle instanciée fait,
   pour que le catalogue se relise sans lire de domaine ;
4. **mécanisme de réédition** : l'instance garde ses réponses, donc on rouvre
   les questions au lieu de récrire la règle.

🔴 **La décision qui porte tout le reste** : un gabarit ne stocke pas un domaine
à trous qu'on remplirait par interpolation de chaînes. Ce serait rouvrir la
porte qu'on ferme, parce que qui contrôle le texte d'un domaine contrôle ce que
la règle lit. Un gabarit stocke une **forme structurée** : chaque feuille est
faite de constantes et de renvois à un paramètre typé. L'instanciation remplace
les renvois par des valeurs Python et construit le domaine par assemblage.
Aucune réponse d'auteur n'atteint jamais un `eval`, ni un domaine sous forme de
texte.
"""
import json

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Ce qu'un gabarit a le droit de déclencher. `on_webhook` est absent : c'est une
# entrée réseau. `on_change` aussi : il vit dans le navigateur et ne se teste
# pas depuis le journal.
#
# 🔴 `on_stage_set`, `on_state_set`, `on_priority_set`, `on_tag_set` et
# `on_user_set` sont absents, et pas par oubli : Odoo les fait dépendre d'une
# VALEUR DE RÉFÉRENCE portée par la règle elle-même (`trg_selection_field_id`
# ou `trg_field_ref`). Un gabarit qui les proposerait sans la poser produirait
# une règle syntaxiquement valide qui ne déclenche jamais — le pire des
# résultats, puisque rien ne le signale.
#
# Ils ne manquent pas pour autant : « quand l'étape devient Perdu » s'écrit
# `on_create_or_write` + champ surveillé `stage_id` + condition
# `stage_id = Perdu`. Même effet, une porte de moins, et l'essai sait
# l'expliquer.
DECLENCHEURS = [
    ("on_create_or_write", "À l'enregistrement"),
    ("on_archive", "À l'archivage"),
    ("on_unarchive", "Au désarchivage"),
    ("on_time", "À une date du dossier"),
    ("on_time_created", "Après la création"),
    ("on_time_updated", "Après la dernière modification"),
]

DECLENCHEURS_TEMPORELS = ("on_time", "on_time_created", "on_time_updated")

UNITES_DELAI = [
    ("minutes", "Minutes"), ("hour", "Heures"), ("day", "Jours"), ("month", "Mois"),
]

# ⛔ `code` et `webhook` ne figurent pas ici, et c'est tout l'objet du lot.
ACTIONS = [
    ("object_write", "Mettre à jour le dossier"),
    ("mail_post", "Envoyer un courriel"),
    ("next_activity", "Créer une activité"),
    ("followers", "Ajouter des abonnés"),
]

# 🔴 La liste blanche des champs qu'un gabarit peut poser sur son action
# serveur, par type d'action. Un gabarit trafiqué en base qui demanderait
# `code` ou `webhook_url` est refusé à la construction, pas seulement caché
# dans l'interface. C'est la seule barrière qui compte.
CHAMPS_ACTION = {
    "object_write": {
        "update_path", "update_field_id", "update_related_model_id",
        "value", "evaluation_type", "update_boolean_value",
        "selection_value", "resource_ref",
    },
    "mail_post": {"template_id", "mail_post_method", "mail_post_autofollow"},
    "next_activity": {
        "activity_type_id", "activity_summary", "activity_note",
        "activity_date_deadline_range", "activity_date_deadline_range_type",
        "activity_user_type", "activity_user_id", "activity_user_field_name",
    },
    "followers": {"partner_ids"},
}

TYPES_PARAM = [
    ("texte", "Texte"),
    ("entier", "Nombre"),
    ("champ", "Champ du dossier"),
    ("selection", "Valeur d'un champ de sélection"),
    ("reference", "Enregistrement lié"),
    ("partenaires", "Personnes"),
    ("utilisateur", "Utilisateur"),
    ("courriel", "Modèle de courriel"),
    ("activite", "Type d'activité"),
]


class BfAutomationTemplate(models.Model):
    """Une entrée de catalogue : ce qu'on peut faire, et comment on le demande."""

    _name = "bf.automation.template"
    _description = "Gabarit d'automatisation"
    _order = "sequence, id"

    name = fields.Char(string="Intitulé", required=True, translate=True)
    code = fields.Char(
        string="Code", index=True, copy=False,
        help="Clé stable des gabarits livrés avec le module. Vide pour un "
             "gabarit écrit à la main : le catalogue ne le touchera jamais.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(
        string="Ce que ça fait", translate=True,
        help="En français métier. C'est ce que l'auteur lit avant de choisir.",
    )
    model_id = fields.Many2one(
        "ir.model", string="Modèle", required=True, ondelete="cascade",
        domain=[("transient", "=", False)],
        help="Le type de dossier sur lequel la règle porte.",
    )
    model_name = fields.Char(related="model_id.model", readonly=True)
    trigger = fields.Selection(DECLENCHEURS, string="Déclencheur", required=True)
    action_type = fields.Selection(ACTIONS, string="Action", required=True)

    param_ids = fields.One2many(
        "bf.automation.template.param", "template_id", string="Questions",
    )
    domaine_json = fields.Text(
        string="Condition (forme structurée)", default="[]",
        help="Liste JSON de feuilles. Une valeur peut être une constante, ou "
             "{\"param\": \"nom\"} pour renvoyer à une réponse.",
    )
    valeurs_json = fields.Text(
        string="Réglages de l'action", default="{}",
        help="Dictionnaire JSON des champs à poser sur l'action serveur. "
             "Mêmes renvois que la condition.",
    )
    prose = fields.Char(
        string="Phrase", translate=True,
        help="Décrit la règle instanciée. Les {nom} sont remplacés par les réponses.",
    )
    champs_surveilles = fields.Char(
        string="Champs surveillés",
        help="Noms techniques séparés par des virgules. La règle ne se réveille "
             "que si l'un d'eux change. Vide = tous les champs, ce qui est "
             "rarement ce qu'on veut sur un modèle très écrit.",
    )
    champ_date = fields.Char(
        string="Champ date",
        help="Pour un déclencheur temporel : le nom technique du champ date du "
             "dossier à partir duquel compter.",
    )
    delai_param = fields.Char(
        string="Question du délai",
        help="Nom de la question qui donne le nombre d'unités. Vide = pas de délai.",
    )
    delai_unite = fields.Selection(
        UNITES_DELAI, string="Unité du délai", default="day",
    )
    delai_avant = fields.Boolean(
        string="Compter AVANT la date",
        help="Coché : « trois jours avant l'échéance ». Décoché : « trois jours après ».",
    )
    instance_count = fields.Integer(string="Instances", compute="_compute_instance_count")

    _sql_constraints = [
        ("code_unique", "unique(code)",
         "Deux gabarits ne peuvent pas porter le même code."),
    ]

    def _compute_instance_count(self):
        comptes = {
            enregistrement.id: nombre
            for enregistrement, nombre in self.env["bf.automation.instance"].sudo()._read_group(
                [("template_id", "in", self.ids)], ["template_id"], ["__count"],
            )
        }
        for gabarit in self:
            gabarit.instance_count = comptes.get(gabarit.id, 0)

    # ------------------------------------------------------------------
    # Contrôles : un gabarit invalide ne doit pas exister, pas seulement
    # échouer au moment où quelqu'un l'instancie.
    # ------------------------------------------------------------------

    @api.constrains("domaine_json", "valeurs_json", "action_type", "param_ids")
    def _verifier_forme(self):
        for gabarit in self:
            feuilles = gabarit._lire_domaine_json()
            reglages = gabarit._lire_valeurs_json()
            interdits = set(reglages) - CHAMPS_ACTION.get(gabarit.action_type, set())
            if interdits:
                raise ValidationError(_(
                    "Ces réglages ne sont pas permis pour l'action « %(action)s » : "
                    "%(champs)s.\n\nLa liste blanche existe pour que rien ne puisse "
                    "poser de code Python ni d'URL de rappel sur une règle produite "
                    "par un gabarit.",
                    action=dict(ACTIONS).get(gabarit.action_type, gabarit.action_type),
                    champs=", ".join(sorted(interdits)),
                ))

    # ⚠️ Le renvoi vers un paramètre inexistant n'est PAS une contrainte. Un
    # gabarit se crée avant ses questions, et une contrainte ici refusait la
    # création même quand le fichier de données livrait les deux (constaté à
    # l'installation). C'est une intégrité, pas une sûreté : elle s'affiche sur
    # la fiche, et elle bloque au moment qui compte, la construction de la
    # règle, où `_resoudre` refuse un renvoi sans réponse.
    avertissement = fields.Char(string="À corriger", compute="_compute_avertissement")

    @api.depends("domaine_json", "valeurs_json", "param_ids", "param_ids.name")
    def _compute_avertissement(self):
        for gabarit in self:
            try:
                cites = (gabarit._renvois(gabarit._lire_domaine_json())
                         | gabarit._renvois(gabarit._lire_valeurs_json()))
            except ValidationError as exc:
                gabarit.avertissement = exc.args[0] if exc.args else False
                continue
            orphelins = sorted(cites - set(gabarit.param_ids.mapped("name")))
            gabarit.avertissement = _(
                "Renvoie à des questions qui n'existent pas : %s.",
                ", ".join(orphelins),
            ) if orphelins else False

    @api.constrains("trigger", "champ_date", "model_id", "champs_surveilles")
    def _verifier_declencheur(self):
        """Un gabarit temporel sans champ date produirait une règle qui ne part
        jamais : c'est la porte 6, et elle est silencieuse. On refuse ici."""
        for gabarit in self:
            if gabarit.trigger == "on_time" and not gabarit.champ_date:
                raise ValidationError(_(
                    "Le déclencheur « À une date du dossier » exige un champ date."))
            for nom in gabarit._noms_champs():
                if nom and nom not in self.env[gabarit.model_name]._fields:
                    raise ValidationError(_(
                        "Le champ « %(champ)s » n'existe pas sur %(modele)s.",
                        champ=nom, modele=gabarit.model_name))

    def _noms_champs(self):
        """Les champs techniques cités par le gabarit, surveillés et date."""
        self.ensure_one()
        noms = [x.strip() for x in (self.champs_surveilles or "").split(",") if x.strip()]
        if self.champ_date:
            noms.append(self.champ_date.strip())
        return noms

    def _lire_domaine_json(self):
        self.ensure_one()
        return self._lire_json(self.domaine_json, list, _("La condition"))

    def _lire_valeurs_json(self):
        self.ensure_one()
        return self._lire_json(self.valeurs_json, dict, _("Les réglages de l'action"))

    def _lire_json(self, brut, attendu, libelle):
        if not (brut or "").strip():
            return attendu()
        try:
            valeur = json.loads(brut)
        except ValueError as exc:
            raise ValidationError(
                _("%(quoi)s n'est pas du JSON valide : %(erreur)s",
                  quoi=libelle, erreur=exc)
            ) from exc
        if not isinstance(valeur, attendu):
            raise ValidationError(_(
                "%(quoi)s doit être %(forme)s.", quoi=libelle,
                forme=_("une liste") if attendu is list else _("un dictionnaire"),
            ))
        return valeur

    def _renvois(self, forme):
        """Rend l'ensemble des noms de paramètres cités dans une forme JSON."""
        trouves = set()
        if isinstance(forme, dict):
            if set(forme) == {"param"} and isinstance(forme.get("param"), str):
                return {forme["param"]}
            for valeur in forme.values():
                trouves |= self._renvois(valeur)
        elif isinstance(forme, (list, tuple)):
            for valeur in forme:
                trouves |= self._renvois(valeur)
        return trouves

    def action_instancier(self):
        """Ouvre une instance neuve, gabarit déjà choisi."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Instancier « %s »") % self.name,
            "res_model": "bf.automation.instance",
            "view_mode": "form",
            "target": "current",
            "context": {"default_template_id": self.id},
        }


class BfAutomationTemplateParam(models.Model):
    """Une question posée à l'auteur, et le type de sa réponse."""

    _name = "bf.automation.template.param"
    _description = "Question d'un gabarit"
    _order = "sequence, id"

    template_id = fields.Many2one(
        "bf.automation.template", string="Gabarit", required=True,
        ondelete="cascade", index=True,
    )
    sequence = fields.Integer(default=10)
    name = fields.Char(
        string="Nom technique", required=True,
        help="Ce qu'on cite dans la condition, les réglages et la phrase.",
    )
    question = fields.Char(string="Question", required=True, translate=True)
    aide = fields.Char(string="Précision", translate=True)
    type = fields.Selection(TYPES_PARAM, string="Type de réponse", required=True)
    champ_source = fields.Char(
        string="Champ de référence",
        help="Pour une valeur de sélection ou un enregistrement lié : le nom "
             "technique du champ du dossier qui donne les valeurs possibles.",
    )
    requis = fields.Boolean(string="Obligatoire", default=True)

    _sql_constraints = [
        ("nom_unique_par_gabarit", "unique(template_id, name)",
         "Deux questions d'un même gabarit ne peuvent pas porter le même nom technique."),
    ]

    @api.constrains("name")
    def _verifier_nom(self):
        for param in self:
            if not param.name.isidentifier():
                raise ValidationError(_(
                    "« %s » n'est pas un nom technique valide : lettres, chiffres "
                    "et soulignés, sans commencer par un chiffre.", param.name,
                ))
