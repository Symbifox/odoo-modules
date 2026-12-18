from odoo import models

from .membership import SETTLED


class MembershipAssembly(models.Model):
    _inherit = "bf.membership.assembly"

    def _eligible_voters(self):
        """An establishment votes as a premises, not as a contact.

        The establishments that are members on the reference date and have paid the
        levy vote (Cities and Towns Act, s. 458.23). If the occupant changed since,
        the successor holds the vote on the day of the assembly (s. 458.30); a
        premises standing vacant that day has no vote. The other members of the
        company are left to bf_membership_assembly as they are.
        """
        eligible = {partner: value for partner, value in super()._eligible_voters().items()
                    if not value[0].sudo().occupation_id}
        day = self.record_date
        meeting_day = self._meeting_day() or day
        Membership = self.env["bf.membership"].sudo()
        members = Membership.search([
            ("company_id", "=", self.company_id.id),
            ("occupation_id", "!=", False),
            ("type_id.voting", "=", True),
            ("state", "in", ("active", "expired", "withdrawn")),
            ("date_start", "<=", day),
            ("date_end", ">=", day),
        ]).filtered(lambda m: m.state != "withdrawn"
                    or (m.withdrawal_date and m.withdrawal_date > day))
        for membership in members:
            holder = membership._holder_on(meeting_day)
            if holder and holder.payment_state in SETTLED and holder.state != "refused":
                partner = holder.partner_id.with_env(self.env)
                eligible[partner] = (holder.with_env(self.env), False)
        return eligible

    def _sync_voters(self):
        """bf_membership_assembly names the delegate of an organization on the reference
        date; the vote of an establishment is held on the day of the assembly, by an
        occupant that may have moved in since. Its delegate of that day fills the
        lines left without one."""
        result = super()._sync_voters()
        meeting_day = self._meeting_day()
        if meeting_day:
            for line in self.voter_ids.filtered(
                    lambda v: not v.representative_id and v.membership_id.sudo().occupation_id):
                representative = line.member_id._voting_representatives(meeting_day)[:1]
                if representative:
                    line.representative_id = representative
        return result
