import calendar

import pytz
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

# States in which the policy is a contract the company holds. A draft is a
# quote or a renewal not yet bound; a cancelled policy covers nothing.
HELD_STATES = ("active", "renewing", "renewed")

# Written only by the policy's own actions and its scheduled action: a write
# by hand (RPC included) would skip the rules they enforce, such as "at least
# one coverage" or "the reminder comes before the expiry".
PROTECTED_FIELDS = {
    "state",
    "renewal_reminder_done",
    "renewal_activity_id",
    "was_in_force",
    "date_cancelled",
}


def _same_length_after(start, end, new_start):
    """End of a period that starts on new_start and lasts as long as
    start..end. Whole months stay whole months, a period ending on the last
    day of a month ends on the last day of a month (Aug 31 to Feb 28 renews
    to Aug 31, not Aug 28); anything else keeps its number of days."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    start_last = start.day == calendar.monthrange(start.year, start.month)[1]
    end_last = end.day == calendar.monthrange(end.year, end.month)[1]
    if months > 0 and (start.day == end.day or (start_last and end_last)):
        new_end = new_start + relativedelta(months=months)
        if start_last and end_last:
            new_end = new_end + relativedelta(day=31)
        return new_end
    return new_start + (end - start)


class BfInsurancePolicy(models.Model):
    _name = "bf.insurance.policy"
    _description = "Insurance policy or bond"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_end desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    policy_number = fields.Char(string="Policy number", tracking=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one(
        "res.users",
        string="Responsible",
        required=True,
        default=lambda self: self.env.user,
        tracking=True,
        domain="[('share', '=', False)]",
        help="Receives the renewal reminder.",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("active", "In force"),
            ("renewing", "Renewal in progress"),
            ("renewed", "Renewed"),
            ("expired", "Expired"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        required=True,
        tracking=True,
        copy=False,
        readonly=True,
    )
    insurer_id = fields.Many2one(
        "res.partner", string="Insurer or surety", tracking=True
    )
    broker_id = fields.Many2one("res.partner", string="Broker", tracking=True)
    obligee_id = fields.Many2one(
        "res.partner",
        string="Obligee",
        help="For a bond: the party it guarantees, for instance the regulator "
        "that issues the licence.",
    )
    date_start = fields.Date(string="Start", required=True, tracking=True)
    date_end = fields.Date(
        string="Expiry",
        required=True,
        tracking=True,
        help="A policy usually ends at 12:01 a.m. on its expiry date: it no "
        "longer covers that day.",
    )
    premium = fields.Monetary(currency_field="currency_id", tracking=True)
    payment_frequency = fields.Selection(
        [
            ("annual", "Annual"),
            ("quarterly", "Quarterly"),
            ("monthly", "Monthly"),
            ("other", "Other"),
        ],
        default="annual",
    )
    trigger = fields.Selection(
        [("occurrence", "Occurrence"), ("claims_made", "Claims-made")],
        default="occurrence",
        required=True,
        tracking=True,
        help="Occurrence: covers what happens during the period, whenever the "
        "claim comes. Claims-made: covers claims made during the period, for "
        "work done after the retroactive date.",
    )
    retroactive_date = fields.Date(
        tracking=True,
        help="Claims-made only: work done before this date is not covered. "
        "Keep it from one renewal to the next.",
    )
    extended_reporting_until = fields.Date(
        string="Extended reporting until",
        copy=False,
        help="Claims-made only: claims made after the end of the period, up to "
        "this date, for work done during it, are still covered (tail).",
    )
    renewal_lead_days = fields.Integer(
        string="Reminder (days before expiry)",
        default=lambda self: self.env.company.bf_insurance_renewal_lead_days,
    )
    renewal_reminder_done = fields.Boolean(copy=False, readonly=True)
    # The reminder itself, found again by its id: its summary is translated
    # in the language of whoever created it, and follows the policy's name.
    renewal_activity_id = fields.Many2one(
        "mail.activity", copy=False, readonly=True, ondelete="set null", index="btree_not_null"
    )
    was_in_force = fields.Boolean(copy=False, readonly=True)
    previous_policy_id = fields.Many2one(
        "bf.insurance.policy",
        string="Previous period",
        copy=False,
        index=True,
        check_company=True,
        domain="[('company_id', '=', company_id), ('id', '!=', id)]",
    )
    next_policy_ids = fields.One2many(
        "bf.insurance.policy", "previous_policy_id", string="Next periods"
    )
    has_held_successor = fields.Boolean(compute="_compute_has_held_successor")
    coverage_ids = fields.One2many(
        "bf.insurance.coverage", "policy_id", string="Coverages", copy=True
    )
    endorsement_ids = fields.One2many(
        "bf.insurance.endorsement", "policy_id", string="Endorsements", copy=True
    )
    history_claim_count = fields.Integer(
        compute="_compute_history_claim_count",
        string="Claims (all periods)",
        groups="bf_insurance.group_bf_insurance_claims",
    )
    has_bond = fields.Boolean(compute="_compute_has_bond")
    date_cancelled = fields.Date(
        string="Cancelled on", copy=False, tracking=True, readonly=True
    )
    note = fields.Html()
    days_left = fields.Integer(compute="_compute_days_left", string="Days left")
    warning = fields.Text(compute="_compute_warning")

    _sql_constraints = [
        (
            "dates_ordered",
            "CHECK (date_end > date_start)",
            "The expiry must come after the start.",
        ),
    ]

    # ── Writes ──────────────────────────────────────────────────────────────
    def _internal(self):
        """The policy's own writes. Superuser mode, never a context key: a
        context comes from the client as it likes, ``su`` cannot. The user
        id stays the same, so tracking still names who clicked."""
        return self.sudo()

    def _check_protected(self, vals):
        if self.env.su:
            return
        touched = PROTECTED_FIELDS.intersection(vals)
        if touched:
            raise UserError(
                _(
                    "The status of a policy and its reminder change through its "
                    "buttons only (%s).",
                    ", ".join(sorted(touched)),
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # A new policy starts as a draft: putting it in force checks it.
            self._check_protected({k: v for k, v in vals.items() if v and k != "state"})
            if vals.get("state", "draft") != "draft":
                self._check_protected({"state": vals["state"]})
        return super().create(vals_list)

    def write(self, vals):
        self._check_protected(vals)
        if (
            "previous_policy_id" in vals
            and not self.env.su
            and self.filtered(lambda p: p.state != "draft")
        ):
            raise UserError(
                _("The previous period is chosen while the policy is a draft.")
            )
        if {"date_end", "renewal_lead_days"}.intersection(vals):
            # A new expiry or lead time: the reminder already given was for
            # the old one. Drop it; the scheduled action gives the right one.
            changed = self.filtered(
                lambda p: (
                    "date_end" in vals and p.date_end != fields.Date.to_date(vals["date_end"])
                )
                or (
                    "renewal_lead_days" in vals
                    and p.renewal_lead_days != vals["renewal_lead_days"]
                )
            )
            res = super().write(vals)
            if changed:
                changed._drop_renewal_reminder()
                # The broker extended a period that had already run out.
                for policy in changed.filtered(
                    lambda p: p.state == "expired"
                    and p.was_in_force
                    and not p.has_held_successor
                    and p.date_end > p._today()
                ):
                    policy._internal().state = policy._held_state()
            return res
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_never_held(self):
        for policy in self:
            if policy.state != "draft" or policy.was_in_force:
                raise UserError(
                    _("Cancel %s instead of deleting it: it was in force.", policy.name)
                )

    def unlink(self):
        prevs = self.previous_policy_id
        res = super().unlink()
        prevs.exists()._restore_from_dates()
        return res

    # ── Constraints ─────────────────────────────────────────────────────────
    @api.constrains("renewal_lead_days")
    def _check_lead_days(self):
        for policy in self:
            if policy.renewal_lead_days < 1:
                raise ValidationError(_("The reminder comes at least one day before the expiry."))

    @api.constrains("retroactive_date", "date_start")
    def _check_retroactive_date(self):
        for policy in self:
            if policy.retroactive_date and policy.retroactive_date > policy.date_start:
                raise ValidationError(
                    _("The retroactive date cannot come after the start of the period.")
                )

    @api.constrains("previous_policy_id", "company_id")
    def _check_previous_policy(self):
        for policy in self:
            if policy.next_policy_ids.filtered(lambda p: p.company_id != policy.company_id):
                raise ValidationError(
                    _("A renewal belongs to the same company as its previous period.")
                )
            seen = policy
            current = policy.previous_policy_id
            while current:
                if current in seen:
                    raise ValidationError(_("A policy cannot follow itself."))
                if current.company_id != policy.company_id:
                    raise ValidationError(
                        _("A renewal belongs to the same company as its previous period.")
                    )
                seen |= current
                current = current.previous_policy_id

    # ── Computes ────────────────────────────────────────────────────────────
    @api.depends("coverage_ids.coverage_type_id.category")
    def _compute_has_bond(self):
        for policy in self:
            policy.has_bond = any(
                c.coverage_type_id.category == "bond" for c in policy.coverage_ids
            )

    @api.depends("next_policy_ids.state")
    def _compute_has_held_successor(self):
        for policy in self:
            policy.has_held_successor = any(
                p.state in HELD_STATES for p in policy.next_policy_ids
            )

    @api.depends("date_end", "state")
    def _compute_days_left(self):
        today = fields.Date.context_today(self)
        for policy in self:
            if policy.state in HELD_STATES and policy.date_end:
                policy.days_left = (policy.date_end - today).days
            else:
                policy.days_left = 0

    def _chain(self):
        """This policy and every earlier period, newest first."""
        self.ensure_one()
        chain = self
        current = self.previous_policy_id
        while current and current not in chain:
            chain |= current
            current = current.previous_policy_id
        return chain

    def _all_periods(self):
        """Every period of the chain, earlier and later ones."""
        self.ensure_one()
        root = self._chain()[-1:]
        periods = root
        todo = root
        while todo:
            todo = todo.next_policy_ids - periods
            periods |= todo
        return periods | self

    def _compute_history_claim_count(self):
        Claim = self.env["bf.insurance.claim"]
        for policy in self:
            policy.history_claim_count = (
                Claim.search_count([("policy_id", "in", policy._all_periods().ids)])
                if policy.id
                else 0
            )

    @api.depends(
        "trigger",
        "retroactive_date",
        "date_start",
        "previous_policy_id.trigger",
        "previous_policy_id.retroactive_date",
        "previous_policy_id.date_start",
        "previous_policy_id.date_end",
        "previous_policy_id.extended_reporting_until",
    )
    def _compute_warning(self):
        for policy in self:
            policy.warning = "\n".join(policy._warnings()) or False

    def _warnings(self):
        """What a broker would want to hear about before the policy binds."""
        self.ensure_one()
        out = []
        prev = self.previous_policy_id
        if self.trigger == "claims_made" and not self.retroactive_date:
            out.append(
                _(
                    "Claims-made policy without a retroactive date: ask the "
                    "broker which date applies."
                )
            )
        if not prev or not self.date_start:
            return out
        if prev.date_end and self.date_start > prev.date_end:
            out.append(
                _(
                    "%(days)s day(s) without coverage between %(end)s and %(start)s.",
                    days=(self.date_start - prev.date_end).days,
                    end=format_date(self.env, prev.date_end),
                    start=format_date(self.env, self.date_start),
                )
            )
        if prev.trigger != "claims_made":
            return out
        if self.trigger == "claims_made":
            prev_retro = prev.retroactive_date or prev.date_start
            if self.retroactive_date and prev_retro and self.retroactive_date > prev_retro:
                out.append(
                    _(
                        "The retroactive date moves forward from %(old)s to %(new)s: "
                        "claims about work done between those dates are no longer "
                        "covered.",
                        old=format_date(self.env, prev_retro),
                        new=format_date(self.env, self.retroactive_date),
                    )
                )
        elif not (
            prev.extended_reporting_until
            and prev.date_end
            and prev.extended_reporting_until > prev.date_end
        ):
            out.append(
                _(
                    "The previous period was claims-made and this one is "
                    "occurrence: a claim made from now on about work done before "
                    "%(start)s is covered by neither, unless the previous policy "
                    "gets an extended reporting period.",
                    start=format_date(self.env, self.date_start),
                )
            )
        return out

    @api.onchange("coverage_ids")
    def _onchange_coverage_trigger(self):
        """A new policy whose coverages are all usually claims-made (errors
        and omissions, cyber) starts as claims-made."""
        if self._origin.id:
            return
        types = self.coverage_ids.coverage_type_id
        if types and all(t.default_trigger == "claims_made" for t in types):
            self.trigger = "claims_made"

    # ── Coverage in force ──────────────────────────────────────────────────
    def _is_in_force(self, day):
        """Held, and the day falls in the period. The expiry day itself is not
        covered (12:01 a.m.)."""
        self.ensure_one()
        return self.state in HELD_STATES and self.date_start <= day < self.date_end

    def _covered_until(self, day, coverage_type=None):
        """End of the coverage that starts with this policy, following the
        renewals already bound without a gap. With a coverage type, only the
        renewals that still carry it count."""
        self.ensure_one()
        end = self.date_end
        current = self
        seen = self
        while True:
            nxt = current.next_policy_ids.filtered(
                lambda p: p.state in HELD_STATES
                and p.date_start <= end
                and p not in seen
                and (
                    not coverage_type
                    or coverage_type in p.coverage_ids.coverage_type_id
                )
            )[:1]
            if not nxt:
                return end
            seen |= nxt
            end = max(end, nxt.date_end)
            current = nxt

    def _today(self):
        """Today where the person in charge works. The scheduled action runs
        as the superuser, whose time zone is not the company's."""
        self.ensure_one()
        tz = self.user_id.tz or self.company_id.partner_id.tz or self.env.context.get("tz")
        if tz:
            try:
                return fields.Datetime.now().replace(tzinfo=pytz.utc).astimezone(
                    pytz.timezone(tz)
                ).date()
            except pytz.UnknownTimeZoneError:
                pass
        return fields.Date.context_today(self)

    # ── State changes ───────────────────────────────────────────────────────
    def _held_state(self):
        """In force, renewing or renewed, from what follows the policy."""
        self.ensure_one()
        if self.has_held_successor:
            return "renewed"
        if self.next_policy_ids.filtered(lambda p: p.state == "draft"):
            return "renewing"
        return "active"

    def _restore_from_dates(self):
        """Back to what its dates say, once the renewal that followed it is
        gone (deleted, cancelled): in force with its reminder, or expired."""
        for policy in self:
            if policy.state not in ("renewing", "renewed"):
                continue
            if policy.next_policy_ids.filtered(
                lambda p: p.state in HELD_STATES + ("draft",)
            ):
                # Another renewal still follows it.
                if policy.state == "renewed" and not policy.has_held_successor:
                    policy._internal().state = "renewing"
                continue
            if policy.date_end <= policy._today():
                policy._internal().state = "expired"
            else:
                policy._internal().write(
                    {"state": "active", "renewal_reminder_done": False}
                )

    def action_activate(self):
        for policy in self:
            if policy.state != "draft":
                raise UserError(_("Only a draft can be put in force."))
            if not policy.coverage_ids:
                raise UserError(
                    _("Add at least one coverage before putting %s in force.", policy.name)
                )
            policy._internal().write(
                {
                    "state": "expired"
                    if policy.date_end <= policy._today() and not policy.has_held_successor
                    else policy._held_state(),
                    "was_in_force": True,
                    "renewal_reminder_done": False,
                }
            )
            prev = policy.previous_policy_id
            # A binder that comes after the expiry still renews the previous
            # period: it was expired, it is now renewed.
            if prev and prev.state in ("active", "renewing", "expired"):
                prev._internal().state = "renewed"
                prev._close_renewal_activities()
        return True

    def action_renew(self):
        self.ensure_one()
        if self.state not in ("active", "renewing", "expired") or self.has_held_successor:
            raise UserError(_("Only a policy in force or expired can be renewed."))
        draft = self.next_policy_ids.filtered(lambda p: p.state == "draft")[:1]
        if not draft:
            draft = self.with_context(mail_auto_subscribe_no_notify=True).copy(
                {
                    "previous_policy_id": self.id,
                    "date_start": self.date_end,
                    "date_end": _same_length_after(
                        self.date_start, self.date_end, self.date_end
                    ),
                    "premium": self.premium,
                }
            )
            if self.state == "active":
                self._internal().state = "renewing"
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": draft.id,
            "view_mode": "form",
        }

    def action_cancel(self):
        today = fields.Date.context_today(self)
        for policy in self:
            if policy.state == "cancelled":
                continue
            policy._internal().write({"state": "cancelled", "date_cancelled": today})
            policy._close_renewal_activities()
            policy.previous_policy_id._restore_from_dates()
        return True

    def action_draft(self):
        for policy in self:
            if policy.state != "cancelled":
                raise UserError(_("Only a cancelled policy goes back to draft."))
            policy._internal().write({"state": "draft", "date_cancelled": False})
        return True

    def action_view_claims(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Claims"),
            "res_model": "bf.insurance.claim",
            "view_mode": "list,form",
            "domain": [("policy_id", "in", self._all_periods().ids)],
            "context": {"default_policy_id": self.id},
        }

    # ── Reminders ───────────────────────────────────────────────────────────
    def _close_renewal_activities(self):
        activities = self.renewal_activity_id.exists()
        if not activities:
            return
        # Marking an activity done posts a message in the name of the current
        # user, which Odoo refuses when that user has no email address: the
        # reminder is then simply removed.
        if self.env.user.partner_id.email:
            activities.action_feedback(feedback=_("Renewal settled."))
        else:
            activities.unlink()

    def _drop_renewal_reminder(self):
        self.renewal_activity_id.exists().unlink()
        self._internal().write({"renewal_reminder_done": False})

    def _reminder_user(self):
        """Who gets the reminder: the person in charge, else who created the
        policy, else an insurance administrator of the company. Never an
        archived user nor the system account, who would see nothing."""
        self.ensure_one()

        def usable(user):
            return user and user.active and not user._is_superuser() and not user.share

        for user in (self.user_id, self.create_uid):
            if usable(user):
                return user
        admins = self.env.ref("bf_insurance.group_bf_insurance_manager").users
        return admins.filtered(
            lambda u: usable(u) and self.company_id in u.company_ids
        )[:1]

    @api.model
    def _cron_check_deadlines(self):
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        held = self.search([("state", "in", ("active", "renewing"))])
        # Expired first: a policy past its expiry needs no reminder.
        for policy in held.filtered(lambda p: p.date_end <= p._today()):
            policy._internal().state = "expired"
            lang = policy._reminder_user().lang or self.env.lang
            loc = policy.with_context(lang=lang)
            policy._message_log(
                body=loc.env._(
                    "Expired on %s.", format_date(loc.env, policy.date_end, lang_code=lang)
                )
            )
        for policy in held.filtered(lambda p: p.state in ("active", "renewing")):
            if policy.renewal_reminder_done:
                continue
            today = policy._today()
            if policy.date_end - relativedelta(days=policy.renewal_lead_days or 0) > today:
                continue
            if policy.renewal_activity_id.exists():
                policy._internal().renewal_reminder_done = True
                continue
            # A renewal drafted early and left aside still needs the reminder:
            # nothing is bound until it is put in force.
            user = policy._reminder_user()
            if not user:
                continue  # Retried each day until someone can receive it.
            lang = user.lang or self.env.lang
            loc = policy.with_context(lang=lang)
            end = format_date(loc.env, policy.date_end, lang_code=lang)
            activity = loc.activity_schedule(
                activity_type_id=todo.id if todo else False,
                date_deadline=min(
                    policy.date_end - relativedelta(days=1),
                    max(today, policy.date_end - relativedelta(days=30)),
                ),
                summary=loc.env._("Renew %s", policy.name),
                note=loc.env._(
                    "%(name)s expires on %(end)s. Review it with the broker "
                    "(changes in activity, payroll, claims) and get the "
                    "written binder before that date.",
                    name=policy.name,
                    end=end,
                ),
                user_id=user.id,
            )
            policy._internal().write(
                {"renewal_activity_id": activity.id, "renewal_reminder_done": True}
            )
        return True
