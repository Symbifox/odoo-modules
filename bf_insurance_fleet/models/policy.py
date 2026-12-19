from odoo import api, fields, models

# A change to any of these can cover a vehicle or stop covering it.
COVER_FIELDS = {
    "vehicle_ids", "covers_all_vehicles", "state", "date_start", "date_end",
    "coverage_ids", "company_id",
}


class BfInsurancePolicy(models.Model):
    _inherit = "bf.insurance.policy"

    vehicle_ids = fields.Many2many(
        "fleet.vehicle",
        "bf_insurance_policy_fleet_vehicle_rel",
        "policy_id",
        "vehicle_id",
        string="Vehicles",
        check_company=True,
        copy=True,
        tracking=True,
        help="The vehicles listed on the policy. A renewal starts with the same list.",
    )
    covers_all_vehicles = fields.Boolean(
        string="Covers the whole fleet",
        copy=True,
        tracking=True,
        help="A fleet policy: every vehicle of the company is covered, listed or not.",
    )
    vehicle_count = fields.Integer(compute="_compute_vehicle_count")
    covers_vehicles = fields.Boolean(compute="_compute_covers_vehicles")

    @api.depends("vehicle_ids")
    def _compute_vehicle_count(self):
        for policy in self:
            policy.vehicle_count = len(policy.sudo().vehicle_ids)

    @api.depends("coverage_ids.coverage_type_id.covers_vehicles")
    def _compute_covers_vehicles(self):
        for policy in self:
            policy.covers_vehicles = any(
                policy.coverage_ids.coverage_type_id.mapped("covers_vehicles")
            )

    def _track_get_fields(self):
        """The vehicle list is tracked for those who can read vehicles: for an
        insurance user without fleet rights, reading it would refuse the whole
        write (a premium, a note)."""
        fields_ = super()._track_get_fields()
        if fields_ and not self.env.su and not self.env.user.has_group("fleet.fleet_group_user"):
            fields_ = fields_ - {"vehicle_ids"}
        return fields_

    def _bf_fleet_vehicles(self):
        """Every vehicle these policies can cover, or could until now."""
        vehicles = self.env["fleet.vehicle"].sudo().with_context(active_test=False)
        found = self.sudo().vehicle_ids
        fleet = self.sudo().filtered("covers_all_vehicles")
        if fleet:
            # A vehicle without a company is covered by any fleet policy.
            found |= vehicles.search(
                ["|", ("company_id", "in", fleet.company_id.ids), ("company_id", "=", False)]
            )
        return found

    def write(self, vals):
        touched = COVER_FIELDS.intersection(vals)
        before = self._bf_fleet_vehicles() if touched else None
        res = super().write(vals)
        if touched:
            # Close at once the reminders of vehicles now covered; the
            # scheduled action raises those of vehicles no longer covered.
            (before | self._bf_fleet_vehicles())._bf_insurance_refresh(create=False)
        return res

    def action_view_vehicles(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Vehicles"),
            "res_model": "fleet.vehicle",
            "view_mode": "list,form",
            "domain": [("id", "in", self.vehicle_ids.ids)],
            "context": {"active_test": False},
        }
