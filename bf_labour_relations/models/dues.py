from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class DuesRule(models.Model):
    """La règle de cotisation d'une convention, dans ses deux formes.

    🔴 Les deux formes sont cumulables, et ce n'est pas un cas tordu : « 1,75 %
    du salaire brut plus 0,50 $ par paie » est une formulation ordinaire. Un
    modèle qui n'offre qu'un choix exclusif oblige à mentir dès la première
    convention saisie.

    🔴 La cotisation suit l'UNITÉ, pas l'adhésion. L'article 47 du Code du
    travail impose la retenue à tout salarié de l'unité de négociation, membre
    du syndicat ou non. L'assiette de la règle est donc l'appartenance
    « couverte », jamais l'adhésion.

    Sans paie installée, ce modèle DÉCLARE la règle et n'exécute rien. Le
    montant à retenir se calcule ailleurs, et la remise se saisit à la main.
    """

    _name = "bf.labour.dues.rule"
    _description = "Union dues rule"
    _order = "agreement_id, date_start desc, id desc"

    name = fields.Char(
        string="Name", required=True, default=lambda self: _("Regular dues"),
    )
    agreement_id = fields.Many2one(
        "bf.labour.agreement", string="Agreement", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="agreement_id.company_id",
        store=True, readonly=True, index=True,
    )
    currency_id = fields.Many2one(
        "res.currency", related="company_id.currency_id", readonly=True,
    )
    date_start = fields.Date(
        string="In force since", required=True, default=fields.Date.context_today,
        help="A rate changes during an agreement: the rule is dated, not "
             "overwritten.",
    )
    date_end = fields.Date(string="Until")

    rate_percent = fields.Float(
        string="Percentage", digits=(5, 4),
        help="Applied to the chosen basis. Zero if the agreement only "
             "provides for a fixed amount.",
    )
    amount_fixed = fields.Monetary(
        string="Fixed amount", currency_field="currency_id",
        help="Per period. Added to the percentage: both forms coexist in "
             "many agreements.",
    )
    basis = fields.Selection(
        [
            ("gross", "Gross pay"),
            ("regular", "Regular pay, excluding overtime"),
            ("hours", "Hours worked"),
        ],
        string="Basis", required=True, default="gross",
        help="What the percentage applies to. “Excluding overtime” is not "
             "a detail: it is often the point in dispute.",
    )
    period = fields.Selection(
        [("pay", "Per pay"), ("month", "Per month")],
        string="Period", required=True, default="pay",
    )
    floor_amount = fields.Monetary(
        string="Floor", currency_field="currency_id",
        help="Minimum amount per period. Zero means no floor.",
    )
    cap_amount = fields.Monetary(
        string="Cap", currency_field="currency_id",
        help="Maximum amount per period. Zero means no cap, which is not "
             "the same as a cap of zero.",
    )
    initiation_fee = fields.Monetary(
        string="Initiation fee", currency_field="currency_id",
        help="Collected once on joining. It does not follow the current rule.",
    )
    special_assessment = fields.Monetary(
        string="Special assessment", currency_field="currency_id",
        help="Strike fund or levy voted at a meeting. It is added to the "
             "regular dues for the period decided.",
    )
    note = fields.Text(string="Note")

    @api.constrains("rate_percent", "amount_fixed")
    def _check_something_is_charged(self):
        for rule in self:
            if not rule.rate_percent and not rule.amount_fixed:
                raise ValidationError(_(
                    "A dues rule with neither a percentage nor a fixed "
                    "amount collects nothing. Enter at least one of the "
                    "two forms."
                ))

    @api.constrains("floor_amount", "cap_amount")
    def _check_floor_under_cap(self):
        for rule in self:
            if rule.cap_amount and rule.floor_amount > rule.cap_amount:
                raise ValidationError(_(
                    "The dues floor exceeds its cap."
                ))

    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for rule in self:
            if rule.date_end and rule.date_end < rule.date_start:
                raise ValidationError(_(
                    "The end of a dues rule cannot precede its start."
                ))

    def amount_for(self, base_amount):
        """Ce que la règle prélèverait sur une assiette donnée.

        Aucune paie ne l'appelle aujourd'hui, et c'est voulu : la fonction
        existe pour que la règle soit vérifiable et testable, et pour que le
        jour où une paie arrive, elle ait une seule définition à appeler.
        """
        self.ensure_one()
        amount = (base_amount or 0.0) * (self.rate_percent or 0.0) / 100.0
        amount += self.amount_fixed or 0.0
        if self.floor_amount and amount < self.floor_amount:
            amount = self.floor_amount
        if self.cap_amount and amount > self.cap_amount:
            amount = self.cap_amount
        return amount


