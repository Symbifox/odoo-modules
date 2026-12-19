from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date

from odoo.addons.bf_insurance.models.policy import HELD_STATES

STATUS = [
    ("not_required", "Not on the road"),
    ("covered", "Covered"),
    ("expiring", "Expiring"),
    ("uncovered", "Not covered"),
]


class FleetVehicleState(models.Model):
    _inherit = "fleet.vehicle.state"

    bf_insurance_required = fields.Boolean(
        string="Must be insured",
        default=True,
        help="A vehicle in this status is on the road: a policy in force must cover it.",
    )


class FleetVehicle(models.Model):
    _inherit = "fleet.vehicle"

    bf_insurance_policy_ids = fields.Many2many(
        "bf.insurance.policy",
        "bf_insurance_policy_fleet_vehicle_rel",
        "vehicle_id",
        "policy_id",
        string="Insurance policies",
        groups="bf_insurance.group_bf_insurance_user",
        readonly=True,
        copy=False,
    )
    bf_insurance_status = fields.Selection(
        STATUS,
        string="Insurance",
        compute="_compute_bf_insurance_status",
        search="_search_bf_insurance_status",
    )
    bf_insurance_until = fields.Date(
        string="Insured until", compute="_compute_bf_insurance_status"
    )
    bf_insurance_activity_id = fields.Many2one(
        "mail.activity",
        string="Insurance reminder",
        ondelete="set null",
        readonly=True,
        copy=False,
        index="btree_not_null",
        groups="base.group_system",
    )

    def _bf_insurance_required(self):
        self.ensure_one()
        return self.active and (not self.state_id or self.state_id.bf_insurance_required)

    def _bf_insurance_policies(self):
        """Held policies that can cover these vehicles, read whatever the
        reader's rights: the status is shown to fleet users too. In a form
        being edited, the vehicles are new records: their saved self is what
        the policies list."""
        companies = self.company_id
        domain = [
            ("state", "in", HELD_STATES),
            ("coverage_ids.coverage_type_id.covers_vehicles", "=", True),
            "|",
            ("vehicle_ids", "in", self._origin.ids),
            ("covers_all_vehicles", "=", True),
        ]
        if not self.filtered(lambda v: not v.company_id):
            domain.append(("company_id", "in", companies.ids))
        return self.env["bf.insurance.policy"].sudo().search(domain)

    def _bf_insurance_covering(self, policies, day):
        self.ensure_one()
        return policies.filtered(
            lambda p: p._is_in_force(day)
            and (not self.company_id or p.company_id == self.company_id)
            and (p.covers_all_vehicles or self._origin in p.vehicle_ids)
        )

    def _bf_insurance_status_on(self, policies, day):
        """(status, covered until) on the day. Covered until follows the
        periods that chain: a held renewal listing the vehicle extends it."""
        self.ensure_one()
        if not self._bf_insurance_required():
            return "not_required", False
        covering = self._bf_insurance_covering(policies, day)
        if not covering:
            return "uncovered", False
        until = max(covering.mapped("date_end"))
        last = covering
        for _i in range(20):
            nxt = self._bf_insurance_covering(policies, until)
            if not nxt:
                break
            last = nxt
            until = max(nxt.mapped("date_end"))
        # The lead time of the period that ends last: the one to renew.
        lead = max(last.filtered(lambda p: p.date_end == until).mapped("renewal_lead_days") or [30])
        if until <= day + relativedelta(days=lead):
            return "expiring", until
        return "covered", until

    @api.depends("active", "state_id", "company_id")
    def _compute_bf_insurance_status(self):
        today = fields.Date.context_today(self)
        policies = self._bf_insurance_policies()
        for vehicle in self:
            vehicle.bf_insurance_status, vehicle.bf_insurance_until = (
                vehicle._bf_insurance_status_on(policies, today)
            )

    def _search_bf_insurance_status(self, operator, value):
        if operator not in ("=", "!=", "in", "not in"):
            return [("id", "=", 0)]
        values = [value] if isinstance(value, str) or not value else list(value)
        vehicles = self.with_context(active_test=False).search([])
        matching = vehicles.filtered(lambda v: v.bf_insurance_status in values)
        positive = operator in ("=", "in")
        return [("id", "in" if positive else "not in", matching.ids)]

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any("bf_insurance_policy_ids" in vals for vals in vals_list):
            raise UserError(self.env._("A vehicle is added to a policy from the policy."))
        return super().create(vals_list)

    def write(self, vals):
        if "bf_insurance_policy_ids" in vals and not self.env.su:
            # From the policy: its write closes the reminders and is tracked.
            raise UserError(self.env._("A vehicle is added to a policy from the policy."))
        res = super().write(vals)
        if "company_id" in vals:
            self._bf_insurance_leave_other_companies()
        if {"active", "state_id", "company_id"}.intersection(vals):
            self._bf_insurance_refresh(create=False)
        return res

    def _bf_insurance_leave_other_companies(self):
        """A vehicle moved to another company leaves the policies of the old
        one: they no longer insure it, and their list would not save."""
        for vehicle in self.sudo().filtered("company_id"):
            # Policies still running only: a past period keeps its record of
            # what it covered (a claim reported late).
            for policy in vehicle.bf_insurance_policy_ids.filtered(
                lambda p: p.company_id != vehicle.company_id
                and p.state in ("draft", "active", "renewing")
            ):
                policy.vehicle_ids = [fields.Command.unlink(vehicle.id)]
                policy._message_log(
                    body=self.env._(
                        "%s moved to another company: taken off this policy.",
                        vehicle.display_name,
                    )
                )

    # ── Reminder ────────────────────────────────────────────────────────────
    def _bf_insurance_refresh(self, create=True):
        """Close the reminder of a vehicle that no longer needs one; with
        ``create``, give one to each vehicle on the road that no policy covers."""
        vehicles = self.sudo().with_context(active_test=False).exists()
        if not vehicles:
            return
        today = fields.Date.context_today(self)
        policies = vehicles._bf_insurance_policies()
        uncovered = vehicles.filtered(
            lambda v: v._bf_insurance_status_on(policies, today)[0] == "uncovered"
        )
        settled = (vehicles - uncovered).filtered("bf_insurance_activity_id")
        for vehicle in settled:
            activity = vehicle.bf_insurance_activity_id.exists()
            if activity:
                user = activity.user_id
                loc = vehicle.with_context(lang=user.lang or self.env.lang)
                feedback = (
                    loc.env._("Covered by a policy in force.")
                    if vehicle._bf_insurance_required()
                    else loc.env._("No longer on the road.")
                )
                activity.with_context(lang=user.lang or self.env.lang).action_feedback(
                    feedback=feedback
                )
            # Deleted (the link empties itself), or archived when its type
            # keeps done activities (bf_insurance empties the link then).
        if not create:
            return
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        for vehicle in uncovered:
            if vehicle.bf_insurance_activity_id.exists():
                continue
            user = vehicle._bf_insurance_reminder_user()
            if not user:
                continue
            lang = user.lang or self.env.lang
            loc = vehicle.with_context(lang=lang)
            vehicle.bf_insurance_activity_id = loc.activity_schedule(
                activity_type_id=todo.id if todo else False,
                date_deadline=today,
                summary=loc.env._("Insure %s", vehicle.display_name),
                note=loc.env._(
                    "As of %(day)s, no automobile policy in force covers %(vehicle)s. "
                    "Add it to the policy that should cover it, or set a status that "
                    "takes it off the road.",
                    day=format_date(loc.env, today, lang_code=lang),
                    vehicle=vehicle.display_name,
                ),
                user_id=user.id,
            )

    def _bf_insurance_reminder_user(self):
        """Someone who can open the vehicle: its fleet manager when they hold
        insurance rights, else an insurance administrator of the company with
        fleet rights, else the fleet manager alone, who can at least pass it on."""
        self.ensure_one()
        company = self.company_id or self.env.company

        def usable(user):
            return user and user.active and not user._is_superuser() and not user.share

        def fleet(user):
            return usable(user) and user.has_group("fleet.fleet_group_user")

        manager = self.manager_id
        if not (manager and company in manager.company_ids):
            manager = self.env["res.users"]
        if fleet(manager) and manager.has_group("bf_insurance.group_bf_insurance_user"):
            return manager
        admins = self.env.ref("bf_insurance.group_bf_insurance_manager").sudo().users.filtered(
            lambda u: fleet(u) and company in u.company_ids
        )
        if admins:
            return admins[:1]
        return manager if fleet(manager) else self.env["res.users"]

    @api.model
    def _cron_bf_insurance_vehicles(self):
        self.with_context(active_test=False).search(
            ["|", ("active", "=", True), ("bf_insurance_activity_id", "!=", False)]
        )._bf_insurance_refresh()

    def action_bf_insurance_policies(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Insurance policies"),
            "res_model": "bf.insurance.policy",
            "view_mode": "list,form",
            "domain": [("id", "in", self.bf_insurance_policy_ids.ids)],
        }
