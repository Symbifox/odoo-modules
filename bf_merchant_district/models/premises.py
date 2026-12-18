from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

import re

from ..tools import _plain, address_key, suite_words

_ONE_DAY = timedelta(days=1)

FLOORS = [
    ("ground", "Ground floor"),
    ("upper", "Upper floor"),
    ("basement", "Basement"),
]


class MerchantPremises(models.Model):
    """A premises of the district: the place, not the business.

    The member of the association is the establishment, and the establishment is a
    premises occupied by someone. When the occupant changes, the new one takes over
    the rights and duties of the previous one (Cities and Towns Act, s. 458.30): the
    premises is what carries that history.

    Whether it is occupied is read on a date, never stored: an occupation that ends
    tonight must leave the premises vacant tomorrow without a cron having run.
    """

    _name = "bf.merchant.premises"
    _description = "Premises unit"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "district_id, name"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    building_id = fields.Many2one("bf.merchant.building", string="Assessment unit",
                                  required=True, index=True, ondelete="restrict",
                                  check_company=True, tracking=True)
    district_id = fields.Many2one(related="building_id.district_id", store=True, index=True)
    company_id = fields.Many2one(related="building_id.company_id", store=True, index=True)
    active = fields.Boolean(default=True, tracking=True)
    unit_label = fields.Char(string="Suite", tracking=True,
                             help="The suite or the civic number of the premises inside "
                                  "the building, as it is written on its door.")
    floor = fields.Selection(FLOORS, required=True, default="ground", tracking=True)
    area = fields.Float(string="Floor area", digits=(12, 2), tracking=True)
    owner_id = fields.Many2one(related="building_id.owner_id", string="Owner")
    under_works = fields.Boolean(string="Under works", tracking=True,
                                 help="Being fitted out or renovated. Shown beside the "
                                      "vacancy, never in place of it.")
    available_for_lease = fields.Boolean(string="Available for lease", tracking=True)
    note = fields.Html()

    occupation_ids = fields.One2many("bf.merchant.occupation", "premises_id",
                                     string="Occupations")
    occupancy_state = fields.Selection(
        [("occupied", "Occupied"), ("vacant", "Vacant")], string="Today",
        compute="_compute_occupancy", search="_search_occupancy_state")
    current_occupation_id = fields.Many2one("bf.merchant.occupation",
                                            compute="_compute_occupancy",
                                            string="Current occupation")
    current_partner_id = fields.Many2one("res.partner", compute="_compute_occupancy",
                                         string="Occupant")
    current_trade_name = fields.Char(compute="_compute_occupancy", string="Trade name")
    vacant_since = fields.Date(compute="_compute_occupancy",
                               help="The day after the last occupation ended. Empty when "
                                    "the premises was never occupied in the register.")

    @api.depends("building_id.street", "unit_label")
    def _compute_name(self):
        for premises in self:
            parts = [premises.building_id.street or ""]
            if premises.unit_label:
                parts.append(premises.unit_label)
            premises.name = ", ".join(p for p in parts if p)

    def _suite_words(self):
        self.ensure_one()
        return suite_words(self.unit_label)

    def _address_keys(self):
        """The keys a city list may write this premises under.

        The building's address with the suite; and when the suite is a civic number of
        its own ("2652" in a building at "2650-2656 rue Verval"), that number on the
        building's street. Only inside the building's range of numbers: suite 300 of
        4200 boulevard Saint-Laurent is not 300 boulevard Saint-Laurent.
        """
        self.ensure_one()
        keys = []
        base = address_key(self.building_id.street or "")
        suites = self._suite_words()
        suite = next(iter(suites)) if len(suites) == 1 else None
        if base:
            keys.append((base[0], base[1], suite))
            if suite and suite.isdigit() and suite != base[0] \
                    and self._in_civic_range(int(suite)):
                keys.append((suite, base[1], None))
        return keys

    def _in_civic_range(self, number):
        span = re.search(r"\b(\d+)\s+(?:a\s+)?(\d+)\b",
                         _plain((self.building_id.street or "").replace("-", " a ")))
        return bool(span) and int(span.group(1)) <= number <= int(span.group(2))

    @api.constrains("unit_label", "building_id", "active")
    def _check_unique_suite(self):
        for premises in self.filtered("active"):
            words = premises._suite_words()
            twins = premises.building_id.premises_ids.filtered(
                lambda p: p != premises and p.active and p._suite_words() == words)
            if twins:
                raise ValidationError(self.env._(
                    "%(building)s already has a premises %(suite)s: two premises of one "
                    "unit need two suites, or no city line could tell them apart.",
                    building=premises.building_id.display_name,
                    suite=premises.unit_label or self.env._("without a suite")))

    def _occupation_on(self, day):
        """The occupation in force on that day, or an empty recordset."""
        self.ensure_one()
        return self.occupation_ids.filtered(
            lambda o: o.date_start <= day and (not o.date_end or o.date_end >= day))[:1]

    @api.depends("occupation_ids.date_start", "occupation_ids.date_end",
                 "occupation_ids.partner_id", "occupation_ids.trade_name")
    @api.depends_context("tz")
    def _compute_occupancy(self):
        today = fields.Date.context_today(self)
        for premises in self:
            current = premises._occupation_on(today)
            premises.current_occupation_id = current
            premises.current_partner_id = current.partner_id
            premises.current_trade_name = current.display_name if current else False
            premises.occupancy_state = "occupied" if current else "vacant"
            if current:
                premises.vacant_since = False
            else:
                ended = premises.occupation_ids.filtered(
                    lambda o: o.date_end and o.date_end < today).mapped("date_end")
                premises.vacant_since = (max(ended) + _ONE_DAY) if ended else False

    def _search_occupancy_state(self, operator, value):
        if operator not in ("=", "!="):
            raise UserError(self.env._("Unsupported search on occupancy."))
        today = fields.Date.context_today(self)
        current = [("date_start", "<=", today),
                   "|", ("date_end", "=", False), ("date_end", ">=", today)]
        wants_occupied = (value == "occupied") == (operator == "=")
        return [("occupation_ids", "any" if wants_occupied else "not any", current)]

    def action_change_occupant(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Change of occupant"),
            "res_model": "bf.merchant.occupation.change",
            "view_mode": "form",
            "target": "new",
            "context": {"default_premises_id": self.id},
        }


    def write(self, vals):
        if "building_id" in vals:
            moved = self.filtered(lambda p: p.building_id.id != vals["building_id"])
            adopted = self.env["bf.merchant.levy"]._adopted_lines_of(premises=moved)
            if adopted:
                raise UserError(self.env._(
                    "%(premises)s is charged in the adopted levy %(levy)s: it stays in its "
                    "assessment unit.", premises=adopted[0].premises_id.display_name,
                    levy=adopted[0].levy_id.name))
        return super().write(vals)

    def unlink(self):
        adopted = self.env["bf.merchant.levy"]._adopted_lines_of(premises=self)
        if adopted:
            raise UserError(self.env._(
                "%(premises)s is charged in the adopted levy %(levy)s: archive it instead.",
                premises=adopted[0].premises_id.display_name, levy=adopted[0].levy_id.name))
        self.env["bf.merchant.levy.line"].sudo().search(
            [("premises_id", "in", self.ids)]).unlink()
        return super().unlink()
