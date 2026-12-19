from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_amount, format_date

PROTECTED = {"state", "reminder_activity_id", "checked_by_id", "checked_date"}
# What can still change on a checked certificate.
OPEN_ON_CHECKED = {
    "note", "user_id", "message_follower_ids", "activity_ids", "message_main_attachment_id",
}
# An expired certificate older than this no longer raises a reminder: the
# partner is likely gone. It stays listed in "Partners to follow up".
STALE_DAYS = 90

# Severity of a requirement status, worst last.
STATUS_ORDER = ["ok", "expiring", "short", "expired", "missing"]
STATUS = [
    ("ok", "Compliant"),
    ("expiring", "Expiring"),
    ("short", "Insufficient"),
    ("expired", "Expired"),
    ("missing", "Missing"),
]


class BfInsuranceCertificate(models.Model):
    """A certificate of insurance received from a partner. It is a picture at
    a date: what it says is only true until its expiry, and only once someone
    has checked it against the document."""

    _name = "bf.insurance.certificate"
    _description = "Certificate of insurance received"
    _inherit = ["mail.thread", "mail.activity.mixin", "bf.insurance.proof.mixin"]
    _order = "date_end desc, id desc"
    _check_company_auto = True
    _proof_fields = ("document_ids",)

    partner_id = fields.Many2one(
        "res.partner", string="Insured", required=True, index=True, tracking=True
    )
    commercial_partner_id = fields.Many2one(
        related="partner_id.commercial_partner_id",
        store=True,
        index=True,
        string="Insured company",
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one(
        "res.users",
        string="Responsible",
        required=True,
        default=lambda self: self.env.user,
        domain="[('share', '=', False)]",
        tracking=True,
    )
    insurer_id = fields.Many2one("res.partner", string="Insurer", tracking=True)
    broker_id = fields.Many2one("res.partner", string="Broker")
    policy_number = fields.Char(string="Policy number", tracking=True)
    date_start = fields.Date(string="Start", required=True, tracking=True)
    date_end = fields.Date(string="Expiry", required=True, tracking=True)
    state = fields.Selection(
        [("draft", "To check"), ("checked", "Checked"), ("rejected", "Rejected")],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    checked_by_id = fields.Many2one("res.users", string="Checked by", readonly=True, copy=False)
    checked_date = fields.Date(string="Checked on", readonly=True, copy=False)
    line_ids = fields.One2many(
        "bf.insurance.certificate.line", "certificate_id", string="Coverages", copy=True
    )
    additional_insured = fields.Boolean(
        help="The certificate names the company as additional insured, backed "
        "by an endorsement."
    )
    waiver = fields.Boolean(string="Waiver of subrogation")
    primary = fields.Boolean(string="Primary and non-contributory")
    notice_days = fields.Integer(string="Notice of cancellation (days)")
    document_ids = fields.Many2many(
        "ir.attachment",
        "bf_insurance_certificate_attachment_rel",
        "certificate_id",
        "attachment_id",
        string="Documents",
        copy=False,
        help="The certificate and its endorsements, as received.",
    )
    reminder_activity_id = fields.Many2one(
        "mail.activity", readonly=True, copy=False, ondelete="set null", index="btree_not_null"
    )
    note = fields.Text()
    gap_text = fields.Text(compute="_compute_gap_text", string="Gaps")

    _sql_constraints = [
        ("dates_ordered", "CHECK (date_end > date_start)", "The expiry must come after the start."),
    ]

    @api.depends("partner_id", "date_end", "date_start")
    def _compute_display_name(self):
        for cert in self:
            cert.display_name = self.env._(
                "%(partner)s, until %(end)s",
                partner=cert.partner_id.display_name or "",
                end=format_date(self.env, cert.date_end) if cert.date_end else "",
            )

    # ── Writes ──────────────────────────────────────────────────────────────
    def _check_protected(self, vals):
        if self.env.su:
            return
        touched = PROTECTED.intersection(k for k, v in vals.items() if k != "state" or v != "draft")
        if touched:
            raise UserError(
                self.env._("The status of a certificate changes through its buttons only.")
            )

    def _frozen_error(self):
        return UserError(
            self.env._(
                "A checked certificate is a record of what was received: "
                "record a new certificate instead of changing it."
            )
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_protected(vals)
        certs = super().create(vals_list)
        certs._adopt_proofs()
        certs._check_proof_links()
        return certs

    def write(self, vals):
        self._check_protected(vals)
        if (
            not self.env.su
            and self.filtered(lambda c: c.state == "checked")
            and set(vals) - OPEN_ON_CHECKED
        ):
            raise self._frozen_error()
        res = super().write(vals)
        if "document_ids" in vals:
            self._adopt_proofs()
            self._check_proof_links()
        return res

    # ── Actions ─────────────────────────────────────────────────────────────
    def action_check(self):
        for cert in self:
            if cert.state != "draft":
                raise UserError(self.env._("Only a certificate to check can be checked."))
            if not cert.line_ids:
                raise UserError(self.env._("Record the coverages the certificate shows."))
            if not cert.document_ids:
                raise UserError(
                    self.env._("Attach the certificate as received: it is the proof.")
                )
            cert.sudo().write(
                {
                    "state": "checked",
                    "checked_by_id": self.env.user.id,
                    "checked_date": fields.Date.context_today(self),
                }
            )
            # Reminders this certificate answers are closed now.
            self._refresh_reminders(cert.commercial_partner_id, cert.company_id, create=False)
        return True

    def action_reject(self):
        for cert in self:
            if cert.state != "draft":
                raise UserError(self.env._("Only a certificate to check can be rejected."))
            cert.sudo().state = "rejected"
        return True

    def action_draft(self):
        for cert in self:
            if cert.state != "rejected":
                raise UserError(self.env._("Only a rejected certificate goes back to check."))
            cert.sudo().state = "draft"
        return True

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        if self.filtered(lambda c: c.state == "checked"):
            raise UserError(self.env._("A checked certificate is kept as proof."))

    # ── Compliance ──────────────────────────────────────────────────────────
    def _min_amount(self, req, amount):
        """A requirement amount in the currency of this certificate."""
        if not amount or req.currency_id == self.currency_id:
            return amount
        return req.currency_id._convert(
            amount, self.currency_id, self.company_id, fields.Date.context_today(self)
        )

    @api.depends(
        "partner_id", "line_ids.coverage_type_id", "line_ids.limit_occurrence",
        "line_ids.limit_aggregate", "additional_insured", "waiver", "primary",
        "notice_days", "date_end",
    )
    def _compute_gap_text(self):
        for cert in self:
            profile = cert.commercial_partner_id.with_company(cert.company_id).sudo().bf_insurance_profile_id
            if not profile:
                cert.gap_text = False
                continue
            gaps = []
            for req in profile.line_ids:
                found = cert.line_ids.filtered(
                    lambda ln: ln.coverage_type_id == req.coverage_type_id
                )
                if not found:
                    gaps.append(
                        self.env._("%s: not on this certificate.", req.coverage_type_id.name)
                    )
                    continue
                gaps += [
                    self.env._(
                        "%(coverage)s: %(gap)s", coverage=req.coverage_type_id.name, gap=gap
                    )
                    for gap in cert._line_gaps(req, found)
                ]
            cert.gap_text = "\n".join(gaps) or False

    def _line_gaps(self, req, lines):
        """What a requirement line misses on these certificate lines."""
        _ = self.env._
        out = []
        need = self._min_amount(req, req.min_limit_occurrence)
        if need and max(lines.mapped("limit_occurrence")) < need:
            out.append(_("limit per occurrence below %s.", format_amount(self.env, need, self.currency_id)))
        need = self._min_amount(req, req.min_limit_aggregate)
        if need and max(lines.mapped("limit_aggregate")) < need:
            out.append(_("aggregate limit below %s.", format_amount(self.env, need, self.currency_id)))
        if req.additional_insured and not self.additional_insured:
            out.append(_("the company is not named additional insured."))
        if req.waiver and not self.waiver:
            out.append(_("no waiver of subrogation."))
        if req.primary and not self.primary:
            out.append(_("not primary and non-contributory."))
        if req.notice_days and self.notice_days < req.notice_days:
            out.append(
                _(
                    "notice of cancellation too short (days: %(given)s given, %(required)s required).",
                    given=self.notice_days,
                    required=req.notice_days,
                )
            )
        return out

    def _covers(self, req):
        """Lines of this certificate for the requirement, if they meet it."""
        lines = self.line_ids.filtered(lambda ln: ln.coverage_type_id == req.coverage_type_id)
        return lines if lines and not self._line_gaps(req, lines) else False

    @api.model
    def _partner_compliance(self, partner, company, day, certs):
        """[(requirement line, status, certificate)] for one partner, from
        certs: its CHECKED certificates in company, which the caller
        reads (once for many partners when it can). The requirements are
        those of the partner's company, not of one of its contacts."""
        partner = partner.commercial_partner_id
        profile = partner.with_company(company).sudo().bf_insurance_profile_id
        if not profile:
            return []
        lead = company.bf_insurance_certificate_lead_days or 0
        result = []
        for req in profile.line_ids:
            best_status, best_cert = "missing", self.browse()
            for cert in certs:
                lines = cert.line_ids.filtered(
                    lambda ln: ln.coverage_type_id == req.coverage_type_id
                )
                if not lines:
                    continue
                if not (cert.date_start <= day < cert.date_end):
                    status = "expired" if cert.date_end <= day else "missing"
                elif cert._line_gaps(req, lines):
                    status = "short"
                elif (cert.date_end - day).days <= lead:
                    # A certificate that takes over by the expiry settles it.
                    relay = certs.filtered(
                        lambda c, cert=cert: c != cert
                        and c.date_start <= cert.date_end < c.date_end
                        and c._covers(req)
                    )
                    status = "ok" if relay else "expiring"
                else:
                    status = "ok"
                if STATUS_ORDER.index(status) < STATUS_ORDER.index(best_status):
                    best_status, best_cert = status, cert
            result.append((req, best_status, best_cert))
        return result

    # ── Reminders ───────────────────────────────────────────────────────────
    def _close_reminder(self, feedback=None):
        for cert in self:
            acts = cert.reminder_activity_id.exists()
            if not acts:
                continue
            if self.env.user.partner_id.email:
                acts.action_feedback(
                    feedback=feedback or self.env._("No longer needed: the partner is in order.")
                )
            else:
                acts.sudo().unlink()

    @api.model
    def _refresh_reminders(self, partner, company, create=True):
        """One reminder per certificate that is the one a requirement line of
        the partner rests on, while that line is expiring or expired. Any other
        open reminder of the partner is closed."""
        today = fields.Date.context_today(self)
        partner = partner.commercial_partner_id
        certs = self.sudo().search(
            [
                ("commercial_partner_id", "=", partner.id),
                ("company_id", "=", company.id),
                ("state", "=", "checked"),
            ]
        )
        due = self.browse()
        for _req, status, cert in self._partner_compliance(partner, company, today, certs):
            if status in ("expiring", "expired") and cert:
                due |= cert
        certs.filtered(lambda c: c.reminder_activity_id and c not in due)._close_reminder()
        if not create:
            return
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        for cert in due.filtered(lambda c: not c.reminder_activity_id):
            if (today - cert.date_end).days > STALE_DAYS:
                continue
            user = company._bf_insurance_reminder_user(cert.user_id, cert.create_uid)
            if not user:
                continue
            lang = user.lang or self.env.lang
            loc = cert.with_context(lang=lang)
            activity = loc.activity_schedule(
                activity_type_id=todo.id if todo else False,
                date_deadline=max(today, cert.date_end - relativedelta(days=7)),
                summary=loc.env._(
                    "Ask %s for an up-to-date certificate", cert.partner_id.display_name
                ),
                note=loc.env._(
                    "The certificate of %(partner)s expires on %(end)s.",
                    partner=cert.partner_id.display_name,
                    end=format_date(loc.env, cert.date_end, lang_code=lang),
                ),
                user_id=user.id,
            )
            cert.sudo().reminder_activity_id = activity

    @api.model
    def _cron_check_certificates(self):
        Partner = self.env["res.partner"]
        for company in self.env["res.company"].search([]):
            partners = Partner.with_company(company).search(
                [("bf_insurance_profile_id", "!=", False)]
            )
            for partner in partners:
                self._refresh_reminders(partner, company)
        # A partner archived, or whose requirements were removed, needs no
        # reminder anymore.
        orphans = self.search([("reminder_activity_id", "!=", False)]).filtered(
            lambda c: not c.commercial_partner_id.active
            or not c.commercial_partner_id.with_company(c.company_id).bf_insurance_profile_id
        )
        orphans._close_reminder(
            self.env._("No longer needed: the partner is archived or has no requirements anymore.")
        )
        return True


class BfInsuranceCertificateLine(models.Model):
    _name = "bf.insurance.certificate.line"
    _description = "Coverage shown on a certificate"
    _order = "certificate_id, id"

    certificate_id = fields.Many2one(
        "bf.insurance.certificate", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="certificate_id.company_id", store=True)
    currency_id = fields.Many2one(related="certificate_id.currency_id")
    coverage_type_id = fields.Many2one(
        "bf.insurance.coverage.type",
        string="Coverage",
        required=True,
        domain="[('category', '!=', 'attestation')]",
    )
    limit_occurrence = fields.Monetary(string="Limit per occurrence", currency_field="currency_id")
    limit_aggregate = fields.Monetary(string="Aggregate limit", currency_field="currency_id")

    @api.constrains("company_id", "certificate_id")
    def _check_company(self):
        for line in self:
            if line.company_id != line.certificate_id.company_id:
                raise ValidationError(self.env._("This line belongs to the company of its certificate."))

    def _check_parent_editable(self):
        if not self.env.su and self.certificate_id.filtered(lambda c: c.state == "checked"):
            raise self.certificate_id[:1]._frozen_error()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._check_parent_editable()
        return lines

    def write(self, vals):
        self._check_parent_editable()
        if "certificate_id" in vals and not self.env.su:
            raise UserError(self.env._("A coverage line stays on its certificate."))
        return super().write(vals)

    def unlink(self):
        self._check_parent_editable()
        return super().unlink()
