from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression

# 🔴 Python objects, not strings: a context value set by an RPC call is JSON, and can
# never be one of these. Only the module's own passes carry them.
#   OWN_KEY: the membership of an establishment follows the register and the city's
#            lists; only the passes of this module write it.
#   SKIP_KEY: the daily pass of bf_membership leaves those memberships alone.
OWN_KEY = "bf_merchant_district_own"
SKIP_KEY = "bf_merchant_district_skip"
_OWN = object()
_SKIP = object()

LIVE = ("draft", "waiting", "active")
SETTLED = ("paid", "exempt")

# What makes the vote of an establishment: who, for which premises and year, paid or not.
GUARDED = {
    "partner_id", "type_id", "company_id", "date_start", "date_end",
    "payment_state", "payment_source", "payment_date", "payment_reference",
    "occupation_id", "levy_id", "city_list_id", "successor_of_id", "withdrawal_date",
}
DISTRICT_ONLY = {"occupation_id", "levy_id", "city_list_id", "successor_of_id"}


class Membership(models.Model):
    _inherit = "bf.membership"

    payment_source = fields.Selection(
        selection_add=[("city", "The city (list of payers)"),
                       ("succession", "Succession of the previous occupant")],
        ondelete={"city": "set null", "succession": "set null"})
    occupation_id = fields.Many2one(
        "bf.merchant.occupation", string="Establishment", readonly=True, index=True,
        ondelete="set null", copy=False,
        help="The occupation of a premises that makes this member: one membership, and "
             "one vote, per establishment.")
    premises_id = fields.Many2one(related="occupation_id.premises_id", string="Premises unit")
    district_id = fields.Many2one(related="occupation_id.district_id", string="District")
    levy_id = fields.Many2one("bf.merchant.levy", string="Levy year", readonly=True,
                              index=True, ondelete="restrict", copy=False)
    city_list_id = fields.Many2one(
        "bf.merchant.city.list", string="Paid on the list", readonly=True, copy=False,
        ondelete="set null",
        help="The city's list of payers the payment was read from.")
    successor_of_id = fields.Many2one(
        "bf.membership", string="Succeeds", readonly=True, copy=False, index=True,
        ondelete="set null",
        help="The membership of the previous occupant of the premises, whose rights and "
             "duties the new occupant takes over.")

    _sql_constraints = [
        ("occupation_levy_uniq", "unique(occupation_id, levy_id)",
         "An establishment has one membership per levy year."),
    ]

    # ------------------------------------------------------------------
    # The module's own passes
    # ------------------------------------------------------------------

    def _own(self):
        return self.sudo().with_context(**{OWN_KEY: _OWN})

    def _is_own(self):
        return self.env.context.get(OWN_KEY) is _OWN

    def _district_types(self, type_ids):
        return self.env["bf.merchant.district"].sudo().with_context(active_test=False).search(
            [("membership_type_id", "in", list(type_ids))]).membership_type_id

    @api.model_create_multi
    def create(self, vals_list):
        if not self._is_own():
            types = {v.get("type_id") or self.env.context.get("default_type_id")
                     for v in vals_list} - {None, False}
            if any(DISTRICT_ONLY & {k for k, v in vals.items() if v} for vals in vals_list) \
                    or (types and self._district_types(types)):
                raise UserError(self.env._(
                    "The membership of an establishment is created from an adopted levy "
                    "year, not by hand."))
        return super().create(vals_list)

    def write(self, vals):
        if not self._is_own():
            district = self.sudo().filtered("occupation_id")
            touched = GUARDED & vals.keys()
            if (district and touched) or (DISTRICT_ONLY & {k for k, v in vals.items() if v}):
                raise UserError(self.env._(
                    "The membership of an establishment follows the register and the city's "
                    "lists: %(fields)s change by the district's passes, not by hand.",
                    fields=", ".join(sorted(touched or DISTRICT_ONLY & vals.keys()))))
            if vals.get("type_id") and self._district_types({vals["type_id"]}):
                raise UserError(self.env._(
                    "The membership of an establishment is created from an adopted levy "
                    "year, not by hand."))
            if district and vals.get("state") in ("draft", "refused", "withdrawn"):
                raise UserError(self.env._(
                    "An establishment stays a member while it occupies its premises: its "
                    "membership ends when the register says it left."))
        return super().write(vals)

    def unlink(self):
        if not self._is_own() and self.sudo().filtered("occupation_id"):
            raise UserError(self.env._(
                "The membership of an establishment follows the register: it is not "
                "deleted by hand."))
        return super().unlink()

    def _holds_on(self, day):
        """This membership's occupant is in the premises on `day`, and a member."""
        occupation = self.occupation_id
        return (bool(occupation) and occupation.date_start <= day
                and (not occupation.date_end or occupation.date_end >= day)
                and (self.state != "withdrawn"
                     or (self.withdrawal_date and self.withdrawal_date > day)))

    def _holder_on(self, day):
        """Who holds this establishment's vote on `day`: this membership while its
        occupant is there, then its successors in the same levy year (Cities and Towns
        Act, s. 458.30). Nobody on a day the premises stands vacant, nor once the
        occupant of the year left after the end of the year."""
        self.ensure_one()
        membership = self.sudo()
        seen = set()
        while membership and membership.id not in seen:
            seen.add(membership.id)
            if membership._holds_on(day):
                return membership
            following = membership.search([
                ("successor_of_id", "=", membership.id), ("occupation_id", "!=", False),
                ("levy_id", "=", membership.levy_id.id), ("date_start", "<=", day),
            ], order="date_start, id").filtered(
                lambda m: m.state != "withdrawn" or m.withdrawal_date > m.date_start)[:1]
            membership = following
        return self.browse()

    @api.model
    def _search_display_name(self, operator, value):
        # The search by member number is the membership role's (membership_guard): the
        # district staff finds an establishment by its name.
        if not self.env.su and not self.env.user.has_group("bf_membership.group_membership_user"):
            return [("partner_id.name", operator, value)]
        return super()._search_display_name(operator, value)

    # ------------------------------------------------------------------
    # The daily pass of bf_membership
    # ------------------------------------------------------------------

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get(SKIP_KEY) is _SKIP:
            domain = expression.AND([domain, [("occupation_id", "=", False)]])
        return super()._search(domain, *args, **kwargs)

    def _without_establishments(self):
        return self.with_context(**{SKIP_KEY: _SKIP})

    def _create_due_renewals(self, company, today):
        result = super(Membership, self._without_establishments())._create_due_renewals(
            company, today)
        # The filtered searches may have filled the cache of the partners' memberships.
        self.env["res.partner"].invalidate_model(["membership_ids"])
        return result

    def _send_due_reminders(self, company, today):
        result = super(Membership, self._without_establishments())._send_due_reminders(
            company, today)
        self.env["res.partner"].invalidate_model(["membership_ids"])
        return result

    def action_renew(self):
        if self.filtered("occupation_id"):
            raise UserError(self.env._(
                "The membership of an establishment is not renewed: the next levy year "
                "creates the next one."))
        return super().action_renew()


class MergePartnerAutomatic(models.TransientModel):
    _inherit = "base.partner.merge.automatic.wizard"

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        partners = self.env["res.partner"].browse(partner_ids).exists() | (
            dst_partner or self.env["res.partner"])
        self._check_membership_merge(partners)
        if self.env["bf.merchant.occupation"].sudo().with_context(active_test=False).search_count(
                [("establishment_partner_id", "in", partners.ids)]):
            raise UserError(self.env._(
                "An establishment's contact is its own member, one per occupation: it is not "
                "merged."))
        return super()._merge(partner_ids, dst_partner=dst_partner, extra_checks=extra_checks)