class DuesRemittance(models.Model):
    """La remise déclarée pour une période.

    Elle se SAISIT. Rien ne la calcule, parce que rien dans le parc ne sait ce
    qui a été payé à qui. Ce modèle existe pour que la remise soit tracée,
    datée et rapprochable, pas pour faire semblant de la produire.
    """

    _name = "bf.labour.dues.remittance"
    _description = "Dues remittance"
    _inherit = ["mail.thread"]
    _order = "period_end desc, id desc"

    name = fields.Char(
        string="Reference", compute="_compute_name", store=True, readonly=False,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="restrict", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    union_id = fields.Many2one(
        "bf.labour.union", string="Union", related="unit_id.union_id",
        store=True, readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency", related="company_id.currency_id", readonly=True,
    )
    period_start = fields.Date(string="Period start", required=True)
    period_end = fields.Date(string="Period end", required=True)
    line_ids = fields.One2many(
        "bf.labour.dues.remittance.line", "remittance_id", string="Lines",
    )
    amount_total = fields.Monetary(
        string="Total", currency_field="currency_id",
        compute="_compute_amount_total", store=True,
    )
    headcount = fields.Integer(
        string="People", compute="_compute_amount_total", store=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("declared", "Declared"),
            ("remitted", "Remitted"),
        ],
        string="Status", default="draft", required=True, tracking=True,
    )
    date_remitted = fields.Date(string="Remitted on", readonly=True, copy=False)
    note = fields.Text(string="Note")

    @api.depends("unit_id.name", "period_start", "period_end")
    def _compute_name(self):
        for remittance in self:
            if remittance.name:
                continue
            bits = [remittance.unit_id.name or _("Remittance")]
            if remittance.period_end:
                bits.append(remittance.period_end.strftime("%Y-%m"))
            remittance.name = " ".join(bits)

    @api.depends("line_ids.amount")
    def _compute_amount_total(self):
        for remittance in self:
            remittance.amount_total = sum(remittance.line_ids.mapped("amount"))
            remittance.headcount = len(remittance.line_ids)

    @api.constrains("period_start", "period_end")
    def _check_period(self):
        for remittance in self:
            if remittance.period_end < remittance.period_start:
                raise ValidationError(_(
                    "The period end precedes its start."
                ))

    def action_declare(self):
        self.write({"state": "declared"})
        return True

    def action_mark_remitted(self):
        for remittance in self:
            remittance.write({
                "state": "remitted",
                "date_remitted": fields.Date.context_today(remittance),
            })
        return True

    def action_fill_from_unit(self):
        """Poser une ligne par personne COUVERTE, à zéro.

        Les montants restent à saisir : le module ne sait pas ce qui a été payé.
        Ce que le bouton évite, c'est d'oublier quelqu'un, et il prend les
        couverts et non les membres, parce que c'est la couverture qui fait
        cotiser.
        """
        self.ensure_one()
        today = self.period_end or fields.Date.context_today(self)
        existing = self.line_ids.mapped("membership_id")
        memberships = self.unit_id.membership_ids.filtered(
            lambda m: m.covered
            and m.date_start <= today
            and (not m.date_end or m.date_end >= self.period_start)
            and m not in existing
        )
        self.env["bf.labour.dues.remittance.line"].create([
            {
                "remittance_id": self.id,
                "membership_id": membership.id,
                "amount": 0.0,
            }
            for membership in memberships
        ])
        return True


class DuesRemittanceLine(models.Model):
    _name = "bf.labour.dues.remittance.line"
    _description = "Dues remittance line"
    _order = "remittance_id, id"

    remittance_id = fields.Many2one(
        "bf.labour.dues.remittance", string="Remittance", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="remittance_id.company_id",
        store=True, readonly=True, index=True,
    )
    currency_id = fields.Many2one(
        "res.currency", related="remittance_id.currency_id", readonly=True,
    )
    membership_id = fields.Many2one(
        "bf.labour.membership", string="Unit membership", required=True,
        ondelete="restrict", index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee", string="Person", related="membership_id.employee_id",
        store=True, readonly=True,
    )
    amount = fields.Monetary(string="Amount", currency_field="currency_id")
