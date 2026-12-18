from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError

from .membership import _OWN, LIVE, OWN_KEY, SETTLED

SOURCE = "bf_merchant_district"


class MerchantLevy(models.Model):
    _inherit = "bf.merchant.levy"

    memberships_created = fields.Boolean(
        readonly=True, copy=False,
        help="The establishments of this year are members: every move entered in the "
             "register from now on updates their memberships.")
    membership_ids = fields.One2many("bf.membership", "levy_id", string="Memberships")
    membership_count = fields.Integer(compute="_compute_membership_count")

    def _compute_membership_count(self):
        for levy in self:
            levy.membership_count = len(levy.membership_ids)

    def write(self, vals):
        if "memberships_created" in vals and self.env.context.get(OWN_KEY) is not _OWN:
            raise UserError(self.env._(
                "The memberships of a levy year are created with their button only."))
        return super().write(vals)

    def _period_end(self):
        self.ensure_one()
        return self.district_id.fiscal_year_start(self.year + 1) - timedelta(days=1)

    def action_reopen(self):
        given = self.filtered(lambda l: l.sudo().memberships_created)
        if given:
            raise UserError(self.env._(
                "%(levy)s gave its establishments their memberships, and their votes: it "
                "is not reopened.", levy=given[0].name))
        return super().action_reopen()

    def action_create_memberships(self):
        """One membership per establishment levied: the occupant of the reference date
        (Cities and Towns Act, s. 458.29), then whoever succeeded it in the premises
        during the year (s. 458.30). Run again, it adds only what is missing."""
        self.check_access("write")
        for levy in self:
            if levy.state != "adopted":
                raise UserError(self.env._(
                    "%(levy)s is not adopted: its establishments are not known yet.",
                    levy=levy.name))
            if not levy.district_id.membership_type_id:
                raise UserError(self.env._(
                    "%(district)s has no membership category: create it on the district "
                    "first.", district=levy.district_id.name))
        for levy in self.sudo():
            before = len(levy.membership_ids)
            levy.with_context(**{OWN_KEY: _OWN}).memberships_created = True
            levy._sync_memberships()
            created = len(levy.membership_ids) - before
            if created:
                levy._message_log(body=self.env._(
                    "%(count)s membership(s) created, one per establishment levied and per "
                    "successor.", count=created))
        return True

    def _meets(self, spans):
        """The levy years whose period meets one of the spans (start, end or False)."""
        return self.filtered(lambda levy: any(
            (not end or end >= levy.reference_date) and (not start or start <= levy._period_end())
            for start, end in spans))

    def _sync_memberships(self, premises=None):
        """Bring the memberships of the year in line with the register, whatever the
        order the moves were entered in: the same occupations give the same members.

        Per premises levied, the chain of its occupants over the year: the occupant of
        the reference date, then each later one. Each gets a membership from the day
        it moved in (or the reference date) to the end of the year, withdrawn the day
        after it left; each later one succeeds the previous one and takes over its
        payment. A membership whose occupation left the chain (a move corrected or
        deleted) is withdrawn, or deleted if it never made anyone a member.
        """
        Occupation = self.env["bf.merchant.occupation"].sudo().with_context(active_test=False)
        for levy in self.sudo().filtered(lambda l: l.memberships_created and l.state == "adopted"):
            start, end = levy.reference_date, levy._period_end()
            membership_type = levy.district_id.membership_type_id
            lines = levy.line_ids.filtered("occupation_id")
            if premises is not None:
                lines = lines.filtered(lambda l: l.premises_id in premises)
            existing = levy.membership_ids._own()
            for line in lines:
                place = line.premises_id
                chain = Occupation.search([
                    ("premises_id", "=", place.id), ("date_start", "<=", end),
                    "|", ("date_end", "=", False), ("date_end", ">=", start),
                ], order="date_start, id").filtered(
                    lambda o: o == line.occupation_id or o.date_start > start)
                previous = existing.browse()
                kept = existing.browse()
                for occupation in chain:
                    membership = existing.filtered(lambda m: m.occupation_id == occupation)
                    begin = max(occupation.date_start, start)
                    if not membership:
                        membership = existing.create(levy._membership_vals(
                            occupation, membership_type, begin, end, previous))
                        existing |= membership
                    else:
                        updates = {}
                        if membership.date_start != begin or membership.date_end != end:
                            # Both together: written alone, `date_start` would let the
                            # category recompute the end of the period.
                            updates.update(date_start=begin, date_end=end)
                        if membership.successor_of_id != previous:
                            updates["successor_of_id"] = previous.id or False
                        if updates:
                            membership.write(updates)
                    left = occupation.date_end
                    membership._leave_on(
                        left + timedelta(days=1) if left and left < end else False,
                        self.env._("The occupant left the premises on %(day)s.", day=left))
                    kept |= membership
                    previous = membership
                strays = existing.filtered(
                    lambda m: m not in kept and m.occupation_id.premises_id == place)
                strays._drop()
                existing = existing.exists()
            # An occupation moved to a premises that owes nothing this year.
            levied = levy.line_ids.premises_id
            scope = premises if premises is not None else existing.occupation_id.premises_id
            existing.filtered(
                lambda m: m.occupation_id.premises_id in scope
                and m.occupation_id.premises_id not in levied)._drop()
            existing = existing.exists()
        return True

    def _membership_vals(self, occupation, membership_type, begin, end, previous):
        self.ensure_one()
        vals = {
            "partner_id": occupation._establishment_partner().id,
            "type_id": membership_type.id,
            "company_id": self.company_id.id,
            "date_start": begin,
            "date_end": end,
            "occupation_id": occupation.id,
            "levy_id": self.id,
            "successor_of_id": previous.id or False,
            "payment_state": "to_pay",
            "source": SOURCE,
            "external_ref": "levy:%s/occupation:%s" % (self.id, occupation.id),
        }
        if previous and previous.payment_state in SETTLED:
            vals.update({
                "payment_state": previous.payment_state,
                "payment_source": "succession",
                "payment_date": previous.payment_date,
                "payment_reference": previous.display_name,
                "city_list_id": previous.city_list_id.id,
            })
        return vals

    def action_view_memberships(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Memberships"),
            "res_model": "bf.membership",
            "view_mode": "list,form",
            "domain": [("levy_id", "=", self.id)],
        }


class Membership(models.Model):
    _inherit = "bf.membership"

    def _leave_on(self, day, reason):
        """Withdrawn on `day`, or back in if the register no longer says it left."""
        today = fields.Date.context_today(self)
        for membership in self:
            if day:
                if membership.state != "withdrawn":
                    membership.write({"state": "withdrawn", "withdrawal_date": day,
                                      "withdrawal_reason": reason})
                elif membership.withdrawal_date != day:
                    membership.write({"withdrawal_date": day, "withdrawal_reason": reason})
            elif membership.state == "withdrawn":
                settled = membership.payment_state in SETTLED
                state = "expired" if membership.date_end < today else (
                    "active" if settled else "waiting")
                membership.write({"state": state, "withdrawal_date": False,
                                  "withdrawal_reason": False})

    def _drop(self):
        for membership in self:
            if membership._never_member():
                membership.unlink()
            elif membership.state in LIVE or membership.state == "expired" \
                    or membership.successor_of_id:
                # Out of the chain: it succeeds nobody, and no vote passes through it.
                membership.write({
                    "state": "withdrawn",
                    "successor_of_id": False,
                    "withdrawal_date": membership.date_start,
                    "withdrawal_reason": self.env._(
                        "The register no longer puts this occupant in the premises during "
                        "the year."),
                })
