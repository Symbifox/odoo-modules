from odoo import api, fields, models
from odoo.tools.misc import format_amount
from odoo.exceptions import ValidationError


class BfInsuranceRequirementProfile(models.Model):
    """What the company requires from a kind of partner (a subcontractor on
    site, a caterer at an event). Compared coverage by coverage with the
    certificates the partner sends."""

    _name = "bf.insurance.requirement.profile"
    _description = "Insurance requirements for a kind of partner"
    _order = "name"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", help="Empty: shared by every company.")
    description = fields.Text(translate=True)
    sector_ids = fields.Many2many(
        "bf.insurance.sector",
        "bf_insurance_profile_sector_rel",
        "profile_id",
        "sector_id",
        string="Lines of business",
    )
    line_ids = fields.One2many(
        "bf.insurance.requirement.line", "profile_id", string="Required coverages", copy=True
    )
    cnesst_end_required = fields.Boolean(
        string="CNESST end-of-contract attestation",
        help="Each subcontract with such a partner is closed only with the "
        "end-of-contract attestation of the CNESST, which releases the company "
        "from the contributions its contractor owes for that contract.",
    )


class BfInsuranceRequirementLine(models.Model):
    _name = "bf.insurance.requirement.line"
    _description = "Required coverage"
    _order = "profile_id, sequence, id"

    sequence = fields.Integer(default=10)
    profile_id = fields.Many2one(
        "bf.insurance.requirement.profile", required=True, ondelete="cascade", index=True
    )
    coverage_type_id = fields.Many2one(
        "bf.insurance.coverage.type",
        string="Coverage",
        required=True,
        domain="[('category', '!=', 'attestation')]",
    )
    currency_id = fields.Many2one(
        "res.currency", default=lambda self: self.env.company.currency_id, required=True
    )
    min_limit_occurrence = fields.Monetary(
        string="Minimum per occurrence", currency_field="currency_id"
    )
    min_limit_aggregate = fields.Monetary(
        string="Minimum aggregate", currency_field="currency_id"
    )
    additional_insured = fields.Boolean(
        help="The company must be named additional insured on this coverage."
    )
    waiver = fields.Boolean(string="Waiver of subrogation")
    primary = fields.Boolean(string="Primary and non-contributory")
    notice_days = fields.Integer(
        string="Notice (days)",
        help="Minimum notice of cancellation the insurer must promise.",
    )

    @api.constrains("min_limit_occurrence", "min_limit_aggregate", "notice_days")
    def _check_positive(self):
        for line in self:
            if line.min_limit_occurrence < 0 or line.min_limit_aggregate < 0 or line.notice_days < 0:
                raise ValidationError(self.env._("A requirement cannot be negative."))


class BfInsuranceRequirementProfileGaps(models.Model):
    _inherit = "bf.insurance.requirement.profile"

    def _gaps_against_policies(self, company, day, holder=False, policies=None):
        """What the company's own policies in force on ``day`` miss against
        these requirements, as text lines. ``holder`` is the client the
        endorsements must name (additional insured, waiver). ``policies``
        limits the comparison to these (those a certificate attests); by
        default, every policy of the company."""
        self.ensure_one()
        _ = self.env._
        if policies is None:
            policies = self.env["bf.insurance.policy"].sudo().search(
                [("company_id", "=", company.id)]
            )
        policies = policies.sudo().filtered(lambda p: p._is_in_force(day))
        umbrella_type = self.env.ref("bf_insurance.coverage_type_umbrella", raise_if_not_found=False)
        # An umbrella policy sits over general and automobile liability.
        over_umbrella = {
            self.env.ref(x, raise_if_not_found=False)
            for x in ("bf_insurance.coverage_type_cgl", "bf_insurance.coverage_type_auto")
        }
        umbrellas = policies.coverage_ids.filtered(
            lambda c: umbrella_type and c.coverage_type_id == umbrella_type
        )
        Rate = self.env["res.currency.rate"].sudo()

        def no_rate(currency):
            return currency != company.currency_id and not Rate.search_count(
                [("currency_id", "=", currency.id), ("company_id", "in", (company.id, False))]
            )
        holder = holder and holder.commercial_partner_id

        def names(endorsement):
            return not endorsement.partner_id or (
                holder and endorsement.partner_id.commercial_partner_id == holder
            )

        gaps = []
        for req in self.line_ids:
            name = req.coverage_type_id.name
            covs = policies.coverage_ids.filtered(
                lambda c: c.coverage_type_id == req.coverage_type_id
            )
            if not covs:
                gaps.append(_("%s: no policy in force carries it.", name))
                continue
            held = covs.policy_id
            for field, label in (
                ("min_limit_occurrence", _("limit per occurrence")),
                ("min_limit_aggregate", _("aggregate limit")),
            ):
                need = req[field]
                if not need:
                    continue
                limit = field.replace("min_", "")
                missing = [c for c in (req.currency_id | covs.currency_id | umbrellas.currency_id) if no_rate(c)]
                if missing:
                    gaps.append(
                        _(
                            "%(coverage)s: no exchange rate for %(currency)s, the limit cannot be compared.",
                            coverage=name,
                            currency=missing[0].name,
                        )
                    )
                    continue
                extra = 0.0
                if req.coverage_type_id in over_umbrella:
                    # In the company currency: the umbrella adds to the base
                    # limit, per occurrence and in aggregate.
                    extra = max(
                        [
                            u.currency_id._convert(
                                u[limit] or u.limit_occurrence, company.currency_id, company, day
                            )
                            for u in umbrellas
                        ]
                        or [0.0]
                    )

                def in_company(amount, currency):
                    return currency._convert(amount, company.currency_id, company, day)

                need_company = in_company(need, req.currency_id)
                met = any(
                    in_company(c[limit], c.currency_id) + extra >= need_company for c in covs
                )
                if not met:
                    gaps.append(
                        _(
                            "%(coverage)s: %(what)s below %(amount)s.",
                            coverage=name,
                            what=label,
                            amount=format_amount(self.env, need, req.currency_id),
                        )
                    )
            ends = held.endorsement_ids.filtered(lambda e: not e.date or e.date <= day)
            for flag, kind, text in (
                ("additional_insured", "additional_insured", _("the client is not named additional insured.")),
                ("waiver", "waiver", _("no waiver of subrogation.")),
                ("primary", "primary", _("not primary and non-contributory.")),
            ):
                if req[flag] and not ends.filtered(lambda e, k=kind: e.kind == k and names(e)):
                    gaps.append(
                        _("%(coverage)s: %(gap)s", coverage=name, gap=text)
                    )
            if req.notice_days:
                notice = max(ends.filtered(lambda e: e.kind == "notice").mapped("notice_days") or [0])
                if notice < req.notice_days:
                    gaps.append(
                        _(
                            "%(coverage)s: %(gap)s",
                            coverage=name,
                            gap=_(
                                "notice of cancellation too short (days: %(given)s given, %(required)s required).",
                                given=notice,
                                required=req.notice_days,
                            ),
                        )
                    )
        return gaps
