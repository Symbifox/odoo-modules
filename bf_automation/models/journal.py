# -*- coding: utf-8 -*-
"""Le journal : une évaluation, et le sort de chaque enregistrement.

Deux niveaux, parce qu'une écriture qui touche cinq cents enregistrements ne
doit pas produire cinq cents lignes : `bf.automation.run` porte l'évaluation
(la règle, le déclencheur, l'instant, les volumes, la durée) et
`bf.automation.outcome` ne porte que les enregistrements qui méritent une
explication.

⚠️ Rien de confidentiel n'est stocké ici, et c'est délibéré. Une ligne de
journal désigne un enregistrement que la personne qui lit le journal n'a
peut-être pas le droit de voir. On stocke donc :

* l'identifiant numérique, jamais le nom ;
* le triplet de la feuille fautive (champ, opérateur, valeur attendue), qui
  vient du **domaine de la règle** et relève de sa configuration, pas des
  données du dossier ;
* jamais la valeur réelle portée par l'enregistrement.

Le nom et la phrase d'explication se calculent à la lecture, à travers les
droits de la personne qui regarde. Un enregistrement hors de sa portée se lit
« Enregistrement 123, non accessible » et le journal reste utile sans fuir.

🔴 Une seule exception, et elle est nommée plutôt que cachée : `erreur` porte le
message brut de l'exception, que nous n'écrivons pas et ne contrôlons pas. Un
`UserError` métier, une contrainte de base qui recopie la valeur fautive, un
`ValidationError` qui nomme un client : le message peut porter des données.
Vérifié le 2026-08-28, un faux IBAN glissé dans un `UserError` se retrouvait en
base et se lisait avec le seul groupe Utilisateur. Le champ est donc réservé à
`base.group_system`, et `erreur_type` porte la seule classe de l'exception pour
que le journal reste lisible sans le message.

⚠️ Reste, assumé : ce message est **stocké**, donc il part dans les sauvegardes.
Il est écrit par le curseur hors transaction, qui commite pour son propre
compte : il survit même au rollback de l'écriture qui l'a produit.
"""
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

MOTIFS = [
    ("pre_domain", "L'état avant écriture ne correspondait pas"),
    ("post_domain", "L'état après écriture ne correspond pas"),
    ("deja_faite", "La règle avait déjà tourné dans la même transaction"),
    ("champ_inchange", "Aucun champ surveillé n'a changé"),
    ("action_echouee", "Une action a échoué"),
    ("date_vide", "Le champ date est vide"),
    ("fenetre_passee", "La fenêtre de déclenchement est déjà passée"),
    ("declenchee", "Déclenchée"),
]


class BfAutomationRun(models.Model):
    """Une évaluation d'une règle, sur un lot d'enregistrements."""

    _name = "bf.automation.run"
    _description = "Évaluation d'automatisation"
    _order = "date desc, id desc"
    _rec_name = "automation_nom"

    automation_id = fields.Many2one(
        "base.automation", string="Règle", ondelete="set null", index=True
    )
    automation_nom = fields.Char(
        string="Nom de la règle",
        required=True,
        readonly=True,
        help="Recopié à l'évaluation : le journal survit à la suppression de la règle.",
    )
    model_name = fields.Char(string="Modèle", readonly=True, index=True)
    trigger = fields.Char(string="Déclencheur", readonly=True)
    date = fields.Datetime(string="Instant", readonly=True, default=fields.Datetime.now, index=True)
    user_id = fields.Many2one("res.users", string="Utilisateur", readonly=True)
    nb_candidats = fields.Integer(string="Candidats", readonly=True)
    nb_retenus = fields.Integer(string="Retenus", readonly=True)
    duree_ms = fields.Integer(string="Durée (ms)", readonly=True)
    etat = fields.Selection(
        [("ok", "Terminée"), ("echec", "Échec")], string="État", default="ok", readonly=True
    )
    erreur_type = fields.Char(
        string="Type d'erreur", readonly=True,
        help="Classe de l'exception, sans son message : lisible par tous.",
    )
    erreur = fields.Char(
        string="Erreur", readonly=True, groups="base.group_system",
        help="Message brut de l'exception.",
    )
    outcome_ids = fields.One2many("bf.automation.outcome", "run_id", string="Enregistrements")

    @api.model
    def _purger(self, jours=90):
        """Supprime les évaluations plus vieilles que ``jours``."""
        limite = fields.Datetime.subtract(fields.Datetime.now(), days=jours)
        vieilles = self.sudo().search([("date", "<", limite)])
        nombre = len(vieilles)
        vieilles.unlink()
        return nombre

    @api.model
    def _purger_selon_parametre(self):
        """Point d'entrée du cron : lit la durée en paramètre système.

        La rétention n'est pas une constante du code. Un parc qui audite garde
        plus longtemps qu'un parc qui débogue ; c'est un réglage, pas une
        décision de développeur.
        """
        brut = self.env["ir.config_parameter"].sudo().get_param(
            "bf_automation.retention_jours", "90"
        )
        # 🔴 `max(1, int(brut))` transformait le non-sens en purge agressive :
        # « -5 » ou « 0 » devenaient une rétention d'UN jour, et le journal
        # disparaissait en silence. Une valeur qu'on ne comprend pas doit
        # ramener au défaut, jamais à la purge la plus large possible.
        try:
            jours = int(brut)
        except (TypeError, ValueError):
            jours = 0
        if jours < 1:
            _logger.warning(
                "bf_automation : rétention « %s » illisible ou non positive, "
                "90 jours retenus", brut,
            )
            jours = 90
        evaluations = self._purger(jours=jours)
        traces = self.env["bf.automation.trace"]._purger(jours=jours)
        _logger.info(
            "bf_automation : purge à %s jours, %s évaluations et %s traces supprimées",
            jours, evaluations, traces,
        )
        return evaluations + traces


