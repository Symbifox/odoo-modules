from odoo import api, fields, models

CATEGORIES = [
    ("scope", "Scope"),
    ("schedule", "Schedule"),
    ("budget", "Budget"),
    ("security", "Security"),
    ("privacy", "Privacy (Law 25)"),
    ("third_party", "Third party or supplier"),
    ("client_capacity", "Client availability"),
    ("other", "Other"),
]
LEVEL_3 = [("1", "Low"), ("2", "Medium"), ("3", "High")]


class BfAgreementRisk(models.Model):
    """A risk of the mandate. Unlike the terms, the register stays writable for
    the whole mandate: a risk is reviewed, mitigated, closed or happens."""

    _name = "bf.agreement.risk"
    _description = "Mandate risk"
    _inherit = ["mail.thread"]
    _order = "score desc, sequence, id"

    agreement_id = fields.Many2one(
        "bf.agreement", required=True, ondelete="cascade", index=True
    )
    partner_id = fields.Many2one(related="agreement_id.partner_id", store=True)
    project_id = fields.Many2one(related="agreement_id.project_id", store=True)
    company_id = fields.Many2one(related="agreement_id.company_id", store=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Risk", required=True, tracking=True)
    description = fields.Text()
    category = fields.Selection(CATEGORIES, default="other", required=True)
    probability = fields.Selection(LEVEL_3, default="2", required=True, tracking=True)
    impact = fields.Selection(LEVEL_3, default="2", required=True, tracking=True)
    score = fields.Integer(compute="_compute_score", store=True)
    level = fields.Selection(
        [("low", "Low"), ("medium", "Medium"), ("high", "High")],
        compute="_compute_score",
        store=True,
    )
    mitigation = fields.Text(string="Mitigation")
    owner = fields.Selection(
        [("firm", "Our firm"), ("client", "Client"), ("shared", "Shared")],
        string="Carried by",
        default="firm",
        required=True,
    )
    user_id = fields.Many2one("res.users", string="Follow-up by")
    state = fields.Selection(
        [
            ("open", "Open"),
            ("mitigated", "Mitigated"),
            ("occurred", "Occurred"),
            ("closed", "Closed"),
        ],
        default="open",
        required=True,
        tracking=True,
    )
    date_review = fields.Date(string="Next review")
    contractual = fields.Boolean(
        string="Covered by a clause",
        help="The agreement allocates this risk in a clause (liability cap, "
        "client obligations, force majeure...).",
    )

    @api.depends("probability", "impact")
    def _compute_score(self):
        for risk in self:
            score = int(risk.probability or 0) * int(risk.impact or 0)
            risk.score = score
            risk.level = "high" if score >= 6 else "medium" if score >= 3 else "low"
