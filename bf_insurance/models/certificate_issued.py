from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

from .certificate import STALE_DAYS
from .policy import HELD_STATES

PROTECTED = {"state", "reminder_activity_id", "obtain_activity_id", "date_given", "given_by_id"}
# What can still change on a certificate given.
OPEN_ON_GIVEN = {
    "note", "user_id", "keep_current", "message_follower_ids", "activity_ids",
    "message_main_attachment_id",
}


class BfInsuranceCertificateIssued(models.Model):
    """A certificate of insurance given to a client. The insurer or the broker
    produces it; the company gives it, and must give an up-to-date one when its
    policies renew while the client still expects it."""

    _name = "bf.insurance.certificate.issued"
    _description = "Certificate of insurance given"
    _inherit = ["mail.thread", "mail.activity.mixin", "bf.insurance.proof.mixin"]
    _order = "date_end desc, id desc"
    _check_company_auto = True
    _proof_fields = ("document_ids",)

    holder_id = fields.Many2one(
        "res.partner", string="Holder", required=True, index=True, tracking=True,
        help="The client, landlord or principal the certificate is given to.",
    )
    commercial_holder_id = fields.Many2one(
        related="holder_id.commercial_partner_id", store=True, index=True, string="Holder company"
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    user_id = fields.Many2one(
        "res.users",
        string="Responsible",
        required=True,
        default=lambda self: self.env.user,
        domain="[('share', '=', False)]",
        tracking=True,
    )
    state = fields.Selection(
        [
            ("draft", "To obtain"),
            ("given", "Given"),
            ("replaced", "Replaced"),
            ("withdrawn", "No longer needed"),
        ],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    policy_ids = fields.Many2many(
        "bf.insurance.policy",
        "bf_insurance_certificate_issued_policy_rel",
        "certificate_id",
        "policy_id",
        string="Policies",
        check_company=True,
        domain="[('company_id', '=', company_id), ('state', 'in', ('active', 'renewing', 'renewed'))]",
        help="The company's policies the certificate attests.",
    )
    profile_id = fields.Many2one(
        "bf.insurance.requirement.profile",
        string="Client requirements",
        check_company=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="What the client requires: compared with the policies in force "
        "before the certificate is given.",
    )
    date_end = fields.Date(
        string="Expiry",
        compute="_compute_date_end",
        store=True,
        readonly=False,
        tracking=True,
        help="The expiry the certificate states: by default the nearest expiry "
        "of its policies.",
    )
    date_given = fields.Date(string="Given on", readonly=True, copy=False)
    given_by_id = fields.Many2one("res.users", string="Given by", readonly=True, copy=False)
    keep_current = fields.Boolean(
        string="Keep up to date",
        default=True,
        tracking=True,
        help="The client expects an up-to-date certificate at each renewal: a "
        "reminder comes before this one expires.",
    )
    document_ids = fields.Many2many(
        "ir.attachment",
        "bf_insurance_certificate_issued_attachment_rel",
        "certificate_id",
        "attachment_id",
        string="Documents",
        copy=False,
        help="The certificate as the broker produced it.",
    )
    reminder_activity_id = fields.Many2one(
        "mail.activity", readonly=True, copy=False, ondelete="set null", index="btree_not_null"
    )
    obtain_activity_id = fields.Many2one(
        "mail.activity", readonly=True, copy=False, ondelete="set null", index="btree_not_null",
        help="The activity asking to obtain this certificate from the broker.",
    )
    note = fields.Text()
    gap_text = fields.Text(compute="_compute_gap_text", string="Gaps")

    @api.depends("holder_id", "date_end")
    def _compute_display_name(self):
        for cert in self:
            cert.display_name = self.env._(
                "%(partner)s, until %(end)s",
                partner=cert.holder_id.display_name or "",
                end=format_date(self.env, cert.date_end) if cert.date_end else "",
            )

    @api.depends("policy_ids.date_end")
    def _compute_date_end(self):
        for cert in self:
            if cert.state != "draft":
                continue
            ends = cert.policy_ids.mapped("date_end")
            cert.date_end = min(ends) if ends else False

    def _outlasts_policies(self):
        self.ensure_one()
        ends = self.policy_ids.mapped("date_end")
        return bool(self.date_end and ends and self.date_end > min(ends))

    @api.constrains("date_end", "policy_ids")
    def _check_date_end(self):
        # A draft only: a certificate given is a record, and a policy it
        # attests must stay correctable (a typo in its expiry).
        for cert in self.filtered(lambda c: c.state == "draft"):
            if cert._outlasts_policies():
                raise ValidationError(
                    self.env._("A certificate cannot outlast the policies it attests.")
                )

    @api.depends("profile_id", "holder_id", "company_id", "state", "policy_ids", "date_given")
    @api.depends_context("company")
    def _compute_gap_text(self):
        today = fields.Date.context_today(self)
        for cert in self:
            if not cert.profile_id:
                cert.gap_text = False
                continue
            if not cert.policy_ids:
                cert.gap_text = False
                continue
            # A renewal given before it starts is measured on its first day.
            day = max(cert.date_given or today, min(cert.policy_ids.mapped("date_start")))
            gaps = cert.profile_id.sudo()._gaps_against_policies(
                cert.company_id, day, cert.holder_id, policies=cert.policy_ids
            )
            cert.gap_text = "\n".join(gaps) or False

    # ── Writes ──────────────────────────────────────────────────────────────
    def _check_protected(self, vals):
        if self.env.su:
            return
        if PROTECTED.intersection(k for k, v in vals.items() if k != "state" or v != "draft"):
            raise UserError(
                self.env._("The status of a certificate changes through its buttons only.")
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
            and self.filtered(lambda c: c.state != "draft")
            and set(vals) - OPEN_ON_GIVEN
        ):
            raise UserError(
                self.env._(
                    "A certificate given is a record of what the client received: "
                    "record a new one instead of changing it."
                )
            )
        if {"date_end", "keep_current"}.intersection(vals):
            self.reminder_activity_id.exists().sudo().unlink()
        res = super().write(vals)
        if "document_ids" in vals:
            self._adopt_proofs()
            self._check_proof_links()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        if self.filtered(lambda c: c.state != "draft"):
            raise UserError(self.env._("A certificate given is kept as proof."))

    # ── Actions ─────────────────────────────────────────────────────────────
    def action_give(self):
        for cert in self:
            if cert.state != "draft":
                raise UserError(self.env._("Only a certificate to obtain can be given."))
            if not cert.policy_ids or not cert.date_end:
                raise UserError(self.env._("Set the policies the certificate attests and its expiry."))
            if not cert.document_ids:
                raise UserError(
                    self.env._("Attach the certificate the broker produced: it is the proof.")
                )
            today = fields.Date.context_today(self)
            if cert.date_end <= today:
                raise UserError(self.env._("This certificate has already expired."))
            # A renewal is often certified before it starts: held and not
            # expired is enough.
            if cert.policy_ids.filtered(
                lambda p: p.state not in HELD_STATES or p.date_end <= today
            ):
                raise UserError(
                    self.env._("Every policy the certificate attests must be held and not expired.")
                )
            cert.sudo().write({"state": "given", "date_given": today, "given_by_id": self.env.user.id})
            if cert.gap_text:
                lines = [self.env._("Given despite these gaps:")] + cert.gap_text.split("\n")
                cert.sudo()._message_log(body=Markup("<br/>").join(lines))
            cert._close_obtain_activity()
            # The certificates this one replaces for the same client: those
            # whose every coverage it carries too, until later.
            covered = cert.policy_ids.coverage_ids.coverage_type_id
            older = self.sudo().search(
                [
                    ("holder_id", "=", cert.holder_id.id),
                    ("company_id", "=", cert.company_id.id),
                    ("state", "=", "given"),
                    ("date_end", "<=", cert.date_end),
                    ("id", "!=", cert.id),
                ]
            ).filtered(lambda o: o.policy_ids.coverage_ids.coverage_type_id <= covered)
            older._close_reminder(self.env._("An up-to-date certificate was given."))
            older.write({"state": "replaced"})
        return True

    def action_withdraw(self):
        for cert in self:
            if cert.state not in ("draft", "given"):
                raise UserError(
                    self.env._("Only a certificate to obtain or given can be marked no longer needed.")
                )
            cert._close_reminder(self.env._("The client no longer needs it."))
            cert._close_obtain_activity(self.env._("The client no longer needs it."))
            cert.sudo().write({"state": "withdrawn", "keep_current": False})
        return True

    def _close_obtain_activity(self, feedback=None):
        for cert in self:
            act = cert.obtain_activity_id.exists()
            if not act:
                continue
            if self.env.user.partner_id.email:
                act.sudo().action_feedback(feedback=feedback or self.env._("Certificate given."))
            else:
                act.sudo().unlink()

    # ── Reminders ───────────────────────────────────────────────────────────
    def _close_reminder(self, feedback):
        for cert in self:
            acts = cert.reminder_activity_id.exists()
            if not acts:
                continue
            if self.env.user.partner_id.email:
                acts.sudo().action_feedback(feedback=feedback)
            else:
                acts.sudo().unlink()

    @api.model
    def _cron_check_given(self):
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        today = fields.Date.context_today(self)
        # A client archived since needs no certificate anymore.
        gone = self.search(
            ["|", ("reminder_activity_id", "!=", False), ("obtain_activity_id", "!=", False)]
        ).filtered(lambda c: not c.commercial_holder_id.active)
        gone._close_reminder(self.env._("No longer needed: the client is archived."))
        gone._close_obtain_activity(self.env._("No longer needed: the client is archived."))
        certs = self.search(
            [
                ("state", "=", "given"),
                ("keep_current", "=", True),
                ("reminder_activity_id", "=", False),
            ]
        )
        for cert in certs:
            company = cert.company_id
            lead = company.bf_insurance_certificate_lead_days or 0
            if cert.date_end - relativedelta(days=lead) > today:
                continue
            if (today - cert.date_end).days > STALE_DAYS or not cert.commercial_holder_id.active:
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
                    "Give %s an up-to-date certificate", cert.holder_id.display_name
                ),
                note=loc.env._(
                    "The certificate given to %(partner)s expires on %(end)s. Ask the "
                    "broker for an up-to-date one, record it here and give it.",
                    partner=cert.holder_id.display_name,
                    end=format_date(loc.env, cert.date_end, lang_code=lang),
                ),
                user_id=user.id,
            )
            cert.sudo().reminder_activity_id = activity
        return True
