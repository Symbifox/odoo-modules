from datetime import date, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

MONTHS = [(str(m), str(m)) for m in range(1, 13)]


class MerchantDistrict(models.Model):
    """A commercial district and the association that serves it.

    In Quebec, a *société de développement commercial*: every establishment of the
    district is a member by law (Cities and Towns Act, s. 458.22), and the levy is
    charged to whoever occupies the premises on the first day of the fiscal year
    (s. 458.29). That day is the reference date of everything in this module.
    """

    _name = "bf.merchant.district"
    _description = "Merchant district"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, index=True,
                                 default=lambda self: self.env.company, tracking=True)
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)
    regime = fields.Selection(
        [("lcv", "Cities and Towns Act (Quebec)"),
         ("montreal", "Charter of Ville de Montréal, Schedule C"),
         ("other", "Other framework")],
        string="Legal framework", required=True, default="lcv", tracking=True,
        help="A Montréal association created before 21 September 2017 stays under the "
             "Cities and Towns Act, sections 458.1 to 458.44. The Charter's own regime "
             "(Schedule C, sections 79.1 to 79.8) covers the associations formed or "
             "re-formed after that date.",
    )
    municipality_id = fields.Many2one(
        "res.partner", string="Municipality", check_company=True,
        help="The city or the borough that approves the budget, adopts the levy by-law, "
             "bills the members and hands the money over.",
        tracking=True,
    )
    fiscal_start_month = fields.Selection(MONTHS, string="Fiscal year starts (month)",
                                          required=True, default="1")
    fiscal_start_day = fields.Integer(string="Fiscal year starts (day)", required=True,
                                      default=1)
    description = fields.Html(string="Perimeter",
                              help="The streets and the limits of the district, as the "
                                   "by-law describes them.")

    building_ids = fields.One2many("bf.merchant.building", "district_id",
                                   string="Assessment units")
    premises_ids = fields.One2many("bf.merchant.premises", "district_id", string="Premises")
    levy_ids = fields.One2many("bf.merchant.levy", "district_id", string="Levy years")

    premises_count = fields.Integer(compute="_compute_indicators")
    occupied_count = fields.Integer(string="Occupied", compute="_compute_indicators")
    vacant_count = fields.Integer(string="Vacant", compute="_compute_indicators")
    vacancy_rate = fields.Float(string="Vacancy rate (%)", compute="_compute_indicators",
                                digits=(5, 1))
    turnover_count = fields.Integer(
        string="New occupants, last 12 months", compute="_compute_indicators",
        help="Occupations that started in the last 365 days and took over a premises "
             "that someone else had occupied before.")
    turnover_rate = fields.Float(string="Turnover (%)", compute="_compute_indicators",
                                 digits=(5, 1))

    def write(self, vals):
        if {"fiscal_start_month", "fiscal_start_day", "company_id"} & set(vals):
            adopted = self.levy_ids.filtered(lambda l: l.state == "adopted")
            changed = [f for f in ("fiscal_start_month", "fiscal_start_day", "company_id")
                       if f in vals and any(
                           (d[f].id if f == "company_id" else d[f]) != vals[f]
                           for d in adopted.district_id)]
            if adopted and changed:
                raise UserError(self.env._(
                    "%(levy)s is adopted: its reference date, and the company it belongs "
                    "to, cannot change. Put it back to draft first.",
                    levy=adopted[0].name))
        return super().write(vals)

    @api.constrains("fiscal_start_month", "fiscal_start_day")
    def _check_fiscal_start(self):
        for district in self:
            try:
                date(2001, int(district.fiscal_start_month), district.fiscal_start_day)
            except ValueError:
                raise ValidationError(self.env._(
                    "%(district)s: the fiscal year cannot start on day %(day)s of month "
                    "%(month)s.", district=district.name, day=district.fiscal_start_day,
                    month=district.fiscal_start_month)) from None

    def fiscal_year_start(self, year):
        """The first day of the fiscal year that bears this number."""
        self.ensure_one()
        return date(year, int(self.fiscal_start_month), self.fiscal_start_day)

    def _compute_indicators(self):
        today = fields.Date.context_today(self)
        since = today - timedelta(days=365)
        Occupation = self.env["bf.merchant.occupation"]
        for district in self:
            premises = district.premises_ids.filtered("active")
            occupied = premises.filtered(lambda p: p._occupation_on(today))
            district.premises_count = len(premises)
            district.occupied_count = len(occupied)
            district.vacant_count = len(premises) - len(occupied)
            district.vacancy_rate = (100.0 * district.vacant_count / len(premises)
                                     if premises else 0.0)
            started = Occupation.search([
                ("premises_id", "in", premises.ids),
                ("date_start", ">", since), ("date_start", "<=", today)])
            # A first occupant of a premises is growth, not turnover.
            turnover = started.filtered(lambda o: o._previous_occupation())
            district.turnover_count = len(turnover)
            district.turnover_rate = (100.0 * len(turnover) / len(premises)
                                      if premises else 0.0)

    def action_open_vacant(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bf_merchant_district.action_bf_merchant_premises")
        action["domain"] = [("district_id", "=", self.id), ("occupancy_state", "=", "vacant")]
        action["context"] = {"default_district_id": self.id}
        return action
