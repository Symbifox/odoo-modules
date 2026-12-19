from odoo import api, fields, models

CATEGORIES = [
    ("liability", "Civil liability"),
    ("professional", "Professional liability"),
    ("property", "Property"),
    ("interruption", "Business interruption"),
    ("auto", "Automobile"),
    ("cyber", "Cyber"),
    ("management", "Directors and officers"),
    ("crime", "Crime"),
    ("accident", "Accident"),
    ("umbrella", "Umbrella"),
    ("bond", "Bond"),
    ("attestation", "Attestation"),
    ("other", "Other"),
]

# Not insurance: a bond guarantees a third party, an attestation proves a
# standing. They follow the same expiry mechanics, nothing else.
NON_INSURANCE = ("bond", "attestation")


class BfInsuranceCoverageType(models.Model):
    _name = "bf.insurance.coverage.type"
    _description = "Coverage type"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    code = fields.Char()
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company",
        help="Empty: shared by every company.",
    )
    category = fields.Selection(CATEGORIES, required=True, default="liability")
    is_insurance = fields.Boolean(
        compute="_compute_is_insurance",
        store=True,
        help="Bonds and attestations follow the same expiry mechanics but are "
        "not insurance.",
    )
    obligation = fields.Selection(
        [
            ("legal", "Required by law or a regulator"),
            ("legal_if", "Required by law when it applies"),
            ("contract", "Often required by contracts"),
            ("advised", "Advised"),
        ],
        required=True,
        default="advised",
    )
    default_trigger = fields.Selection(
        [("occurrence", "Occurrence"), ("claims_made", "Claims-made")],
        default="occurrence",
        help="How such policies are usually written. A claims-made policy covers "
        "claims made during its period, for work done after its retroactive "
        "date.",
    )
    legal_basis = fields.Text(
        translate=True,
        help="Why this coverage is required or usual. Informational: check the "
        "current text with the regulator or a broker.",
    )
    sector_ids = fields.Many2many(
        "bf.insurance.sector",
        "bf_insurance_sector_coverage_type_rel",
        "coverage_type_id",
        "sector_id",
        string="Lines of business",
    )
    # Overview of the current company, never stored: it depends on the company
    # the user is working in (the cache keys it by company only if declared).
    overview_state = fields.Selection(
        [
            ("in_force", "In force"),
            ("expiring", "Expiring"),
            ("missing", "Missing"),
        ],
        compute="_compute_overview",
        string="Status",
    )
    overview_date_end = fields.Date(compute="_compute_overview", string="Covered until")
    overview_policy_id = fields.Many2one(
        "bf.insurance.policy", compute="_compute_overview", string="Policy"
    )

    @api.depends("category")
    def _compute_is_insurance(self):
        for rec in self:
            rec.is_insurance = rec.category not in NON_INSURANCE

    @api.depends_context("company")
    def _compute_overview(self):
        company = self.env.company
        today = fields.Date.context_today(self)
        lines = self.env["bf.insurance.coverage"].search(
            [
                ("coverage_type_id", "in", self.ids),
                ("policy_id.company_id", "=", company.id),
            ]
        )
        best = {}
        for line in lines:
            policy = line.policy_id
            if not policy._is_in_force(today):
                continue
            # The policy that covers longest, counting the renewals already
            # in force from today on.
            end = policy._covered_until(today, line.coverage_type_id)
            current = best.get(line.coverage_type_id.id)
            if not current or end > current[0]:
                best[line.coverage_type_id.id] = (end, policy)
        for rec in self:
            found = best.get(rec.id)
            if not found:
                rec.overview_state = "missing"
                rec.overview_date_end = False
                rec.overview_policy_id = False
                continue
            end, policy = found
            rec.overview_date_end = end
            rec.overview_policy_id = policy
            lead = policy.renewal_lead_days or 0
            rec.overview_state = (
                "expiring" if (end - today).days <= lead else "in_force"
            )

    @api.model
    def _action_overview(self):
        """The coverages of the company's lines of business, plus any other
        coverage one of its policies carries."""
        company = self.env.company
        held = self.env["bf.insurance.coverage"].search(
            [("policy_id.company_id", "=", company.id)]
        ).coverage_type_id
        domain = [("id", "in", held.ids)]
        if company.bf_insurance_sector_ids:
            domain = ["|", ("sector_ids", "in", company.bf_insurance_sector_ids.ids)] + domain
        # An attestation is received from others (CNESST end-of-contract): the
        # company's own policies never carry it, so it would show as missing.
        domain = [("category", "!=", "attestation")] + domain
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Coverage overview"),
            "res_model": self._name,
            "view_mode": "list,form",
            "views": [
                (self.env.ref("bf_insurance.view_bf_insurance_coverage_type_overview").id, "list"),
                (False, "form"),
            ],
            "domain": domain,
            "help": self.env._(
                "<p class='o_view_nocontent_smiling_face'>Pick your lines of business</p>"
                "<p>In Configuration &gt; Company settings, the lines of business of the company say which coverages "
                "it usually needs. This list then shows which ones are in force, expiring "
                "or missing.</p>"
            ),
        }
