import re
from datetime import timedelta

from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import html_sanitize
from odoo.tools.misc import format_date, formatLang

from .internal import internal, is_internal

try:
    from num2words import num2words
except ImportError:  # pragma: no cover - present in the Odoo image
    num2words = None

MERGE_RE = re.compile(r"\{\{\s*([a-z0-9_]+)\s*\}\}")

STATES = [
    ("draft", "Draft"),
    ("sent", "Sent for signature"),
    ("signed", "Signed"),
    ("active", "In force"),
    ("closed", "Ended"),
    ("cancelled", "Cancelled"),
]

# Once an agreement leaves the draft state, what was offered to the client is
# frozen: the text, the scope lines and every term below. What lives on during
# the mandate stays writable: dates of the lifecycle, the risk register, notes.
LOCKED_FIELDS = {
    "partner_id",
    "partner_signatory_id",
    "partner_legal_name",
    "partner_trade_name",
    "firm_signatory_id",
    "firm_legal_name",
    "firm_short_name",
    "firm_signatory_title",
    "type_id",
    "lang",
    "title",
    "clause_line_ids",
    "volet_ids",
    "installment_ids",
    "schedule_ids",
    "date_effective",
    "term_months",
    "auto_renew",
    "renewal_notice_days",
    "notice_days",
    "notice_business_days",
    "hourly_rate",
    "payment_terms_days",
    "liability_cap_months",
    "liability_cap_amount",
    "acceptance_days",
    "nonsolicit_months",
    "jurisdiction",
    "insurance_required",
    "insurance_note",
    "invoice_on_service_start",
    "timesheet_transmission",
    "company_id",
}


