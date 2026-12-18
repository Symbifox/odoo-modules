from odoo import models
from odoo.exceptions import UserError

from .membership import SETTLED

# Gaps that say a line of a list of payers was not matched with certainty: a payment read
# through one of them could settle the wrong establishment.
UNCERTAIN = ("unmatched", "duplicate", "name")


class MerchantCityList(models.Model):
    _inherit = "bf.merchant.city.list"

    def action_record_payments(self):
        """Read the year's lists of payers into the establishments' memberships.

        Paid in full: the membership is settled, and names the list. Paid in part or
        not at all: it is to pay, and gives no vote (Cities and Towns Act, s. 458.23).
        Every pass reads every list of the year again: a corrected or complementary
        list changes the memberships it changes, both ways. A premises billed by no
        billing list owes the levy of the simulation.
        """
        self.check_access("write")
        for city_list in self:
            if city_list.kind != "payers" or not city_list.imported_on:
                raise UserError(self.env._(
                    "Payments are read from an imported list of payers."))
            levy = city_list.levy_id
            if not levy.sudo().memberships_created:
                raise UserError(self.env._(
                    "Create the memberships of %(levy)s first.", levy=levy.name))
            # Every list of the year: a premises on two lines of a billing list is billed
            # twice, and would read as paid in part.
            lists = self.search([("levy_id", "=", levy.id)])
            uncertain = self.env["bf.merchant.city.gap"].search_count([
                ("list_id", "in", lists.ids), ("state", "=", "open"),
                ("kind", "in", UNCERTAIN)])
            if uncertain:
                raise UserError(self.env._(
                    "%(count)s gap(s) of the lists of payers say a line was not matched "
                    "with certainty: settle them first, or a payment could go to the "
                    "wrong establishment.", count=uncertain))
            fees = {line.premises_id: line.fee for line in levy.line_ids}
            # The list that paid a premises: the latest list of payers that names it.
            paid_on = {}
            for payer in lists.filtered(lambda l: l.kind == "payers").sorted(
                    lambda l: (l.received_date or l.create_date.date(), l.id)):
                for place in payer.line_ids.premises_id:
                    paid_on[place] = payer
            status, _billing = city_list._payment_status(expected=fees)
            # The chain of each premises only: a membership dropped out of it (withdrawn
            # on its first day) is paid by nobody.
            memberships = levy.sudo().membership_ids._own().filtered(
                lambda m: m.occupation_id and m.state != "refused"
                and (m.state != "withdrawn" or m.withdrawal_date > m.date_start))
            settled = changed = 0
            for membership in memberships:
                paid = status.get(membership.premises_id, ("unpaid",))[0] == "paid"
                if paid:
                    payer = paid_on.get(membership.premises_id, city_list)
                    vals = {
                        "payment_state": "paid",
                        "payment_source": "succession" if membership.successor_of_id else "city",
                        "payment_date": membership.payment_date
                        if membership.payment_state in SETTLED else payer.received_date,
                        "payment_reference": payer.name,
                        "city_list_id": payer.id,
                    }
                    settled += 1
                else:
                    vals = {"payment_state": "to_pay", "payment_source": False,
                            "payment_date": False, "payment_reference": False,
                            "city_list_id": False}
                vals = {k: v for k, v in vals.items()
                        if (membership[k].id if hasattr(membership[k], "id") else membership[k])
                        != v}
                if vals:
                    if vals.get("payment_state") == "to_pay" and membership.payment_state in SETTLED:
                        # A settled payment goes back to "to pay" ALONE first: the
                        # accounting extension freezes the source, date and amount of a
                        # settled membership, and asks for exactly this order.
                        membership.write({"payment_state": "to_pay"})
                        vals.pop("payment_state")
                    if vals:
                        membership.write(vals)
                    changed += 1
            city_list._message_log(body=self.env._(
                "%(paid)s membership(s) paid, %(left)s to pay; %(changed)s changed by this "
                "pass.", paid=settled, left=len(memberships) - settled, changed=changed))
        return True