class BfAutomationOutcome(models.Model):
    """Le sort d'un enregistrement dans une évaluation."""

    _name = "bf.automation.outcome"
    _description = "Sort d'un enregistrement"
    _order = "id"

    run_id = fields.Many2one(
        "bf.automation.run", string="Évaluation", required=True,
        ondelete="cascade", index=True,
    )
    res_id = fields.Integer(string="Enregistrement", required=True)
    model_name = fields.Char(related="run_id.model_name", store=False, string="Modèle")
    verdict = fields.Selection(
        [("declenchee", "Déclenchée"), ("ecartee", "Écartée"), ("echouee", "Échouée")],
        string="Verdict", required=True, index=True,
    )
    motif = fields.Selection(MOTIFS, string="Motif", index=True)
    champ = fields.Char(string="Champ", help="Champ de la feuille de domaine qui a écarté.")
    operateur = fields.Char(string="Opérateur")
    attendu = fields.Char(string="Valeur attendue")

    nom_enregistrement = fields.Char(
        string="Nom", compute="_compute_nom_enregistrement",
        help="Résolu à la lecture, selon vos droits. Rien n'est stocké.",
    )
    explication = fields.Char(string="Explication", compute="_compute_explication")

    def _compute_nom_enregistrement(self):
        """Résout le nom à travers les droits du lecteur, jamais depuis le stockage."""
        par_modele = {}
        for ligne in self:
            if ligne.model_name:
                par_modele.setdefault(ligne.model_name, set()).add(ligne.res_id)
        noms = {}
        for modele, ids in par_modele.items():
            if modele not in self.env:
                continue
            try:
                # `_filtered_access` trie enregistrement par enregistrement :
                # un seul dossier interdit ne doit pas masquer les autres noms.
                lisibles = self.env[modele].browse(sorted(ids)).exists()._filtered_access("read")
                for enr in lisibles:
                    noms[(modele, enr.id)] = enr.display_name
            except Exception:  # noqa: BLE001 - modèle disparu, droit refusé : cas normaux
                continue
        for ligne in self:
            defaut = _("Enregistrement %s, non accessible") % ligne.res_id
            ligne.nom_enregistrement = noms.get((ligne.model_name, ligne.res_id), defaut)

    @api.depends("motif", "champ", "operateur", "attendu")
    def _compute_explication(self):
        """Rend la phrase, sans jamais y glisser la valeur réelle du dossier."""
        libelles = dict(MOTIFS)
        for ligne in self:
            base = libelles.get(ligne.motif, "")
            if ligne.motif in ("pre_domain", "post_domain") and ligne.champ:
                ligne.explication = _(
                    "%(base)s : la règle attend %(champ)s %(op)s %(val)s."
                ) % {
                    "base": base,
                    "champ": ligne.champ,
                    "op": ligne.operateur or "=",
                    "val": ligne.attendu,
                }
            else:
                ligne.explication = base
