import re

from odoo import api, fields, models
from odoo.exceptions import UserError


class MerchantBuilding(models.Model):
    """An assessment unit: the building as the city's property roll knows it.

    The levy formula of a Montréal borough divides the non-residential value of the
    unit among its premises in proportion to their floor area, so the value and the
    total area belong here and not on each premises: two premises of one building
    must never carry two different values.
    """

    _name = "bf.merchant.building"
    _description = "Assessment unit"
    _inherit = ["mail.thread"]
    _order = "district_id, street"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    district_id = fields.Many2one("bf.merchant.district", string="District", required=True,
                                  index=True, ondelete="restrict", check_company=True,
                                  tracking=True)
    company_id = fields.Many2one(related="district_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)
    active = fields.Boolean(default=True)
    street = fields.Char(string="Address", required=True, tracking=True)
    city = fields.Char()
    zip = fields.Char(string="Postal code")
    roll_number = fields.Char(
        string="Roll number", index=True, tracking=True,
        help="The number of the unit on the city's property assessment roll. It is what "
             "the city's lists are matched on first.")
    roll_digits = fields.Char(compute="_compute_roll_digits", store=True, index=True,
                              help="The roll number without its spaces and dashes: what "
                                   "two numbers are compared on.")
    owner_id = fields.Many2one("res.partner", string="Owner", tracking=True,
                               check_company=True)
    nonres_value = fields.Monetary(
        string="Non-residential value", tracking=True,
        help="The non-residential part of the unit's value on the assessment roll.")
    total_area = fields.Float(
        string="Total premises area", tracking=True, digits=(12, 2),
        help="The floor area of all the premises of the unit, in the same unit as the "
             "premises' own area (m² or ft², but the same everywhere).")
    premises_ids = fields.One2many("bf.merchant.premises", "building_id", string="Premises")
    premises_count = fields.Integer(compute="_compute_premises_count")

    _sql_constraints = [
        ("roll_number_district_uniq", "unique(district_id, roll_digits)",
         "Two assessment units of one district cannot share a roll number."),
    ]

    @api.depends("street", "city")
    def _compute_name(self):
        for building in self:
            building.name = ", ".join(p for p in (building.street, building.city) if p)

    @api.depends("roll_number")
    def _compute_roll_digits(self):
        for building in self:
            building.roll_digits = re.sub(r"\D", "", building.roll_number or "") or False

    def _compute_premises_count(self):
        for building in self:
            building.premises_count = len(building.premises_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("roll_number"):
                vals["roll_number"] = vals["roll_number"].strip() or False
        return super().create(vals_list)

    def write(self, vals):
        if "district_id" in vals:
            moved = self.filtered(lambda b: b.district_id.id != vals["district_id"])
            adopted = self.env["bf.merchant.levy"]._adopted_lines_of(
                premises=moved.with_context(active_test=False).premises_ids)
            if adopted:
                raise UserError(self.env._(
                    "%(premises)s is charged in the adopted levy %(levy)s: its assessment "
                    "unit stays in the district.",
                    premises=adopted[0].premises_id.display_name,
                    levy=adopted[0].levy_id.name))
        if vals.get("roll_number"):
            vals["roll_number"] = vals["roll_number"].strip() or False
        return super().write(vals)
