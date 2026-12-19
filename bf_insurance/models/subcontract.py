from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

from .certificate import STATUS

PROTECTED = {"state", "end_activity_id"}
# What can still change on a closed subcontract.
OPEN_ON_CLOSED = {
    "user_id", "description", "message_follower_ids", "activity_ids", "message_main_attachment_id",
}


class BfInsuranceSubcontract(models.Model):
    """A contract given to a subcontractor. In Québec, the principal of a
    contract can be held to pay the CNESST contributions its contractor owes
    for that contract; only the end-of-contract attestation of the CNESST
    releases it. A compliance check made before the contract does not."""

    _name = "bf.insurance.subcontract"
    _description = "Subcontract"
    _inherit = ["mail.thread", "mail.activity.mixin", "bf.insurance.proof.mixin"]
    _order = "date_start desc, id desc"
    _check_company_auto = True
    _proof_fields = ("cnesst_document_ids",)

    name = fields.Char(required=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner", string="Subcontractor", required=True, index=True, tracking=True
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
            ("draft", "Draft"),
            ("ongoing", "Ongoing"),
            ("closed", "Closed"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    date_start = fields.Date(string="Start", tracking=True)
    date_end = fields.Date(string="End of work", tracking=True)
    description = fields.Text()
    cnesst_required = fields.Boolean(
        string="CNESST end-of-contract attestation required",
        compute="_compute_cnesst_required",
        store=True,
        readonly=False,
        tracking=True,
    )
    compliance_check_date = fields.Date(
        string="Compliance check before the contract",
        copy=False,
        help="Date of the CNESST compliance check made before the contract. "
        "Noted for the file: it does not release the company.",
    )
    cnesst_attestation_number = fields.Char(string="Attestation number", tracking=True, copy=False)
    cnesst_attestation_date = fields.Date(string="Attestation issued on", tracking=True, copy=False)
    cnesst_document_ids = fields.Many2many(
        "ir.attachment",
        "bf_insurance_subcontract_attachment_rel",
        "subcontract_id",
        "attachment_id",
        string="Attestation",
        copy=False,
    )
    cnesst_waiver_reason = fields.Char(
        string="Attestation waived because",
        tracking=True,
        copy=False,
        help="Set by an insurance administrator only, when the requirements ask "
        "for the attestation but it cannot be had (a self-employed person "
        "without workers, for instance). The subcontract then closes without it.",
    )
    cnesst_needed = fields.Boolean(
        compute="_compute_cnesst_needed",
        string="Attestation needed to close",
    )
    end_activity_id = fields.Many2one("mail.activity", readonly=True, copy=False, ondelete="set null", index="btree_not_null")
    partner_status = fields.Selection(
        STATUS + [("none", "No requirement")],
        compute="_compute_partner_status",
        string="Insurance status",
    )
    partner_status_text = fields.Text(
        compute="_compute_partner_status", string="Insurance status details"
    )

    _sql_constraints = [
        (
            "dates_ordered",
            "CHECK (date_end IS NULL OR date_start IS NULL OR date_end >= date_start)",
            "The end of work cannot come before the start.",
        ),
    ]

    @api.depends("partner_id", "company_id")
    def _compute_cnesst_required(self):
        for sub in self:
            if sub.state in ("closed", "cancelled"):
                continue
            profile = (
                sub.partner_id.commercial_partner_id.with_company(sub.company_id)
                .sudo()
                .bf_insurance_profile_id
            )
            sub.cnesst_required = bool(profile.cnesst_end_required)

    @api.depends("partner_id", "company_id")
    def _compute_partner_status(self):
        """The partner's status in the company of the subcontract, whatever
        company the user is working in."""
        for sub in self:
            partner = sub.partner_id.commercial_partner_id.with_company(sub.company_id).sudo()
            sub.partner_status = partner.bf_insurance_status if partner else False
            sub.partner_status_text = partner.bf_insurance_status_text if partner else False

    @api.depends("cnesst_required", "cnesst_waiver_reason", "partner_id", "company_id")
    def _compute_cnesst_needed(self):
        for sub in self:
            sub.cnesst_needed = sub._cnesst_needed()

    def _cnesst_needed(self):
        """The attestation is needed when the subcontract or the partner's
        requirements, read now, ask for it, unless an administrator waived it."""
        self.ensure_one()
        if self.cnesst_waiver_reason:
            return False
        partner = self.partner_id.commercial_partner_id
        profile = partner.with_company(self.company_id).sudo().bf_insurance_profile_id
        return bool(self.cnesst_required or profile.cnesst_end_required)

    @api.constrains("cnesst_attestation_date", "date_start")
    def _check_attestation_date(self):
        for sub in self:
            if sub.cnesst_attestation_date and sub.date_start and sub.cnesst_attestation_date < sub.date_start:
                raise ValidationError(
                    self.env._("The end-of-contract attestation cannot predate the contract.")
                )

    def _check_protected(self, vals):
        if self.env.su:
            return
        if PROTECTED.intersection(k for k, v in vals.items() if k != "state" or v != "draft"):
            raise UserError(self.env._("The status of a subcontract changes through its buttons only."))

    def _check_waiver(self, vals):
        if (
            "cnesst_waiver_reason" in vals
            and not self.env.su
            and not self.env.user.has_group("bf_insurance.group_bf_insurance_manager")
        ):
            raise UserError(
                self.env._("Only an insurance administrator can waive the end-of-contract attestation.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_protected(vals)
            self._check_waiver(vals)
        subs = super().create(vals_list)
        subs._adopt_proofs()
        subs._check_proof_links()
        return subs

    def write(self, vals):
        self._check_protected(vals)
        self._check_waiver(vals)
        if (
            not self.env.su
            and self.filtered(lambda s: s.state == "closed")
            and set(vals) - OPEN_ON_CLOSED
        ):
            raise UserError(
                self.env._(
                    "A closed subcontract is the record of how it was closed: it cannot be changed."
                )
            )
        if (
            "partner_id" in vals
            and not self.env.su
            and self.filtered(lambda s: s.state != "draft")
        ):
            raise UserError(
                self.env._("The subcontractor is set while the subcontract is a draft.")
            )
        if {"date_end", "cnesst_required", "cnesst_waiver_reason"}.intersection(vals):
            self.end_activity_id.exists().sudo().unlink()
        res = super().write(vals)
        if "cnesst_document_ids" in vals:
            self._adopt_proofs()
            self._check_proof_links()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_never_closed(self):
        if self.filtered(lambda s: s.state == "closed"):
            raise UserError(
                self.env._("A closed subcontract is kept: its attestation is the proof.")
            )

    def action_start(self):
        for sub in self:
            if sub.state != "draft":
                raise UserError(self.env._("Only a draft subcontract can start."))
            if not sub.date_start:
                raise UserError(self.env._("Set the start of the work."))
            sub.sudo().state = "ongoing"
        return True

    def action_close(self):
        for sub in self:
            if sub.state != "ongoing":
                raise UserError(self.env._("Only an ongoing subcontract can be closed."))
            if sub._cnesst_needed() and not (
                sub.cnesst_attestation_number and sub.cnesst_attestation_date and sub.cnesst_document_ids
            ):
                raise UserError(
                    self.env._(
                        "Closing %s needs the CNESST end-of-contract attestation: its "
                        "number, its date and the document. Without it, the company "
                        "can be held to pay the contributions the subcontractor owes "
                        "for this contract.",
                        sub.name,
                    )
                )
            sub.sudo().state = "closed"
            acts = sub.end_activity_id.exists()
            if acts:
                if self.env.user.partner_id.email:
                    acts.action_feedback(feedback=self.env._("Subcontract closed."))
                else:
                    acts.sudo().unlink()
        return True

    def action_cancel(self):
        for sub in self:
            if sub.state == "closed":
                raise UserError(self.env._("A closed subcontract stays closed."))
            sub.sudo().state = "cancelled"
            sub.end_activity_id.exists().sudo().unlink()
        return True

    def action_draft(self):
        for sub in self:
            if sub.state != "cancelled":
                raise UserError(self.env._("Only a cancelled subcontract goes back to draft."))
            sub.sudo().state = "draft"
        return True

    @api.model
    def _cron_end_of_contract(self):
        """Once the work is over, ask for the end-of-contract attestation."""
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        today = fields.Date.context_today(self)
        subs = self.search(
            [
                ("state", "=", "ongoing"),
                ("date_end", "!=", False),
                ("date_end", "<=", today),
                ("end_activity_id", "=", False),
            ]
        )
        for sub in subs.filtered(lambda s: s._cnesst_needed()):
            user = sub.company_id._bf_insurance_reminder_user(sub.user_id, sub.create_uid)
            if not user:
                continue
            lang = user.lang or self.env.lang
            loc = sub.with_context(lang=lang)
            activity = loc.activity_schedule(
                activity_type_id=todo.id if todo else False,
                date_deadline=today + relativedelta(days=14),
                summary=loc.env._("CNESST end-of-contract attestation: %s", sub.partner_id.display_name),
                note=loc.env._(
                    "The work of %(name)s ended on %(end)s. Ask the CNESST for the "
                    "end-of-contract attestation of %(partner)s and record it before "
                    "closing the subcontract.",
                    name=sub.name,
                    end=format_date(loc.env, sub.date_end, lang_code=lang),
                    partner=sub.partner_id.display_name,
                ),
                user_id=user.id,
            )
            sub.sudo().end_activity_id = activity
        return True
