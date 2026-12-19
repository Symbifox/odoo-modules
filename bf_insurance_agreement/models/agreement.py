from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfAgreement(models.Model):
    _inherit = "bf.agreement"

    bf_insurance_profile_id = fields.Many2one(
        "bf.insurance.requirement.profile",
        string="Insurance requirements",
        tracking=True,
        check_company=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="The insurance this agreement requires of the firm, coverage by "
        "coverage. Frozen with the other terms once the agreement is sent.",
    )
    bf_insurance_gap_text = fields.Text(
        compute="_compute_bf_insurance_gap_text",
        string="Insurance gaps",
        help="What the firm's policies in force miss against the requirements, "
        "on the effective date (or today, once it has passed).",
    )
    bf_insurance_certificate_ids = fields.One2many(
        "bf.insurance.certificate.issued",
        "agreement_id",
        string="Certificates given",
        groups="bf_insurance.group_bf_insurance_user",
    )
    bf_insurance_certificate_count = fields.Integer(
        compute="_compute_bf_insurance_certificate_count",
        string="Certificates given (count)",
        groups="bf_insurance.group_bf_insurance_user",
    )

    @api.depends(
        "bf_insurance_profile_id", "insurance_required", "date_effective", "partner_id",
        "company_id", "state",
    )
    def _compute_bf_insurance_gap_text(self):
        today = fields.Date.context_today(self)
        for agreement in self:
            profile = agreement.bf_insurance_profile_id.sudo()
            if not profile or agreement.state in ("closed", "cancelled"):
                agreement.bf_insurance_gap_text = False
                continue
            day = max(today, agreement.date_effective or today)
            gaps = profile._gaps_against_policies(
                agreement.company_id, day, agreement.partner_id
            )
            agreement.bf_insurance_gap_text = "\n".join(gaps) or False

    def _compute_bf_insurance_certificate_count(self):
        for agreement in self:
            agreement.bf_insurance_certificate_count = len(agreement.bf_insurance_certificate_ids)

    @api.constrains("bf_insurance_profile_id", "company_id")
    def _check_bf_insurance_profile_company(self):
        for agreement in self:
            profile_company = agreement.bf_insurance_profile_id.sudo().company_id
            if profile_company and profile_company != agreement.company_id:
                raise ValidationError(
                    self.env._("The insurance requirements belong to another company.")
                )

    @api.onchange("bf_insurance_profile_id")
    def _onchange_bf_insurance_profile(self):
        if self.bf_insurance_profile_id:
            self.insurance_required = True

    @api.onchange("insurance_required")
    def _onchange_bf_insurance_required(self):
        if not self.insurance_required:
            self.bf_insurance_profile_id = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("bf_insurance_profile_id"):
                vals.setdefault("insurance_required", True)
            if "insurance_required" in vals and not vals["insurance_required"]:
                vals["bf_insurance_profile_id"] = False
        return super().create(vals_list)

    def write(self, vals):
        if "bf_insurance_profile_id" in vals:
            self._check_editable(self.env._("terms"))
        if "insurance_required" in vals and not vals["insurance_required"]:
            # No insurance required: no requirement left behind, hidden.
            vals = dict(vals, bf_insurance_profile_id=False)
        elif vals.get("bf_insurance_profile_id"):
            # Requirements mean insurance is required.
            vals = dict(vals, insurance_required=True)
        return super().write(vals)

    def action_activate(self):
        res = super().action_activate()
        self._bf_insurance_prepare_certificate()
        return res

    def action_close(self):
        res = super().action_close()
        self._bf_insurance_release_certificates()
        return res

    def action_cancel(self):
        res = super().action_cancel()
        self._bf_insurance_release_certificates()
        return res

    def _bf_insurance_release_certificates(self):
        """The agreement no longer binds: its certificates need no renewal,
        unless another agreement in force with the same client still requires
        insurance: they pass to it."""
        certs = self.env["bf.insurance.certificate.issued"].sudo().search(
            [("agreement_id", "in", self.ids), ("state", "in", ("draft", "given"))]
        )
        for cert in certs:
            heir = self.sudo().search(
                [
                    ("id", "not in", self.ids),
                    ("state", "=", "active"),
                    ("company_id", "=", cert.company_id.id),
                    ("partner_id", "=", cert.holder_id.id),
                    ("bf_insurance_profile_id", "!=", False),
                ],
                limit=1,
            )
            if heir:
                cert.agreement_id = heir
                cert._message_log(
                    body=self.env._("Kept for agreement %s, still in force.", heir.name)
                )
            else:
                cert.action_withdraw()

    def _bf_insurance_prepare_certificate(self):
        """A certificate to obtain from the broker for the client, once."""
        Issued = self.env["bf.insurance.certificate.issued"].sudo()
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        for agreement in self.filtered("bf_insurance_profile_id"):
            if Issued.search_count(
                [("agreement_id", "=", agreement.id), ("state", "in", ("draft", "given"))]
            ):
                continue
            # A certificate for this client is already to obtain: no second one.
            pending = Issued.search(
                [
                    ("holder_id", "=", agreement.partner_id.id),
                    ("company_id", "=", agreement.company_id.id),
                    ("state", "=", "draft"),
                ],
                limit=1,
            )
            if pending:
                agreement.sudo()._message_log(
                    body=self.env._(
                        "A certificate for this client is already to obtain: %s.",
                        pending.display_name,
                    )
                )
                continue
            company = agreement.company_id
            me = self.env.user
            user = company._bf_insurance_reminder_user(
                me if me.has_group("bf_insurance.group_bf_insurance_user") else False
            )
            if not user:
                agreement.sudo()._message_log(
                    body=self.env._(
                        "No insurance user can receive the certificate to obtain: "
                        "give someone the Insurance rights, then prepare it from "
                        "the Certificates button."
                    )
                )
                continue
            cert = Issued.with_company(company).create(
                {
                    "holder_id": agreement.partner_id.id,
                    "company_id": company.id,
                    "user_id": user.id,
                    "profile_id": agreement.bf_insurance_profile_id.id,
                    "agreement_id": agreement.id,
                }
            )
            lang = user.lang or self.env.lang
            loc = cert.with_context(lang=lang)
            cert.obtain_activity_id = loc.activity_schedule(
                activity_type_id=todo.id if todo else False,
                date_deadline=fields.Date.context_today(loc) + relativedelta(days=7),
                summary=loc.env._(
                    "Ask the broker for a certificate for %s", agreement.partner_id.display_name
                ),
                note=loc.env._(
                    "Agreement %(name)s is in force and requires insurance. Ask the broker "
                    "for a certificate naming the client, attach it here and give it.",
                    name=agreement.name,
                ),
                user_id=user.id,
            )

    def action_bf_insurance_certificates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Certificates given"),
            "res_model": "bf.insurance.certificate.issued",
            "view_mode": "list,form",
            "domain": [("agreement_id", "=", self.id)],
            "context": {
                "default_agreement_id": self.id,
                "default_holder_id": self.partner_id.id,
                "default_profile_id": self.bf_insurance_profile_id.id,
            },
        }


class BfInsuranceCertificateIssued(models.Model):
    _inherit = "bf.insurance.certificate.issued"

    agreement_id = fields.Many2one(
        "bf.agreement",
        string="Agreement",
        index=True,
        check_company=True,
        domain="[('company_id', '=', company_id)]",
    )
