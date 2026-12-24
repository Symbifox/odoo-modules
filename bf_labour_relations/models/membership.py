from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class Membership(models.Model):
    """Le lien d'une personne à une unité de négociation.

    🔴 Deux états, pas un. `covered` dit que la personne fait partie de l'unité
    de négociation ; `is_member` dit qu'elle a adhéré au syndicat. L'article 47
    du Code du travail impose la retenue de la cotisation à TOUT salarié de
    l'unité, qu'il soit membre ou non. Un seul booléen pour les deux serait
    faux dès la première paie, et le corriger après coup coûterait une
    migration de données.

    🔴 L'ancienneté vit ici, jamais sur le contrat. `hr_contract` porte
    `first_contract_date`, que `bf_employee_experience` lit déjà pour ouvrir des
    avantages. Ce n'est pas la même ancienneté : l'une donne droit à une
    assurance, l'autre décide d'une mise à pied. Elles divergent dès qu'il y a
    eu une interruption, un transfert ou une reconnaissance négociée, et c'est
    la convention qui dit laquelle compte.
    """

    _name = "bf.labour.membership"
    _description = "Bargaining unit membership"
    _inherit = ["mail.thread"]
    _order = "unit_id, seniority_date, id"

    employee_id = fields.Many2one(
        "hr.employee", string="Person", required=True,
        ondelete="cascade", index=True, tracking=True,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="cascade", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    union_id = fields.Many2one(
        "bf.labour.union", string="Union", related="unit_id.union_id",
        store=True, readonly=True,
    )

    date_start = fields.Date(
        string="Unit entry date", required=True,
        default=fields.Date.context_today, tracking=True,
    )
    date_end = fields.Date(
        string="Unit exit date", tracking=True,
        help="If left empty, the person is still attached. An exit does "
             "not delete the line: seniority for a recall is read from it.",
    )

    seniority_date = fields.Date(
        string="Seniority date", required=True, tracking=True,
        help="The date the agreement recognizes, which is not necessarily "
             "the unit entry date.",
    )
    seniority_hours = fields.Float(
        string="Seniority hours", tracking=True,
        help="For agreements that count seniority in hours rather than by "
             "date. Both coexist: the agreement says which one prevails.",
    )
    seniority_reason = fields.Text(
        string="Reason for the date used",
        help="Required as soon as the seniority date differs from the "
             "unit entry date. A person who challenges their ranking must "
             "be able to be told why.",
    )

    covered = fields.Boolean(
        string="Covered by the unit", default=True, tracking=True,
        help="Belongs to the group covered by the certification. This "
             "status, not union membership, is what triggers the dues "
             "deduction.",
    )
    is_member = fields.Boolean(
        string="Union member", default=True, tracking=True,
        help="Has joined the union. This status is what grants the right "
             "to vote. A covered person who has not joined still pays "
             "dues.",
    )
    card_date = fields.Date(string="Union membership date")

    active = fields.Boolean(string="Active", default=True)
    note = fields.Text(string="Note")

    # ⚠️ NON stocké : « en cours » se juge contre aujourd'hui.
    is_current = fields.Boolean(string="Ongoing", compute="_compute_is_current")
    seniority_years = fields.Float(
        string="Years of seniority", compute="_compute_seniority_years",
        help="Computed as of today, read only.",
    )

    _sql_constraints = [
        (
            "employee_unit_unique",
            "unique(employee_id, unit_id, date_start)",
            "This person is already attached to this unit on this date.",
        ),
    ]

    @api.depends("date_end")
    def _compute_is_current(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.is_current = not line.date_end or line.date_end >= today

    @api.depends("seniority_date")
    def _compute_seniority_years(self):
        today = fields.Date.context_today(self)
        for line in self:
            if not line.seniority_date:
                line.seniority_years = 0.0
                continue
            line.seniority_years = (today - line.seniority_date).days / 365.25

    @api.onchange("date_start")
    def _onchange_date_start(self):
        # Le cas courant est que les deux dates coïncident. On la propose, on
        # ne l'impose pas : la corriger est justement ce qui exige un motif.
        if self.date_start and not self.seniority_date:
            self.seniority_date = self.date_start

    @api.constrains("seniority_date", "date_start", "seniority_reason")
    def _check_seniority_reason(self):
        for line in self:
            if not line.seniority_date or not line.date_start:
                continue
            if line.seniority_date != line.date_start and not (line.seniority_reason or "").strip():
                raise ValidationError(_(
                    "The seniority date of %(nom)s differs from their "
                    "unit entry date. Write the reason: this is the text "
                    "that will be reread the day the ranking is "
                    "challenged.",
                    nom=line.employee_id.display_name or _("this person"),
                ))

    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for line in self:
            if line.date_end and line.date_start and line.date_end < line.date_start:
                raise ValidationError(_(
                    "The unit exit date cannot precede the entry date."
                ))

    @api.constrains("employee_id", "unit_id")
    def _check_company_consistency(self):
        """La personne et l'unité vivent dans la même société.

        Sans cette garde, un transfert entre établissements crée en silence une
        appartenance qui traverse les sociétés, et la liste d'ancienneté d'un
        établissement se met à contenir le personnel d'un autre.
        """
        for line in self:
            employee_company = line.employee_id.company_id
            if employee_company and line.unit_id.company_id != employee_company:
                raise ValidationError(_(
                    "%(nom)s belongs to %(sienne)s, but this unit belongs "
                    "to %(autre)s. A unit membership does not cross companies: "
                    "a transfer ends on one side and opens on the other, "
                    "and the agreement says whether seniority follows.",
                    nom=line.employee_id.display_name,
                    sienne=employee_company.display_name,
                    autre=line.unit_id.company_id.display_name,
                ))
