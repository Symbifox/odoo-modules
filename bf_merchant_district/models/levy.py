from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

from .premises import FLOORS

# Only the levy's own actions change its state or touch it once adopted. A context key
# can be sent over RPC; this object cannot, since RPC carries JSON only.
_OWN_ACTION = object()


class MerchantLevy(models.Model):
    """One levy year: the by-law, the budget behind it, the rates, the simulation.

    The association adopts its budget in a general assembly (Cities and Towns Act,
    s. 458.25); the council approves it and decrees the levy by by-law (s. 458.27),
    with a floor and a ceiling if it wants (s. 458.28); the levy is charged to the
    occupant of the first day of the fiscal year (s. 458.29).

    The formula is the one of the Montréal boroughs, the most common one: the
    non-residential value of the assessment unit, shared among its premises in
    proportion to their floor area, times a rate that depends on the floor.
    The association never bills: the simulation says what each member will receive
    from the city, so the assembly can see it before voting the budget.
    """

    _name = "bf.merchant.levy"
    _description = "Levy year"
    _inherit = ["mail.thread"]
    _order = "district_id, year desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    district_id = fields.Many2one("bf.merchant.district", string="District", required=True,
                                  index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="district_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)
    year = fields.Integer(required=True, tracking=True)
    state = fields.Selection([("draft", "Draft"), ("adopted", "Adopted")], required=True,
                             default="draft", tracking=True, copy=False)
    reference_date = fields.Date(compute="_compute_reference_date", store=True,
                                 help="The first day of the fiscal year: the levy is "
                                      "charged to whoever occupies the premises that day.")
    bylaw_ref = fields.Char(string="Levy by-law", tracking=True)
    assembly_date = fields.Date(string="Budget assembly", tracking=True,
                                help="The day the general assembly adopted the budget.")
    budget_total = fields.Monetary(string="Adopted budget", tracking=True)
    dues_budgeted = fields.Monetary(string="Dues in the budget", tracking=True,
                                    help="What the adopted budget expects from the levy.")

    rate_ground = fields.Float(string="Rate, ground floor (%)", digits=(12, 6),
                               tracking=True)
    rate_other = fields.Float(string="Rate, other floors (%)", digits=(12, 6),
                              tracking=True)
    minimum = fields.Monetary(string="Minimum levy", tracking=True)
    maximum = fields.Monetary(string="Maximum levy", tracking=True,
                              help="Empty or zero: no maximum.")
    tax_rate = fields.Float(
        string="Sales taxes added (%)", digits=(6, 3), tracking=True,
        help="The sales taxes the city adds to the levy, shown in the simulation only "
             "(in Quebec, GST and QST: 14.975).")
    tolerance = fields.Monetary(
        string="Tolerance", default=50.0, tracking=True,
        help="A gap smaller than this between the city's amount and the simulation is not "
             "reported. Montréal neither bills nor refunds a difference under 50 $.")

    line_ids = fields.One2many("bf.merchant.levy.line", "levy_id", string="Simulation",
                               copy=False)
    simulated_total = fields.Monetary(compute="_compute_totals", string="Simulated levy")
    simulated_count = fields.Integer(compute="_compute_totals", string="Establishments")
    issue_count = fields.Integer(compute="_compute_totals", string="Incomplete")
    budget_gap = fields.Monetary(compute="_compute_totals", string="Gap with the budget",
                                 help="Simulated levy minus the dues in the budget.")
    simulated_on = fields.Datetime(readonly=True, copy=False)

    _sql_constraints = [
        ("district_year_uniq", "unique(district_id, year)",
         "A district has one levy per year."),
    ]

    @api.depends("year", "district_id.name")
    def _compute_name(self):
        for levy in self:
            levy.name = "%s %s" % (levy.district_id.name or "", levy.year or "")

    @api.depends("year", "district_id.fiscal_start_month", "district_id.fiscal_start_day")
    def _compute_reference_date(self):
        for levy in self:
            if levy.year and levy.district_id and 1900 < levy.year < 3000:
                levy.reference_date = levy.district_id.fiscal_year_start(levy.year)
            else:
                levy.reference_date = False

    @api.depends("line_ids.fee", "line_ids.issue", "dues_budgeted")
    def _compute_totals(self):
        for levy in self:
            lines = levy.line_ids
            levy.simulated_total = sum(lines.mapped("fee"))
            levy.simulated_count = len(lines)
            levy.issue_count = len(lines.filtered("issue"))
            levy.budget_gap = levy.simulated_total - levy.dues_budgeted

    @api.constrains("year")
    def _check_year(self):
        for levy in self:
            if not 1900 < levy.year < 3000:
                raise ValidationError(self.env._("%(year)s is not a year.", year=levy.year))

    @api.constrains("rate_ground", "rate_other", "minimum", "maximum", "tax_rate",
                    "tolerance")
    def _check_amounts(self):
        for levy in self:
            if min(levy.rate_ground, levy.rate_other, levy.minimum, levy.maximum,
                   levy.tax_rate, levy.tolerance) < 0:
                raise ValidationError(self.env._("%(levy)s: rates and amounts cannot be "
                                                 "negative.", levy=levy.name))
            if levy.maximum and levy.maximum < levy.minimum:
                raise ValidationError(self.env._("%(levy)s: the maximum is below the minimum.",
                                                 levy=levy.name))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("state", "draft") != "draft":
                raise UserError(self.env._(
                    "A levy is adopted or put back to draft with its buttons only."))
        return super().create(vals_list)

    def write(self, vals):
        own = self.env.context.get("bf_merchant_levy_action") is _OWN_ACTION
        if "district_id" in vals and self.env["bf.merchant.city.list"].search_count(
                [("levy_id", "in", self.ids)]):
            raise UserError(self.env._(
                "City lists were matched to the premises of this district: the levy year "
                "stays in it."))
        if "state" in vals and not own:
            raise UserError(self.env._(
                "A levy is adopted or put back to draft with its buttons only."))
        frozen = set(vals) & self._frozen_fields()
        if frozen and not own and self.filtered(lambda l: l.state == "adopted"):
            raise UserError(self.env._(
                "An adopted levy cannot be changed. Put it back to draft first."))
        return super().write(vals)

    def _frozen_fields(self):
        return {"year", "district_id", "rate_ground", "rate_other", "minimum", "maximum",
                "tax_rate", "line_ids"}

    @api.model
    def _adopted_lines_of(self, premises=None, occupations=None):
        """Lines of adopted levies that point to these premises or occupations."""
        domain = [("levy_id.state", "=", "adopted")]
        if premises is not None:
            domain.append(("premises_id", "in", premises.ids))
        if occupations is not None:
            domain.append(("occupation_id", "in", occupations.ids))
        return self.env["bf.merchant.levy.line"].sudo().search(domain)

    def unlink(self):
        if self.filtered(lambda l: l.state == "adopted"):
            raise UserError(self.env._("An adopted levy cannot be deleted."))
        return super().unlink()

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def action_simulate(self):
        for levy in self:
            if levy.state == "adopted":
                raise UserError(self.env._(
                    "%(levy)s is adopted: its simulation is frozen.", levy=levy.name))
            levy.line_ids.unlink()
            day = levy.reference_date
            # Archived premises too: one still occupied on the reference date is a member,
            # and is named rather than left out.
            premises = self.env["bf.merchant.premises"].with_context(active_test=False).search(
                [("district_id", "=", levy.district_id.id)])
            values = []
            for place in premises:
                occupation = place._occupation_on(day)
                if not occupation:
                    continue
                values.append(levy._line_values(place, occupation))
            self.env["bf.merchant.levy.line"].create(values)
            levy.simulated_on = fields.Datetime.now()
        return True

    def _line_values(self, place, occupation):
        """What one establishment pays. Missing data is named, never priced at zero."""
        self.ensure_one()
        building = place.building_id
        issues = []
        if not place.area:
            issues.append(self.env._("no floor area on the premises"))
        if not building.total_area:
            issues.append(self.env._("no total premises area on the assessment unit"))
        if not building.nonres_value:
            issues.append(self.env._("no non-residential value on the assessment unit"))
        if place.area and building.total_area and place.area > building.total_area:
            issues.append(self.env._("the premises is larger than all the premises of its "
                                     "unit together"))
        rate = self.rate_ground if place.floor == "ground" else self.rate_other
        if not rate:
            issues.append(self.env._("no rate for this floor in the levy year"))
        if not place.active:
            issues.append(self.env._("the premises is archived, but occupied on the "
                                     "reference date"))
        values = {
            "levy_id": self.id,
            "premises_id": place.id,
            "occupation_id": occupation.id,
            "partner_id": occupation.partner_id.id,
            "establishment": occupation.display_name,
            "premises_name": place.display_name,
            "floor": place.floor,
            "area": place.area,
            "unit_area": building.total_area,
            "unit_value": building.nonres_value,
            "rate": rate,
        }
        if issues:
            values.update(base=0.0, fee_raw=0.0, fee=0.0, clamp="none",
                          issue="; ".join(issues))
            return values
        base = building.nonres_value * place.area / building.total_area
        raw = base * rate / 100.0
        fee, clamp = raw, "none"
        if self.minimum and fee < self.minimum:
            fee, clamp = self.minimum, "floor"
        if self.maximum and fee > self.maximum:
            fee, clamp = self.maximum, "ceiling"
        rounding = self.currency_id.rounding or 0.01
        values.update(
            base=float_round(base, precision_rounding=rounding),
            fee_raw=float_round(raw, precision_rounding=rounding),
            fee=float_round(fee, precision_rounding=rounding),
            clamp=clamp,
            issue=False,
        )
        return values

    def _check_draft(self):
        if self.filtered(lambda l: l.state == "adopted"):
            raise UserError(self.env._(
                "The simulation of an adopted levy is frozen. Put the levy back to draft "
                "first."))

    def action_adopt(self):
        for levy in self:
            if not levy.line_ids:
                raise UserError(self.env._(
                    "%(levy)s has no simulation: simulate it before adopting it.",
                    levy=levy.name))
        self.with_context(bf_merchant_levy_action=_OWN_ACTION).write({"state": "adopted"})
        return True

    def action_reopen(self):
        self.with_context(bf_merchant_levy_action=_OWN_ACTION).write({"state": "draft"})
        return True


