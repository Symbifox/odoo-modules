from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class MerchantOccupation(models.Model):
    """Someone occupies a premises from one day to another.

    The establishment, member of the association, is this occupation. Two occupations
    of one premises never overlap: the levy is charged to the single occupant of the
    reference date, and a register where two businesses hold the same premises that day
    cannot say who it is.
    """

    _name = "bf.merchant.occupation"
    _description = "Occupation of a premises"
    _inherit = ["mail.thread"]
    _order = "premises_id, date_start desc"
    _check_company_auto = True

    premises_id = fields.Many2one("bf.merchant.premises", string="Premises unit", required=True,
                                  index=True, ondelete="restrict", check_company=True,
                                  tracking=True)
    district_id = fields.Many2one(related="premises_id.district_id", store=True, index=True)
    company_id = fields.Many2one(related="premises_id.company_id", store=True, index=True)
    partner_id = fields.Many2one("res.partner", string="Business", required=True, index=True,
                                 tracking=True, check_company=True,
                                 help="The business that occupies the premises: the taxpayer "
                                      "the city bills.")
    trade_name = fields.Char(string="Trade name", tracking=True,
                             help="The name on the sign, when it is not the business's own "
                                  "name.")
    contact_id = fields.Many2one("res.partner", string="Contact person", check_company=True,
                                 domain="[('parent_id', '=', partner_id)]")
    category_id = fields.Many2one("bf.merchant.category", string="Commercial category",
                                  tracking=True)
    date_start = fields.Date(string="From", required=True, tracking=True)
    date_end = fields.Date(string="Until", tracking=True,
                           help="The last day of the occupation. Empty while it lasts.")
    is_current = fields.Boolean(string="Current", compute="_compute_is_current",
                                search="_search_is_current")
    note = fields.Text()

    @api.depends("trade_name", "partner_id")
    def _compute_display_name(self):
        for occupation in self:
            occupation.display_name = occupation.trade_name or occupation.partner_id.name or ""

    @api.depends("date_start", "date_end")
    @api.depends_context("tz")
    def _compute_is_current(self):
        today = fields.Date.context_today(self)
        for occupation in self:
            occupation.is_current = bool(
                occupation.date_start and occupation.date_start <= today
                and (not occupation.date_end or occupation.date_end >= today))

    def _search_is_current(self, operator, value):
        today = fields.Date.context_today(self)
        current = ["&", ("date_start", "<=", today),
                   "|", ("date_end", "=", False), ("date_end", ">=", today)]
        if (operator == "=") == bool(value):
            return current
        return ["!"] + current

    @api.constrains("date_start", "date_end", "premises_id")
    def _check_dates(self):
        for occupation in self:
            if occupation.date_end and occupation.date_end < occupation.date_start:
                raise ValidationError(self.env._(
                    "%(name)s: an occupation cannot end before it starts.",
                    name=occupation.display_name))
            # Read the siblings from the database, not from the cache: two occupations
            # created in one call must see each other. In sudo: the integrity of the
            # register cannot depend on what the writer is allowed to read.
            siblings = self.sudo().search([("premises_id", "=", occupation.premises_id.id),
                                    ("id", "!=", occupation.id)])
            for other in siblings:
                if occupation._overlaps(other):
                    raise ValidationError(self.env._(
                        "%(premises)s: %(name)s (from %(start)s) overlaps %(other)s (from "
                        "%(other_start)s). Close the first occupation the day before the "
                        "next one starts.",
                        premises=occupation.premises_id.display_name,
                        name=occupation.display_name, start=occupation.date_start,
                        other=other.display_name, other_start=other.date_start))

    def _overlaps(self, other):
        self.ensure_one()
        # An open end runs forever.
        ends_before = self.date_end and self.date_end < other.date_start
        starts_after = other.date_end and other.date_end < self.date_start
        return not (ends_before or starts_after)

    def _previous_occupation(self):
        """The occupation of the same premises that ended last before this one."""
        self.ensure_one()
        return self.search([("premises_id", "=", self.premises_id.id),
                            ("date_start", "<", self.date_start),
                            ("id", "!=", self.id)], order="date_start desc", limit=1)

    def write(self, vals):
        if {"premises_id", "date_start", "date_end"} & set(vals):
            # An occupation an adopted levy charged must still hold its premises on that
            # levy's reference date: the levy, and the vote it gives, rest on it. Checked
            # before writing, on the values to come.
            for line in self.env["bf.merchant.levy"]._adopted_lines_of(occupations=self):
                occupation, day = line.occupation_id, line.levy_id.reference_date
                premises = vals.get("premises_id", occupation.premises_id.id)
                start = fields.Date.to_date(vals.get("date_start", occupation.date_start))
                end = fields.Date.to_date(vals["date_end"]) if "date_end" in vals \
                    else occupation.date_end
                if premises != line.premises_id.id or start > day or (end and end < day):
                    raise UserError(self.env._(
                        "%(name)s is charged in the adopted levy %(levy)s as the occupant of "
                        "%(premises)s on %(day)s: it must still hold it that day.",
                        name=occupation.display_name, levy=line.levy_id.name,
                        premises=line.premises_id.display_name, day=day))
        return super().write(vals)

    def unlink(self):
        """An occupation an adopted levy charged stays: the levy is a decision taken on
        it. One only a draft simulation uses leaves that simulation with it."""
        Levy = self.env["bf.merchant.levy"]
        adopted = Levy._adopted_lines_of(occupations=self)
        if adopted:
            raise UserError(self.env._(
                "%(name)s is charged in the adopted levy %(levy)s: it cannot be deleted. "
                "End it with a date instead.", name=adopted[0].occupation_id.display_name,
                levy=adopted[0].levy_id.name))
        self.env["bf.merchant.levy.line"].sudo().search(
            [("occupation_id", "in", self.ids)]).unlink()
        return super().unlink()
