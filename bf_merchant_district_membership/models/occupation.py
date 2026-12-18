from odoo import api, fields, models

# What the chain of occupants of a premises is made of.
CHAIN_FIELDS = {"premises_id", "date_start", "date_end"}


class MerchantOccupation(models.Model):
    _inherit = "bf.merchant.occupation"

    establishment_partner_id = fields.Many2one(
        "res.partner", string="Establishment contact", readonly=True, copy=False,
        ondelete="restrict", check_company=True,
        help="The member of the association: an organization under the business, named "
             "after the sign and placed at the premises. A business with two premises has "
             "two, and two votes.")
    membership_ids = fields.One2many("bf.membership", "occupation_id", string="Memberships")

    def _establishment_partner(self):
        """The establishment's contact, created the first time it is needed."""
        self.ensure_one()
        if self.establishment_partner_id:
            return self.establishment_partner_id
        building = self.premises_id.building_id
        partner = self.env["res.partner"].sudo().create({
            "name": "%s (%s)" % (self.display_name, self.premises_id.display_name),
            "is_company": True,
            "parent_id": self.partner_id.id,
            "type": "other",
            "street": self.premises_id.display_name,
            "city": building.city,
            "zip": building.zip,
            "company_id": self.company_id.id,
        })
        self.sudo().establishment_partner_id = partner
        self._name_delegate()
        return partner

    def _name_delegate(self):
        """An organization does not vote: a person votes for it. The contact person of the
        occupation, if it belongs to the business, carries the establishment's vote,
        unless somebody already does. A delegate already named is never replaced here:
        the managers change it with the delegates of bf_membership, and the change is
        dated there."""
        today = fields.Date.context_today(self)
        for occupation in self.sudo():
            person = occupation.contact_id
            establishment = occupation.establishment_partner_id
            if not establishment or not person or person.is_company:
                continue
            if person.commercial_partner_id != occupation.partner_id.commercial_partner_id:
                continue
            if occupation.date_end and occupation.date_end < today:
                continue
            if establishment.delegate_ids.filtered(lambda d: d.voting and d._in_office(today)):
                continue
            self.env["bf.membership.delegate"].sudo().create({
                "organization_id": establishment.id,
                "partner_id": person.id,
                "voting": True,
                # From the day the occupant moved in, as far as the register knows: the
                # list of voters looks for the delegate on the reference date.
                "date_from": occupation.date_start or today,
                "note": self.env._("Contact person of the occupation"),
            })

    def _close_delegates(self):
        """The occupant left: nobody votes for its establishment after its last day."""
        for occupation in self.sudo().filtered("date_end"):
            last = occupation.date_end
            for delegate in occupation.establishment_partner_id.delegate_ids.filtered(
                    lambda d: not d.date_to or d.date_to > last):
                delegate.date_to = max(last, delegate.date_from or last)

    def _spans(self):
        return [(o.date_start, o.date_end) for o in self]

    def _resync_memberships(self, premises, spans):
        """Only the levy years the change meets: a move of 2026 leaves 2024 alone."""
        levies = self.env["bf.merchant.levy"].sudo().search([
            ("district_id", "in", premises.district_id.ids),
            ("memberships_created", "=", True)])
        levies._meets(spans)._sync_memberships(premises)

    def _close_foreign_delegates(self):
        """The business of the occupation was corrected: whoever votes for another
        business leaves, and the establishment takes the new name."""
        today = fields.Date.context_today(self)
        for occupation in self.sudo().filtered("establishment_partner_id"):
            establishment = occupation.establishment_partner_id
            establishment.write({
                "parent_id": occupation.partner_id.id,
                "name": "%s (%s)" % (occupation.display_name, occupation.premises_id.display_name),
            })
            business = occupation.partner_id.commercial_partner_id
            for delegate in establishment.delegate_ids.filtered(
                    lambda d: d.partner_id.commercial_partner_id != business
                    and (not d.date_to or d.date_to >= today)):
                delegate.date_to = max(today, delegate.date_from or today)
            occupation._name_delegate()

    @api.model_create_multi
    def create(self, vals_list):
        occupations = super().create(vals_list)
        occupations._resync_memberships(occupations.premises_id, occupations._spans())
        return occupations

    def write(self, vals):
        before, spans = self.premises_id, self._spans()
        result = super().write(vals)
        if "partner_id" in vals:
            self._close_foreign_delegates()
        if vals.get("contact_id"):
            self._name_delegate()
        if vals.get("date_end"):
            self._close_delegates()
        if CHAIN_FIELDS & vals.keys():
            self._resync_memberships(before | self.premises_id, spans + self._spans())
        return result

    def unlink(self):
        premises, spans = self.premises_id, self._spans()
        memberships = self.sudo().membership_ids._own()
        for membership in memberships:
            if membership._never_member():
                membership.unlink()
            else:
                membership.write({
                    "state": "withdrawn",
                    "successor_of_id": False,
                    "withdrawal_date": membership.date_start,
                    "withdrawal_reason": self.env._(
                        "The occupation was deleted from the register."),
                })
        result = super().unlink()
        self._resync_memberships(premises, spans)
        return result