class MerchantLevyLine(models.Model):
    _name = "bf.merchant.levy.line"
    _description = "Simulated levy of an establishment"
    _order = "levy_id, premises_id"

    levy_id = fields.Many2one("bf.merchant.levy", string="Levy year", required=True,
                              index=True, ondelete="cascade")
    company_id = fields.Many2one(related="levy_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="levy_id.currency_id")
    # Restrict, never cascade: a cascade runs in the database, past unlink() and its
    # guard, and took lines out of an adopted levy without a trace.
    # The premises and the occupation unlink() remove the lines of a draft first.
    premises_id = fields.Many2one("bf.merchant.premises", string="Premises unit",
                                  required=True, index=True, ondelete="restrict")
    occupation_id = fields.Many2one("bf.merchant.occupation", string="Occupation",
                                    required=True, index=True, ondelete="restrict")
    # What the levy said when it was simulated: none of it follows the register.
    partner_id = fields.Many2one("res.partner", string="Business", readonly=True,
                                 ondelete="restrict")
    establishment = fields.Char(string="Establishment", readonly=True)
    premises_name = fields.Char(string="Premises when simulated", readonly=True)
    floor = fields.Selection(FLOORS, string="Floor",
                             help="The floor when the simulation was made.")
    area = fields.Float(digits=(12, 2), string="Floor area")
    unit_area = fields.Float(digits=(12, 2), string="Unit's premises area")
    unit_value = fields.Monetary(string="Unit's non-residential value")
    base = fields.Monetary(string="Taxable base")
    rate = fields.Float(digits=(12, 6), string="Rate (%)")
    fee_raw = fields.Monetary(string="Before minimum and maximum")
    fee = fields.Monetary(string="Levy")
    clamp = fields.Selection([("none", "None"), ("floor", "Minimum"), ("ceiling", "Maximum")],
                             string="Bound", default="none")
    taxes = fields.Monetary(compute="_compute_total", store=True, string="Sales taxes")
    total = fields.Monetary(compute="_compute_total", store=True, string="With taxes")
    issue = fields.Char(string="Missing data")

    @api.model_create_multi
    def create(self, vals_list):
        levies = self.env["bf.merchant.levy"].browse(
            {v.get("levy_id") for v in vals_list if v.get("levy_id")})
        levies._check_draft()
        return super().create(vals_list)

    def write(self, vals):
        self.levy_id._check_draft()
        if vals.get("levy_id"):
            self.env["bf.merchant.levy"].browse(vals["levy_id"])._check_draft()
        return super().write(vals)

    def unlink(self):
        self.levy_id._check_draft()
        return super().unlink()

    @api.depends("fee", "levy_id.tax_rate")
    def _compute_total(self):
        for line in self:
            rounding = line.currency_id.rounding or 0.01
            line.taxes = float_round(line.fee * line.levy_id.tax_rate / 100.0,
                                     precision_rounding=rounding)
            line.total = line.fee + line.taxes