class BfAgreement(models.Model):
    _name = "bf.agreement"
    _description = "Service agreement"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_effective desc, id desc"

    name = fields.Char(
        string="Reference",
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _("New"),
    )
    title = fields.Char(
        required=True,
        tracking=True,
        help="Printed on the cover, e.g. « Professional services agreement: "
        "password vault ».",
    )
    state = fields.Selection(
        STATES, default="draft", required=True, tracking=True, copy=False
    )
    partner_id = fields.Many2one(
        "res.partner", string="Client", required=True, tracking=True, index=True
    )
    partner_signatory_id = fields.Many2one(
        "res.partner",
        string="Client signatory",
        help="Person who signs for the client; printed with their job title.",
    )
    partner_legal_name = fields.Char(
        string="Client legal name",
        copy=False,
        help="Name the client signs under, when it differs from the contact's "
        "name (a numbered company doing business under a trade name). Empty: "
        "the contact's legal name, or its name. Frozen when the agreement is "
        "sent.",
    )
    partner_trade_name = fields.Char(
        string="Client trade name",
        copy=False,
        readonly=True,
        help="The contact's name when the agreement was sent: what the "
        "agreement calls the client from then on, whatever the contact "
        "becomes.",
    )
    partner_names_frozen = fields.Boolean(
        copy=False,
        readonly=True,
        help="The client legal name was filled by the sending, not typed: "
        "back to draft, it follows the contact again.",
    )
    firm_signatory_id = fields.Many2one(
        "res.partner",
        string="Firm signatory",
        copy=False,
        help="Person who signs for the firm; printed with their title. A new "
        "agreement starts with the signatory set on its company.",
    )
    # What the agreement prints for the firm, taken from the company when the
    # agreement is created and frozen with the other terms once it is sent: a
    # later change of the company's settings never rewrites what was offered.
    firm_legal_name = fields.Char(
        string="Firm legal name",
        copy=False,
        help="Name the firm signs under. Empty: the company's setting.",
    )
    firm_short_name = fields.Char(
        string="Firm short name",
        copy=False,
        help="How the clauses name the firm (hereinafter « … »). Empty: the "
        "company's setting.",
    )
    firm_signatory_title = fields.Char(
        string="Firm signatory title",
        copy=False,
        help="Empty: the company's setting, or the signatory's job position.",
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one(
        "res.users",
        string="Responsible",
        default=lambda self: self.env.user,
        tracking=True,
        help="Receives the activities the agreement arms.",
    )
    project_id = fields.Many2one(
        "project.project",
        string="Project",
        tracking=True,
        index=True,
        help="The mandate's project. On activation, its allocated hours are "
        "filled from the scope lines when they are still empty.",
    )
    type_id = fields.Many2one("bf.agreement.type", string="Type", tracking=True)
    lang = fields.Selection(
        selection="_lang_selection",
        string="Language",
        required=True,
        default=lambda self: self.env.lang or "en_US",
    )

    # ── Lifecycle dates ─────────────────────────────────────────────────────
    date_effective = fields.Date(
        string="Effective date",
        tracking=True,
        help="Date the agreement takes effect. Empty means on signature.",
    )
    date_signed = fields.Date(string="Signed on", tracking=True, copy=False)
    date_service_start = fields.Date(
        string="Go-live date",
        tracking=True,
        copy=False,
        help="Date the service is made available to the client. The term and "
        "the invoice of a recurring service run from it.",
    )
    term_months = fields.Integer(
        string="Term (months)",
        default=12,
        help="0 for an agreement without a fixed term (until the work ends).",
    )
    auto_renew = fields.Boolean(string="Renews automatically", default=True)
    renewal_notice_days = fields.Integer(
        string="Non-renewal notice (days)",
        default=30,
        help="Written notice a party must give before the end of the term to "
        "stop the automatic renewal.",
    )
    date_end = fields.Date(
        string="End of term", compute="_compute_date_end", store=True
    )

    # ── Terms (merge fields of the clauses) ─────────────────────────────────
    notice_days = fields.Integer(string="Termination notice (days)", default=10)
    notice_business_days = fields.Boolean(string="Business days", default=True)
    hourly_rate = fields.Monetary(string="Hourly rate")
    payment_terms_days = fields.Integer(string="Payment terms (days)", default=30)
    acceptance_days = fields.Integer(
        string="Acceptance period (days)",
        default=5,
        help="Days the client has to accept or reject a deliverable.",
    )
    nonsolicit_months = fields.Integer(string="Non-solicitation (months)", default=12)
    jurisdiction = fields.Char(
        string="Judicial district",
        default=lambda self: self.env.company.agreement_jurisdiction,
        help="Defaults to the district set on the company (Settings, Companies, "
        "tab Agreements).",
    )
    liability_cap_months = fields.Integer(
        string="Liability cap (months of fees)", default=6
    )
    liability_cap_amount = fields.Monetary(
        string="Liability cap (amount)", help="Optional absolute cap, printed when set."
    )
    insurance_required = fields.Boolean(string="Insurance required")
    insurance_note = fields.Text(string="Insurance")

    # ── Obligations the agreement arms ──────────────────────────────────────
    invoice_on_service_start = fields.Boolean(
        string="Invoice at go-live",
        help="A recurring service billed in advance at go-live: an activity is "
        "armed on the go-live date.",
    )
    timesheet_transmission = fields.Selection(
        [("none", "Not promised"), ("monthly", "Monthly")],
        string="Timesheets sent to the client",
        default="none",
        required=True,
    )
    obligations_armed = fields.Boolean(copy=False, readonly=True)

    # ── Content ─────────────────────────────────────────────────────────────
    clause_line_ids = fields.One2many(
        "bf.agreement.clause.line", "agreement_id", string="Clauses", copy=True
    )
    volet_ids = fields.One2many(
        "bf.agreement.volet", "agreement_id", string="Scope lines", copy=True
    )
    installment_ids = fields.One2many(
        "bf.agreement.installment",
        "agreement_id",
        string="Payment schedule",
        copy=True,
        help="Dated payments of the agreement. Each one arms an invoicing "
        "activity when the agreement is put in force.",
    )
    schedule_ids = fields.One2many(
        "bf.agreement.schedule",
        "agreement_id",
        string="Schedules",
        copy=True,
        help="Schedules printed after the signatures, in this order. Empty: a "
        "single schedule A with the scope lines.",
    )
    risk_ids = fields.One2many(
        "bf.agreement.risk", "agreement_id", string="Risks", copy=True
    )
    print_risk_register = fields.Boolean(
        string="Print the risk register",
        help="Adds the risk register as a schedule of the printed agreement.",
    )
    document_file = fields.Binary(
        string="Prepared PDF",
        attachment=True,
        copy=False,
        help="A PDF prepared outside the clause catalogue. When set, it is the "
        "document sent for signature instead of the printed agreement.",
    )
    document_filename = fields.Char(copy=False)
    note = fields.Html(string="Notes")

    # ── Computed figures ────────────────────────────────────────────────────
    overridden_count = fields.Integer(
        string="Deviations", compute="_compute_overridden_count", store=True
    )
    total_hours_firm = fields.Float(
        string="Fixed-fee hours", compute="_compute_totals", store=True
    )
    total_hours_cap = fields.Float(
        string="Hours, caps included",
        compute="_compute_totals",
        store=True,
        help="Fixed-fee hours plus the caps of the capped lines: the most the "
        "agreement allows without an amendment.",
    )
    amount_min = fields.Monetary(compute="_compute_totals", store=True)
    amount_max = fields.Monetary(compute="_compute_totals", store=True)
    risk_count = fields.Integer(compute="_compute_risk_counts")
    risk_open_high_count = fields.Integer(compute="_compute_risk_counts")

    @api.model
    def _lang_selection(self):
        return self.env["res.lang"].get_installed()

    # ── Computes ────────────────────────────────────────────────────────────
    @api.depends("date_service_start", "date_effective", "date_signed", "term_months")
    def _compute_date_end(self):
        for agreement in self:
            start = (
                agreement.date_service_start
                or agreement.date_effective
                or agreement.date_signed
            )
            agreement.date_end = (
                start + relativedelta(months=agreement.term_months)
                if start and agreement.term_months
                else False
            )

    @api.depends("clause_line_ids.is_overridden")
    def _compute_overridden_count(self):
        for agreement in self:
            agreement.overridden_count = len(
                agreement.clause_line_ids.filtered("is_overridden")
            )

    @api.depends(
        "volet_ids.kind",
        "volet_ids.hours",
        "volet_ids.hours_cap",
        "volet_ids.amount_min",
        "volet_ids.amount_max",
    )
    def _compute_totals(self):
        for agreement in self:
            volets = agreement.volet_ids
            fixed = volets.filtered(lambda v: v.kind == "fixed")
            capped = volets.filtered(lambda v: v.kind == "capped")
            agreement.total_hours_firm = sum(fixed.mapped("hours"))
            agreement.total_hours_cap = agreement.total_hours_firm + sum(
                capped.mapped("hours_cap")
            )
            agreement.amount_min = sum(volets.mapped("amount_min"))
            agreement.amount_max = sum(volets.mapped("amount_max"))

    def _compute_risk_counts(self):
        for agreement in self:
            agreement.risk_count = len(agreement.risk_ids)
            agreement.risk_open_high_count = len(
                agreement.risk_ids.filtered(
                    lambda r: r.state == "open" and r.level == "high"
                )
            )

    # ── ORM ─────────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = (
                self.env["res.company"].browse(vals["company_id"])
                if vals.get("company_id")
                else self.env.company
            )
            for field, value in self._firm_defaults(company).items():
                vals.setdefault(field, value)
            if vals.get("state", "draft") != "draft" and not (
                self.env.su or is_internal(self)
            ):
                raise UserError(
                    _("An agreement starts as a draft: send it, then mark it signed.")
                )
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "bf.agreement"
                ) or _("New")
        return super().create(vals_list)

    def write(self, vals):
        if "state" in vals and not (self.env.su or is_internal(self)):
            raise UserError(
                _(
                    "The status of an agreement changes through its buttons: send, "
                    "signed, put in force, end, cancel, back to draft."
                )
            )
        if LOCKED_FIELDS.intersection(vals):
            self._check_editable(_("terms"))
        return super().write(vals)

    def copy(self, default=None):
        # The copied clauses keep their catalogue provenance.
        new = super(BfAgreement, internal(self)).copy(default).with_env(self.env)
        # Scope lines follow their schedule into the copy (same letter).
        old_lines = self.volet_ids.sorted(lambda v: (v.sequence, v.id))
        new_lines = new.volet_ids.sorted(lambda v: (v.sequence, v.id))
        by_letter = {s.letter: s for s in new.schedule_ids}
        for old, line in zip(old_lines, new_lines, strict=True):
            if old.schedule_id and old.schedule_id.letter in by_letter:
                line.schedule_id = by_letter[old.schedule_id.letter]
        return new

    def unlink(self):
        if self.filtered(lambda a: a.state not in ("draft", "cancelled")):
            raise UserError(
                _(
                    "Only a draft or cancelled agreement can be deleted. A sent or "
                    "signed agreement is part of the client's record."
                )
            )
        return super().unlink()

    def _check_editable(self, what):
        frozen = self.filtered(lambda a: a.state != "draft")
        if frozen:
            raise UserError(
                _(
                    "%(ref)s is no longer a draft (%(state)s): its %(what)s are frozen "
                    "as sent to the client. Reset it to draft, or record the change "
                    "in an amendment.",
                    ref=frozen[0].name,
                    state=dict(self._fields["state"]._description_selection(self.env))[
                        frozen[0].state
                    ],
                    what=what,
                )
            )

    @api.model
    def _firm_defaults(self, company):
        """What a new agreement of this company prints for the firm."""
        return {
            "firm_signatory_id": company.agreement_signatory_id.id,
            "firm_legal_name": company.agreement_legal_name or False,
            "firm_short_name": company.agreement_short_name or False,
            "firm_signatory_title": company.agreement_signatory_function or False,
        }

    @api.onchange("company_id")
    def _onchange_company_firm(self):
        if self.state == "draft":
            self.update(self._firm_defaults(self.company_id))

    # ── Merge fields ────────────────────────────────────────────────────────
    def _words(self, number):
        """« ten (10) », in the agreement's language, the way contracts write it."""
        self.ensure_one()
        if num2words is None:
            return str(number)
        lang = (self.lang or "en_US").split("_")[0]
        try:
            words = num2words(number, lang=lang)
        except NotImplementedError:
            words = num2words(number, lang="en")
        return f"{words} ({number})"

    def _merge_values(self):
        """Every merge field a clause may use. Keys are stable: renaming one
        breaks the clauses that use it."""
        self.ensure_one()
        env = self.with_context(lang=self.lang).env
        partner = self.partner_id
        signatory = self.partner_signatory_id
        address = ", ".join(
            filter(
                None,
                [
                    partner.street,
                    partner.street2,
                    partner.city,
                    partner.state_id.code,
                    partner.zip,
                ],
            )
        )

        def date(value):
            return (
                format_date(env, value, lang_code=self.lang, date_format="long")
                if value
                else ""
            )

        def money(value):
            return (
                formatLang(env, value, currency_obj=self.currency_id) if value else ""
            )

        values = {
            "client": self._client_trade_name(),
            "client_address": address,
            "client_signatory": signatory.name or "",
            "client_signatory_title": signatory.function or "",
            "client_legal_name": self._client_legal_name(),
            "client_registry": partner.company_registry or "",
            "company_registry": self.company_id.company_registry or "",
            "company": self.company_id.name or "",
            "company_legal_name": self._firm_legal_name(),
            "firm_signatory": self.firm_signatory_id.name or "",
            "firm_signatory_title": self._firm_signatory_title(),
            "reference": self.name or "",
            "title": self.title or "",
            "effective_date": date(self.date_effective),
            "service_date": date(self.date_service_start),
            "end_date": date(self.date_end),
            "hourly_rate": money(self.hourly_rate),
            "liability_cap_amount": money(self.liability_cap_amount),
            "jurisdiction": self.jurisdiction or "",
            "total_hours_firm": f"{self.total_hours_firm:g}",
            "total_hours_cap": f"{self.total_hours_cap:g}",
            "amount_min": money(self.amount_min),
            "amount_max": money(self.amount_max),
        }
        share = self.volet_ids.filtered(lambda v: v.kind == "revenue_share")[:1]
        values["revenue_share_percent"] = share._share_percent_label() if share else ""
        values["revenue_share_months"] = (
            str(share.share_months) if share and share.share_months else ""
        )
        values["revenue_share_months_words"] = (
            self._words(share.share_months) if share and share.share_months else ""
        )
        for field in (
            "term_months",
            "renewal_notice_days",
            "notice_days",
            "payment_terms_days",
            "acceptance_days",
            "nonsolicit_months",
            "liability_cap_months",
        ):
            number = self[field] or 0
            values[field] = str(number)
            values[field + "_words"] = self._words(number)
        return values

    # ── Printed agreement ───────────────────────────────────────────────────
    def _firm_legal_name(self):
        self.ensure_one()
        company = self.company_id
        return (
            self.firm_legal_name or company.agreement_legal_name or company.name or ""
        )

    def _client_legal_name(self):
        """The name the client signs under: the agreement's, else the
        contact's legal name (when a module adds one), else its name."""
        self.ensure_one()
        partner = self.partner_id
        contact_legal = partner.legal_name if "legal_name" in partner._fields else False
        return self.partner_legal_name or contact_legal or partner.name or ""

    def _client_trade_name(self):
        """The client's name as the agreement was sent, else the contact's."""
        self.ensure_one()
        return self.partner_trade_name or self.partner_id.name or ""

    def _firm_short_name(self):
        self.ensure_one()
        company = self.company_id
        return (
            self.firm_short_name or company.agreement_short_name or company.name or ""
        )

    def _firm_signatory_title(self):
        self.ensure_one()
        signatory = self.firm_signatory_id
        if not signatory:
            return ""
        if self.firm_signatory_title:
            return self.firm_signatory_title
        company = self.company_id
        if (
            signatory == company.agreement_signatory_id
            and company.agreement_signatory_function
        ):
            return company.agreement_signatory_function
        return signatory.function or ""

    @staticmethod
    def _address(partner):
        return ", ".join(
            filter(
                None,
                [
                    partner.street,
                    partner.street2,
                    partner.city,
                    partner.state_id.code,
                    partner.zip,
                ],
            )
        )

    def _report_parties(self):
        """The two parties as the agreement introduces them: legal name,
        address, who represents them, and the short name the clauses use."""
        self.ensure_one()
        env = self.with_context(lang=self.lang).env

        def party(name, address, signatory, title, short_name):
            # A name already marked up (legal name and trade name) keeps its own
            # bold parts.
            text = (
                name
                if isinstance(name, Markup)
                else Markup("<strong>%s</strong>") % name
            )
            if address:
                text += Markup(", %s") % address
            if signatory:
                person = Markup("%s, %s") % (signatory, title) if title else signatory
                text += Markup(", ") + Markup(
                    escape(env._("represented by %(person)s"))
                ) % {"person": person}
            return (
                text
                + Markup(" ")
                + Markup(escape(env._("(hereinafter “%(name)s”)")))
                % {"name": short_name}
            )

        firm = party(
            self._firm_legal_name(),
            self._address(self.company_id.partner_id),
            self.firm_signatory_id.name,
            self._firm_signatory_title(),
            self._firm_short_name(),
        )
        legal = self._client_legal_name()
        trade = self._client_trade_name()
        client_name = legal
        if trade and legal and trade != legal:
            client_name = Markup(
                escape(env._("%(legal)s, doing business as %(trade)s"))
            ) % {
                "legal": Markup("<strong>%s</strong>") % legal,
                "trade": Markup("<strong>%s</strong>") % trade,
            }
        client = party(
            client_name,
            self._address(self.partner_id),
            self.partner_signatory_id.name,
            self.partner_signatory_id.function,
            env._("Client"),
        )
        return firm, client

    def _report_blocks(self):
        """Clause lines grouped so that nothing breaks between a section title
        and the clause under it: a title alone at the foot of a page says
        nothing, and the reader turns the page to find what it announced.
        Consecutive titles (an article, then a sub-heading) chain until the
        first clause."""
        self.ensure_one()
        blocks = []
        for line in self.clause_line_ids:
            if blocks and blocks[-1][-1].is_section:
                blocks[-1].append(line)
            else:
                blocks.append([line])
        return blocks

    def _render_text(self, html):
        """Replace the merge fields of a clause body. Values are escaped; an
        unknown field is left visible, wrapped in a marker, never removed."""
        self.ensure_one()
        values = self._merge_values()

        def replace(match):
            key = match.group(1)
            if key in values:
                return str(escape(values[key]))
            return f'<span class="bf_agreement_unresolved">{{{{{key}}}}}</span>'

        # The values are escaped, but a merge field may sit inside an
        # attribute (a link to {{client}}): the result is sanitized again.
        return Markup(html_sanitize(MERGE_RE.sub(replace, str(html or ""))))

    def _unresolved_fields(self):
        """Merge fields used by the clauses that have no value on this agreement."""
        self.ensure_one()
        values = self._merge_values()
        missing = set()
        for line in self.clause_line_ids:
            for key in MERGE_RE.findall(str(line.body_html or "")):
                if key not in values or values[key] in ("", "0"):
                    missing.add(key)
        return sorted(missing)

    # ── Actions ─────────────────────────────────────────────────────────────
    def action_load_type_clauses(self):
        """Copy the clauses of the agreement type, replacing any loaded ones."""
        for agreement in self:
            agreement._check_editable(_("clauses"))
            if not agreement.type_id:
                raise UserError(_("Choose an agreement type first."))
            internal(agreement.clause_line_ids).unlink()
            lines = []
            for type_line in agreement.type_id.line_ids:
                clause = type_line.clause_id
                lines.append(
                    (
                        0,
                        0,
                        {
                            "sequence": type_line.sequence,
                            "clause_id": clause.id,
                            "heading": clause.heading,
                            "is_section": clause.is_section,
                            "body_html": clause.body_html,
                            "source_body": clause.body_html,
                            "source_version": clause.version,
                            "required": type_line.required,
                        },
                    )
                )
            internal(agreement).write({"clause_line_ids": lines})
        return True

    def action_send(self):
        for agreement in self:
            if agreement.state != "draft":
                raise UserError(_("Only a draft agreement can be sent."))
            if not agreement.clause_line_ids and not agreement.document_file:
                raise UserError(
                    _(
                        "%s has neither clauses nor a prepared PDF: there is nothing "
                        "to send.",
                        agreement.name,
                    )
                )
            if agreement.clause_line_ids and not agreement.document_file:
                missing = agreement._unresolved_fields()
                if missing:
                    raise UserError(
                        _(
                            "Some merge fields have no value on %(ref)s: %(fields)s. "
                            "Fill the terms, or edit the clauses that use them.",
                            ref=agreement.name,
                            fields=", ".join(missing),
                        )
                    )
            # What was offered names the client: a later edit of the contact
            # must not rewrite it.
            frozen = {"partner_trade_name": agreement.partner_id.name or False}
            if not agreement.partner_legal_name:
                frozen.update(
                    partner_legal_name=agreement._client_legal_name() or False,
                    partner_names_frozen=True,
                )
            agreement.write(frozen)
            internal(agreement).state = "sent"
        return True

    def action_mark_signed(self):
        for agreement in self:
            if agreement.state != "sent":
                raise UserError(
                    _("Only an agreement sent for signature can be signed.")
                )
            internal(agreement).write(
                {
                    "state": "signed",
                    "date_signed": agreement.date_signed
                    or fields.Date.context_today(agreement),
                }
            )
        return True

    def action_activate(self):
        """The agreement is in force: arm what it promises."""
        for agreement in self:
            if agreement.state != "signed":
                raise UserError(_("Only a signed agreement can be put in force."))
            internal(agreement).state = "active"
            agreement._fill_project_hours()
            agreement._arm_obligations()
        return True

    def action_close(self):
        for agreement in self:
            if agreement.state != "active":
                raise UserError(_("Only an agreement in force can be ended."))
            internal(agreement).state = "closed"
        return True

    def action_cancel(self):
        for agreement in self:
            if agreement.state not in ("draft", "sent"):
                raise UserError(
                    _("A signed agreement cannot be cancelled: end it instead.")
                )
            internal(agreement).state = "cancelled"
        return True

    def action_reset_draft(self):
        if not (
            self.env.su
            or self.env.user.has_group("bf_agreement.group_bf_agreement_manager")
        ):
            raise AccessError(
                _("Only an agreements administrator can return an agreement to draft.")
            )
        for agreement in self:
            if agreement.state not in ("sent", "cancelled"):
                raise UserError(
                    _(
                        "Only a sent or cancelled agreement can return to draft. A "
                        "signed agreement changes through an amendment."
                    )
                )
            internal(agreement).state = "draft"
            # Back to draft, the client is named by the contact again, unless
            # someone typed its legal name.
            thawed = {"partner_trade_name": False, "partner_names_frozen": False}
            if agreement.partner_names_frozen:
                thawed["partner_legal_name"] = False
            agreement.write(thawed)
        return True

    def action_print(self):
        return self.env.ref("bf_agreement.action_report_agreement").report_action(self)

    # ── What the agreement arms ─────────────────────────────────────────────
    def _fill_project_hours(self):
        """Fill the project's allocated hours from the scope lines, only when the
        project has none: an hour budget someone set by hand is never replaced.
        The field comes with Timesheets (hr_timesheet): without it, there is no
        hour budget to fill and the agreement goes in force all the same."""
        self.ensure_one()
        project = self.project_id
        if not project or "allocated_hours" not in project._fields:
            return
        if not project.allocated_hours and self.total_hours_cap:
            # Putting the agreement in force is what the agreement user may do;
            # managing projects is not. The one write it implies is done here,
            # bounded to an empty budget.
            project.sudo().allocated_hours = self.total_hours_cap
            self.message_post(
                body=_(
                    "Allocated hours of %(project)s set to %(hours)s h from the scope "
                    "lines (fixed-fee hours plus caps).",
                    project=project.display_name,
                    hours=f"{self.total_hours_cap:g}",
                )
            )

    def _obligation_plan(self):
        """(date, summary, note) of each activity the agreement promises."""
        self.ensure_one()
        plan = []
        if self.invoice_on_service_start and self.date_service_start:
            plan.append(
                (
                    self.date_service_start,
                    _("Invoice the recurring service at go-live (%s)", self.name),
                    _(
                        "The agreement bills the recurring service in advance at "
                        "go-live, "
                        "payable in %s days.",
                        self.payment_terms_days,
                    ),
                )
            )
        if self.date_end and self.term_months:
            notice_deadline = self.date_end - timedelta(
                days=self.renewal_notice_days or 0
            )
            if self.auto_renew:
                summary = _(
                    "Renewal of %s: decide indexation and notify the client", self.name
                )
                note = _(
                    "The term ends on %(end)s and renews automatically unless a "
                    "party gives written notice before %(notice)s. Any indexation "
                    "is announced to the client before the renewal.",
                    end=format_date(self.env, self.date_end),
                    notice=format_date(self.env, notice_deadline),
                )
            else:
                summary = _("End of term of %s: renew or close", self.name)
                note = _(
                    "The term ends on %s and does not renew by itself.",
                    format_date(self.env, self.date_end),
                )
            # A month before the notice deadline, to leave time to decide.
            plan.append((notice_deadline - relativedelta(months=1), summary, note))
        for installment in self.installment_ids:
            if not installment.date:
                continue
            plan.append(
                (
                    installment.date,
                    _(
                        "Invoice installment %(n)s of %(ref)s",
                        n=installment._label_number(),
                        ref=self.name,
                    ),
                    installment._obligation_note(),
                )
            )
        if self.timesheet_transmission == "monthly":
            start = self.date_service_start or self.date_effective or self.date_signed
            if start:
                plan.append(
                    (
                        start + relativedelta(day=31),
                        _("Send this month's timesheets to the client (%s)", self.name),
                        _(
                            "The agreement promises the timesheets to the client "
                            "every month."
                        ),
                    )
                )
        return plan

    def _arm_obligations(self):
        """Create the activities of ``_obligation_plan`` once. Re-running it
        creates nothing twice: an activity with the same summary is kept."""
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        for agreement in self:
            existing = set(agreement.activity_ids.mapped("summary"))
            for date_deadline, summary, note in agreement._obligation_plan():
                if summary in existing:
                    continue
                agreement.activity_schedule(
                    activity_type_id=todo.id if todo else False,
                    date_deadline=date_deadline,
                    summary=summary,
                    note=note,
                    user_id=(agreement.user_id or self.env.user).id,
                )
            agreement.obligations_armed = True
        return True

    # ── Smart buttons ───────────────────────────────────────────────────────
    def action_view_risks(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Risks"),
            "res_model": "bf.agreement.risk",
            "view_mode": "list,form",
            "domain": [("agreement_id", "=", self.id)],
            "context": {"default_agreement_id": self.id},
        }
