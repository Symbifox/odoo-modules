# -*- coding: utf-8 -*-
"""Les intervenants d'un mandat : qui y est attribué, dans quel rôle, pour combien d'heures.

Le registre d'attribution des mandats vit ici, pas dans un fichier à côté.
Chaque dossier porte son ou ses
intervenants, leurs heures et la date d'attribution. La page de progression
des intervenants en a besoin pour montrer à chacun ses mandats, et le tableau
d'équité (`bf.progression.assignment.equity`) se calcule à partir des lignes,
sans deuxième source à tenir.

Un intervenant est un CONTACT (`res.partner`), pas un usager : on attribue un
expert avant de lui ouvrir un compte, et beaucoup n'en auront jamais.

Une même personne peut tenir deux rôles dans un mandat (expert ET aviseur, une
forme fréquente dans un comité d'experts) : une ligne par rôle. Une même personne ne
tient pas deux fois le même rôle dans un mandat : ses heures s'additionneraient
deux fois au tableau.

🔴 Le doublon est refusé par une contrainte Python, pas par une contrainte SQL.
La fusion de contacts (`base.partner.merge`) réécrit en SQL toute clé étrangère
vers la fiche absorbée ; quand une contrainte d'unicité l'en empêche, elle
SUPPRIME les lignes de la fiche absorbée. Avec une contrainte SQL, fusionner
deux fiches d'une même personne attribuées au même mandat effacerait une
attribution en silence. Sans elle, le doublon reste visible et on en supprime
une ligne.

Ce que la ligne ne fait PAS (pas encore) : elle n'ouvre aucun accès. Ni
abonnement au projet, ni compte, ni page. Ce qu'un intervenant voit se décidera
avec la grille « qui voit quoi quand ».
"""
from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError

ROLES = [
    ("expert", "Expert"),
    ("advisor", "Advisor"),
    ("other", "Other"),
]


class ProgressionAssignment(models.Model):
    _name = "bf.progression.assignment"
    _description = "Mandate assignee"
    _order = "date_assigned desc, id desc"
    _rec_name = "partner_id"

    project_id = fields.Many2one(
        "project.project", string="Mandate", required=True, ondelete="cascade",
        index=True)
    # `restrict` : une fiche attribuée à un mandat ne se supprime pas en
    # silence ; on l'archive, ou on retire d'abord l'attribution.
    partner_id = fields.Many2one(
        "res.partner", string="Assignee", required=True, ondelete="restrict",
        index=True)
    role = fields.Selection(ROLES, string="Role", required=True, default="expert")
    hours = fields.Float(
        string="Hours", aggregator="sum",
        help="Hours allotted to this assignee in this role on the mandate.")
    date_assigned = fields.Date(
        string="Assigned on", required=True, default=fields.Date.context_today)
    note = fields.Char(string="Note")
    company_id = fields.Many2one(
        related="project_id.company_id", store=True, index=True)

    _sql_constraints = [
        ("hours_positive", "CHECK(hours >= 0)", "Hours cannot be negative."),
    ]

    @api.constrains("project_id", "partner_id")
    def _check_societe_du_contact(self):
        """Un contact propre à une AUTRE société que le mandat est refusé.

        🔴 Pas `check_company` : sur un mandat SANS société, Odoo exige alors un
        contact sans société, et refusait le contact de tout usager interne
        (il porte la société de son usager). Ici, on ne compare que si le
        mandat et le contact ont chacun une société.
        """
        for ligne in self:
            mandat = ligne.project_id.company_id
            contact = ligne.partner_id.company_id
            if mandat and contact and contact != mandat:
                raise ValidationError(_(
                    "%(personne)s belongs to %(societe)s, not to the company of %(mandat)s.",
                    personne=ligne.partner_id.display_name,
                    societe=contact.display_name,
                    mandat=ligne.project_id.display_name,
                ))

    @api.constrains("project_id", "partner_id", "role")
    def _check_un_role_par_personne(self):
        for ligne in self:
            # sudo : le doublon se cherche dans tout le mandat, quelles que soient
            # les règles de lecture de qui écrit.
            doublon = self.sudo().search_count([
                ("id", "!=", ligne.id),
                ("project_id", "=", ligne.project_id.id),
                ("partner_id", "=", ligne.partner_id.id),
                ("role", "=", ligne.role),
            ])
            if doublon:
                role = dict(self._fields["role"]._description_selection(self.env))[ligne.role]
                raise ValidationError(_(
                    "%(personne)s is already assigned to %(mandat)s as %(role)s.",
                    personne=ligne.partner_id.display_name,
                    mandat=ligne.project_id.display_name,
                    role=role,
                ))


class ProgressionAssignmentEquity(models.Model):
    """Le tableau d'équité : une ligne par intervenant, rôle et société.

    🔴 Une vue SQL, pas la liste des attributions groupée. Mesuré dans le
    client web d'Odoo 18 : l'en-tête d'un groupe n'agrège que les champs
    `float`, `integer` et `monetary` (`AGGREGATABLE_FIELD_TYPES`), donc la
    dernière date d'attribution n'y paraît jamais, quel que soit l'agrégat
    déclaré. Et le compte d'un groupe compte des LIGNES : une personne expert
    et aviseur d'un mandat y comptait deux fois. Ici, chaque colonne est un
    champ ordinaire et le nombre de mandats est un compte DISTINCT.

    Lu par les administrateurs de projets seulement : un agrégat ne peut pas
    appliquer, mandat par mandat, la règle des projets privés. La règle de
    société, elle, s'applique (la société est une colonne de la vue).
    """
    _name = "bf.progression.assignment.equity"
    _description = "Assignment equity"
    _auto = False
    _order = "last_assigned desc, id desc"
    _rec_name = "partner_id"

    partner_id = fields.Many2one("res.partner", string="Assignee", readonly=True)
    role = fields.Selection(ROLES, string="Role", readonly=True)
    company_id = fields.Many2one("res.company", string="Company", readonly=True)
    mandate_count = fields.Integer(string="Mandates", readonly=True, aggregator="sum")
    hours = fields.Float(string="Hours", readonly=True, aggregator="sum")
    last_assigned = fields.Date(string="Last assigned on", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT MIN(a.id) AS id,
                       a.partner_id,
                       a.role,
                       a.company_id,
                       COUNT(DISTINCT a.project_id) AS mandate_count,
                       COALESCE(SUM(a.hours), 0) AS hours,
                       MAX(a.date_assigned) AS last_assigned
                  FROM bf_progression_assignment a
              GROUP BY a.partner_id, a.role, a.company_id
            )
        """)


class ProjectProject(models.Model):
    _inherit = "project.project"

    # `copy=False` : la copie d'un gabarit est un mandat neuf, qu'on attribue
    # à neuf. Recopier les intervenants du gabarit gonflerait le tableau.
    # `groups` : comme les dépôts ; un `read()` de tous les champs du projet
    # par qui n'a pas le droit du modèle (portail, export) ne lève pas.
    progression_assignment_ids = fields.One2many(
        "bf.progression.assignment", "project_id",
        string="Assignees", copy=False, groups="project.group_project_user")
