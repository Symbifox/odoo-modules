"""Requests a person makes about their personal information.

Before this file the module followed no such request: no 30-day deadline, no written
response, no reasoned refusal, no export. The law read here is the text of
the LPRPSP as of 2026-10-15, and only the provisions below:

* s. 27: confirm, communicate, give a copy ; 3rd para.: computerized information collected
  from the applicant is communicated, on request, in a structured, commonly used format ;
* s. 28: rectification ; s. 28.1: cessation of dissemination, de-indexation, re-indexation,
  to which ss. 30, 32 and 34 apply ;
* s. 30: a request is considered only if made in writing by a person proving their identity ;
* s. 32: written response, with diligence and no later than 30 days after the date the
  request is received ; failing that, the request is deemed refused ;
* s. 33: access is free, a reasonable charge must be announced beforehand ;
* s. 34: a refusal gives its reasons, the provision of the Act it relies on, the remedies
  open to the applicant under the Act and the time limit for exercising them.

What the excerpt does NOT carry, and this file therefore does not assert: the remedies
themselves and their time limit (s. 34 names them without stating them), any time limit for
a withdrawal of consent or a complaint, any rule to compute a period (holidays), any
retention period for the file of a request. See ``STATUTORY_TYPES`` and
``_retention_days``.

Two READINGS made here are not the wording of the Act, and every text shown says so: a
deletion request is handled as a rectification (s. 28), and a verbal request is followed
with the statutory deadline although s. 30 considers only a written one (strict sense kept).
The 30 days given to a withdrawal or a complaint are an internal target of the organization:
no text presents them as a time limit of the Act.

Nothing here writes to the person: reminders are internal activities, the response is a
document somebody prints or sends by hand.
"""
import csv
import hashlib
import io
import json
import logging
import re
from datetime import timedelta

import pytz

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import SQL

_logger = logging.getLogger(__name__)

# s. 32: "no later than 30 days after the date the request is received".
STATUTORY_RESPONSE_DAYS = 30

# The types whose response time is the statutory one. Access and rectification are named
# by s. 32. Portability is a way of communicating under s. 27 (3rd para.), so an access
# request. s. 28.1 says ss. 30, 32 and 34 apply to a request to cease dissemination or to
# de-index. A deletion request is read as a rectification under s. 28 (information whose
# keeping the law does not authorize): the strictest reading, to be confirmed.
STATUTORY_TYPES = ("access", "rectification", "portability", "dissemination", "erasure")

OPEN_STATES = ("received", "identity_verified", "in_progress")
CLOSED_STATES = ("answered", "refused", "cancelled")

# Floor of the retention of a closed request, in days. The only duration the excerpt gives
# for what served a decision about a person is "at least one year following the decision"
# (s. 11, 2nd para.), read here by analogy. The default (3 years) is a prudent choice that
# no article of the excerpt carries: to be decided by the privacy officer.
RETENTION_FLOOR_DAYS = 365
RETENTION_DEFAULT_DAYS = 1095

# One activity type per kind of notice: the type tells them apart when the deadline moves.
ACTIVITY_TYPES = {
    "answer": "privacy_consent.mail_activity_type_rights_request",
    "reminder": "privacy_consent.mail_activity_type_rights_reminder",
    "overdue": "privacy_consent.mail_activity_type_rights_overdue",
}

# The day retained for an account that has no timezone (the system account, a scheduled
# job, the intake route) when the company carries none either: the earliest day it can be
# anywhere (UTC-12). A deadline counted from it can be a day early, never a day late.
FALLBACK_TIMEZONE = "Etc/GMT+12"

# A cell that starts with a sign and holds only what a telephone number or a plain number
# is made of. Without a letter, no function, no DDE call and no link can be formed.
_CSV_SIGNED_NUMBER = re.compile(r"[+-][0-9 ().-]*[0-9][0-9 ().-]*")


class PrivacyRightsRequest(models.Model):
    _name = "privacy.rights.request"
    _description = "Request from a person concerned"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "response_deadline, id"
    _rec_name = "name"

    name = fields.Char(
        string="Reference", required=True, readonly=True, copy=False, index=True,
        default="/")
    request_type = fields.Selection(
        selection=[
            ("access", "Access"),
            ("rectification", "Rectification"),
            ("portability", "Portability"),
            ("withdrawal", "Withdrawal of consent"),
            ("dissemination", "Cessation of dissemination or de-indexation"),
            ("erasure", "Deletion"),
            ("complaint", "Complaint"),
        ],
        string="Request type", required=True, default="access", tracking=True, index=True,
        help="Access, rectification, portability and cessation of dissemination are "
             "given a response time by the Act (ss. 27 to 32). A deletion is handled "
             "here as a rectification under s. 28: a reading chosen by the "
             "organization, not the wording of the Act. A withdrawal of consent and a "
             "complaint follow an internal target set by the organization: no time "
             "limit of the Act is shown for them.")
    legal_reference = fields.Char(
        string="Provision", compute="_compute_legal_reference",
        help="The provision of the Act this type of request is read under.")

    # --- Who ---------------------------------------------------------------------------
    partner_id = fields.Many2one(
        comodel_name="res.partner", string="Person concerned by the request", index=True,
        tracking=True,
        # The request is the proof of what was answered: it outlives the contact it names.
        ondelete="set null",
        help="The person the information is about. Left empty until the person is "
             "identified: a request received from a public form is never linked to a "
             "contact on the strength of a typed address.")
    requester_name = fields.Char(
        string="Applicant (as written)", tracking=True,
        help="The name given by whoever made the request.")
    requester_email = fields.Char(string="Applicant's email")
    requester_capacity = fields.Selection(
        selection=[
            ("self", "The person concerned"),
            ("representative", "Representative"),
            ("heir", "Heir or successor"),
            ("liquidator", "Liquidator of the succession"),
            ("beneficiary", "Beneficiary of life insurance or of a death benefit"),
            ("parental_authority", "Person having parental authority"),
            ("relative_deceased", "Spouse or close relative of a deceased person"),
        ],
        string="Acting as", required=True, default="self",
        help="The capacity in which the applicant proves their identity (s. 30).")
    channel = fields.Selection(
        selection=[
            ("form", "Form"),
            ("email", "Email"),
            ("mail", "Letter"),
            ("in_person", "Handed in person"),
            ("verbal", "Verbal, not yet in writing"),
            ("other", "Other"),
        ],
        string="Received by", required=True, default="email",
        help="A request for access or rectification is considered only if made in "
             "writing (s. 30). A verbal request is recorded so the person can be "
             "helped to put it in writing. Its deadline is followed all the same, and "
             "shown as deemed refused once passed: the strict sense is kept, so that "
             "nobody waits on a formality.")
    description = fields.Text(
        string="What is asked",
        help="The request in the person's own words, and what it covers.")
    origin = fields.Selection(
        selection=[("backoffice", "Entered by the team"),
                   ("intake", "Received by the intake route")],
        string="Origin", required=True, default="backoffice", readonly=True, copy=False)
    external_reference = fields.Char(
        string="External reference", copy=False, index=True, readonly=True,
        help="Identifier given by the form that sent the request. A second delivery "
             "with the same identifier does not open a second request.")

    # --- When --------------------------------------------------------------------------
    received_date = fields.Date(
        string="Received on", required=True, tracking=True, index=True,
        default=lambda self: fields.Date.context_today(self),
        help="The date the request was received. For the types the Act gives a "
             "response time to, that time runs from it (s. 32). For a withdrawal of "
             "consent or a complaint, the internal target of the organization does.")
    response_deadline = fields.Date(
        string="Response deadline", compute="_compute_response_deadline", store=True,
        index=True, tracking=True,
        help="Statutory types: 30 days after the date of receipt (s. 32), counted in "
             "calendar days and never extended. Other types: the internal target.")
    deadline_basis = fields.Selection(
        selection=[("statutory", "Statutory (s. 32)"), ("internal", "Internal target")],
        string="Deadline basis", compute="_compute_response_deadline", store=True)
    days_left = fields.Integer(string="Days left", compute="_compute_overdue")
    is_overdue = fields.Boolean(
        string="Overdue", compute="_compute_overdue", search="_search_is_overdue",
        help="Still open after its deadline.")
    deemed_refused = fields.Boolean(
        string="Deemed refused", compute="_compute_overdue",
        help="Statutory deadline passed without a response: the request is deemed "
             "refused (s. 32, 2nd para.). Shown for a verbal request too, although "
             "s. 30 considers only a written one: the strict sense is kept. Never "
             "shown for an internal target.")

    # --- Who answers -------------------------------------------------------------------
    user_id = fields.Many2one(
        comodel_name="res.users", string="Responsible", index=True, tracking=True,
        domain="[('share', '=', False)]",
        help="The person in charge of the protection of personal information, to whom "
             "the request is addressed (s. 30). Named on the company, otherwise a "
             "member of the privacy officer group.")
    state = fields.Selection(
        selection=[
            ("received", "Received"),
            ("identity_verified", "Identity verified"),
            ("in_progress", "Being processed"),
            ("answered", "Answered"),
            ("refused", "Declined"),
            ("cancelled", "Closed without response"),
        ],
        string="State", required=True, default="received", tracking=True, index=True,
        copy=False)

    # --- Identity (s. 30). No document is ever stored: a box, a method, a note. ---------
    identity_verified = fields.Boolean(string="Identity verified", tracking=True, copy=False)
    identity_method = fields.Selection(
        selection=[
            ("known_address", "Reply from an address already on file"),
            ("callback", "Call back to a number already on file"),
            ("portal_account", "Signed-in account of the person"),
            ("in_person", "Identity document shown, not copied"),
            ("mandate", "Mandate or proof of capacity shown, not copied"),
            ("other", "Other, described in the note"),
        ],
        string="Verification method", tracking=True, copy=False)
    identity_note = fields.Text(
        string="Verification note", copy=False,
        help="How the identity was established. Never copy, scan or attach an identity "
             "document, and never write its number here.")
    identity_verified_by_id = fields.Many2one(
        comodel_name="res.users", string="Verified by", readonly=True, copy=False)
    identity_verified_on = fields.Datetime(string="Verified on", readonly=True, copy=False)

    # --- Response (ss. 32, 33, 34, 28.1) ------------------------------------------------
    response_date = fields.Date(string="Response date", tracking=True, copy=False)
    response_form = fields.Selection(
        selection=[
            ("email", "Email"),
            ("mail", "Letter"),
            ("in_person", "Handed in person"),
            ("secure_transfer", "Secure transfer"),
            ("other", "Other"),
        ],
        string="Response sent by", tracking=True, copy=False,
        help="How the written response was given. The module produces the document, "
             "a person sends it.")
    response_lang = fields.Selection(
        selection="_selection_response_lang", string="Language of the response",
        help="Language of the response document. Empty: the language of the person, "
             "otherwise of the company.")
    response_note = fields.Text(
        string="What was done", copy=False,
        help="Printed in the response: what was communicated, rectified or stopped.")
    partial_refusal = fields.Boolean(
        string="Part of the request is refused", copy=False,
        help="The response grants only part of what was asked. The refused part is "
             "reasoned like any refusal (s. 34).")
    dissemination_action = fields.Selection(
        selection=[
            ("ceased", "Dissemination ceased"),
            ("deindexed", "Hyperlink de-indexed"),
            ("reindexed", "Hyperlink re-indexed"),
        ],
        string="Attested action", copy=False,
        help="What the written response attests when the request is granted (s. 28.1).")
    refusal_reason = fields.Text(
        string="Reasons for the refusal", copy=False,
        help="s. 34: every refusal gives its reasons.")
    refusal_legal_provision = fields.Char(
        string="Provision relied on", copy=False,
        help="s. 34: the provision of the Act on which the refusal is based.")
    refusal_recourse = fields.Text(
        string="Remedies and time limit", copy=False,
        help="s. 34: the remedies open to the applicant under the Act and the time "
             "limit for exercising them. Written by the privacy officer: the module "
             "ships no wording for them.")
    fee_amount = fields.Float(
        string="Charge announced", digits=(12, 2), copy=False,
        help="Access is free. A reasonable charge for transcription, reproduction or "
             "transmission is announced before proceeding (s. 33).")
    fee_notified_on = fields.Date(string="Charge announced on", copy=False)
    cancel_reason = fields.Text(
        string="Reason for closing", copy=False,
        help="Why the request is closed without a response: withdrawn by the "
             "applicant, duplicate, entered by mistake.")
    closed_on = fields.Date(
        string="Closed on", readonly=True, copy=False, index=True,
        help="The day the request was really closed, whatever date the response bears.")
    answered_late = fields.Boolean(
        string="Answered after the deadline", readonly=True, copy=False,
        help="The response bears a date after the deadline.")
    closed_late = fields.Boolean(
        string="Closed after the deadline", readonly=True, copy=False, index=True,
        help="The request was still open after its deadline. Set on the day it is "
             "closed, whatever its final state and whatever date the response bears.")
    correction_reason = fields.Text(
        string="Reason for the correction", copy=False,
        help="Written by the privacy officer before a correction that gives the "
             "request more time: a later date of receipt, another type once the "
             "deadline has passed or one that moves it later, a response dated on or "
             "before a deadline already missed. Logged in the discussion with the "
             "correction, then emptied.")

    # --- What was done -----------------------------------------------------------------
    consent_ids = fields.Many2many(
        comodel_name="privacy.consent", relation="privacy_rights_request_consent_rel",
        column1="request_id", column2="consent_id", string="Consents concerned",
        copy=False,
        help="The consents withdrawn or corrected in response to this request.")
    destruction_request_ids = fields.Many2many(
        comodel_name="privacy.destruction.request",
        relation="privacy_rights_request_destruction_rel",
        column1="request_id", column2="destruction_id", string="Destruction requests",
        copy=False)
    export_attachment_ids = fields.Many2many(
        comodel_name="ir.attachment", relation="privacy_rights_request_export_rel",
        column1="request_id", column2="attachment_id", string="Export files",
        readonly=True, copy=False)
    export_generated_on = fields.Datetime(
        string="Export produced on", readonly=True, copy=False)
    export_generated_by_id = fields.Many2one(
        comodel_name="res.users", string="Export produced by", readonly=True, copy=False)
    export_summary = fields.Text(
        string="What the export held", readonly=True, copy=False,
        help="Sections of the last export and the number of records in each. No content.")
    export_with_response = fields.Boolean(
        string="Export communicated with the response", readonly=True, copy=False,
        help="Export files were on the request the day it was answered. They are "
             "removed at closing: their fingerprints, date, author and summary stay.")
    export_digest = fields.Text(
        string="Export fingerprints", readonly=True, copy=False,
        help="SHA-256 of each export file produced. Kept when the files are removed, "
             "so what was communicated can still be told apart.")
    holdings_inventory = fields.Text(
        string="Where the person appears", readonly=True, copy=False,
        # Read only by who may produce it: it counts across every company.
        groups="privacy_consent.group_privacy_manager",
        help="Count, model by model, of the records that point to this contact. An "
             "aid to answer an access request beyond the register: no content.")
    privacy_lookup_available = fields.Boolean(compute="_compute_privacy_lookup_available")

    # --- Reminders given (one per deadline) --------------------------------------------
    reminder_for = fields.Date(string="Reminder given for", readonly=True, copy=False)
    overdue_notified_for = fields.Date(
        string="Overdue notice given for", readonly=True, copy=False)

    company_id = fields.Many2one(
        comodel_name="res.company", string="Company", required=True, index=True,
        tracking=True, default=lambda self: self.env.company)

    # Written only by this model's own code. A stored computed field or a read-only one is
    # still writable by RPC: the guard is in `write`, not in the view.
    _SYSTEM_FIELDS = (
        "name", "origin", "external_reference", "response_deadline", "deadline_basis",
        "identity_verified_by_id", "identity_verified_on", "closed_on", "answered_late",
        "closed_late", "export_attachment_ids", "export_generated_on",
        "export_generated_by_id", "export_digest", "export_summary",
        "export_with_response", "holdings_inventory", "reminder_for",
        "overdue_notified_for",
    )
    # Frozen once the request is closed: what the response rested on, and what it shows.
    _FROZEN_WHEN_CLOSED = (
        "request_type", "partner_id", "requester_name", "requester_email",
        "requester_capacity", "channel", "description", "received_date", "company_id",
        "identity_verified", "identity_method", "identity_note",
        "response_date", "response_form", "response_lang", "response_note",
        "partial_refusal", "dissemination_action", "refusal_reason",
        "refusal_legal_provision", "refusal_recourse", "fee_amount", "fee_notified_on",
        "cancel_reason", "state", "consent_ids", "destruction_request_ids",
        "framework_id", "correction_reason",
    )
    # The ONLY fields of this model still written on a closed request, and why. A stored
    # field added later goes in one of the three lists: a test fails otherwise.
    _WRITABLE_WHEN_CLOSED = (
        "user_id",  # whoever was in charge may leave: the file is handed to someone else
    )
    _TRANSITIONS = {
        "received": {"identity_verified", "in_progress", "refused", "cancelled"},
        "identity_verified": {"in_progress", "answered", "refused", "cancelled"},
        "in_progress": {"answered", "refused", "cancelled"},
        "answered": set(),
        "refused": set(),
        "cancelled": set(),
    }

    # === Computes ======================================================================

    @api.model
    def _selection_response_lang(self):
        return self.env["res.lang"].get_installed()

    @api.model
    def _int_param(self, key, default, minimum):
        raw = self.env["ir.config_parameter"].sudo().get_param(key)
        # An absent parameter reads False, and int(False) is 0: it must not pass for a value.
        if not isinstance(raw, str) or not raw.strip():
            return default
        try:
            value = int(raw.strip())
        except ValueError:
            return default
        return value if value >= minimum else default

    @api.model
    def _deadline_of(self, received_date, request_type):
        """(deadline, basis) of a request of this type received on this date."""
        statutory = request_type in STATUTORY_TYPES
        # Days allowed for the types the excerpt gives no time limit for.
        internal_days = self._int_param(
            "privacy_consent.rights_internal_target_days", STATUTORY_RESPONSE_DAYS, 1)
        days = STATUTORY_RESPONSE_DAYS if statutory else internal_days
        # Calendar days from the date of receipt. Nothing in the excerpt extends a
        # period that ends on a holiday: the date is never pushed back.
        deadline = received_date + timedelta(days=days) if received_date else False
        return deadline, "statutory" if statutory else "internal"

    @api.depends("received_date", "request_type")
    def _compute_response_deadline(self):
        for request in self:
            request.response_deadline, request.deadline_basis = self._deadline_of(
                request.received_date, request.request_type)

    @api.depends_context("uid", "tz")
    @api.depends("response_deadline", "state", "deadline_basis")
    def _compute_overdue(self):
        today = fields.Date.context_today(self)
        for request in self:
            is_open = request.state in OPEN_STATES and bool(request.response_deadline)
            request.days_left = (request.response_deadline - today).days if is_open else 0
            request.is_overdue = is_open and request.response_deadline < today
            request.deemed_refused = (
                request.is_overdue and request.deadline_basis == "statutory")

    @api.model
    def _search_is_overdue(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise UserError(self.env._("Unsupported search on the overdue flag."))
        overdue = [("state", "in", OPEN_STATES),
                   ("response_deadline", "<", fields.Date.context_today(self))]
        if (operator == "=") == value:
            return overdue
        return ["!"] + expression.normalize_domain(overdue)

    @api.depends("request_type")
    def _compute_legal_reference(self):
        labels = {
            "access": self.env._("s. 27"),
            "rectification": self.env._("s. 28"),
            "portability": self.env._("s. 27, 3rd para."),
            "withdrawal": self.env._("s. 8, 1st para., (4)"),
            "dissemination": self.env._("s. 28.1"),
            "erasure": self.env._("s. 28"),
            "complaint": self.env._("s. 3.2"),
        }
        for request in self:
            request.legal_reference = labels.get(request.request_type, "")

    def _compute_privacy_lookup_available(self):
        # Odoo's own `privacy_lookup` is used when it is there; nothing depends on it.
        available = ("privacy.lookup.wizard" in self.env
                     and self.env.user.has_group("base.group_system"))
        for request in self:
            request.privacy_lookup_available = available

    # === Who is told ===================================================================

    def _responsible_candidates(self):
        """Accounts that may be put in charge, in order of preference.

        The privacy officer named on the company first (s. 3.1), then the members of the
        privacy officer group. The module's data re-enrols the administrator account in
        that group at every upgrade (audit, A18): it comes last, so a real officer of
        the client is preferred to the integrator's account.
        """
        self.ensure_one()
        company_partner = self.company_id.sudo().partner_id
        candidates = company_partner.privacy_officer_partner_id.with_context(
            active_test=False).user_ids.sorted("id")
        group = self.env.ref("privacy_consent.group_privacy_officer", raise_if_not_found=False)
        if group:
            admin = self.env.ref("base.user_admin", raise_if_not_found=False)
            members = group.sudo().with_context(active_test=False).users.sorted("id")
            candidates |= members.filtered(lambda u: u != admin)
            candidates |= members.filtered(lambda u: u == admin)
        return candidates

    def _user_can_be_responsible(self, user):
        """An active internal account, never OdooBot, that can open this request."""
        self.ensure_one()
        if not user or user.id == SUPERUSER_ID:
            return False
        if not user.active or user.share:
            return False
        # Judged on the companies of that account, not on those of whoever is acting.
        return self.with_user(user).with_context(allowed_company_ids=False).has_access("read")

    def _default_responsible(self):
        self.ensure_one()
        for user in self._responsible_candidates():
            if self._user_can_be_responsible(user):
                return user
        return self.env["res.users"]

    @api.constrains("user_id", "company_id")
    def _check_responsible(self):
        for request in self:
            if request.user_id and not request._user_can_be_responsible(request.user_id):
                raise ValidationError(self.env._(
                    "%(user)s cannot be put in charge of this request: the responsible "
                    "is an active internal account that can open it.",
                    user=request.user_id.display_name))

    def _today_of(self, user):
        """The assignee's today, not the server's."""
        return fields.Date.context_today(self.with_context(tz=(user.tz or "UTC")))

    @api.model
    def _company_timezone(self, company):
        """(timezone, where it was read) of a company.

        Odoo gives a company no timezone of its own: it is the one of its contact
        (`res.company.partner_id.tz`). The timezone of its working hours
        (`resource_calendar_id.tz`, when the `resource` module is there) is NOT read: it
        is a default taken at installation from whoever installed, not a statement
        about the company. When the contact says nothing, `FALLBACK_TIMEZONE`.
        """
        name = company.sudo().partner_id.tz
        if name and name in pytz.all_timezones_set:
            return name, "company"
        return FALLBACK_TIMEZONE, "fallback"

    @api.model
    def _company_today(self, company, warn=True):
        """The day it is at the company."""
        name, source = self._company_timezone(company)
        if source == "fallback" and warn:
            _logger.warning(
                "Company %s carries no timezone on its contact: the day is taken at "
                "UTC-12, the earliest it can be. Set the timezone of the company.",
                company.id)
        now = pytz.utc.localize(fields.Datetime.now())
        return now.astimezone(pytz.timezone(name)).date()

    def _acting_today(self, company):
        """Today for whoever acts. The system account (a scheduled job, the intake route,
        a bridge) and an account without a timezone have no day of their own: the
        company's is used. The timezone set on the system account is nobody's."""
        if self.env.uid != SUPERUSER_ID and (
                self.env.context.get("tz") or self.env.user.tz):
            return fields.Date.context_today(self)
        return self._company_today(company)

    def _acts_as_officer(self):
        """The superuser, or a member of the privacy officer group."""
        return self.env.su or self.env.user.has_group(
            "privacy_consent.group_privacy_officer")

    def _in_register_language(self):
        """Activities and log notes are written in the language of the house."""
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        return self.with_context(lang=langue) if self.env.lang != langue else self

    def _activity_wording(self, kind):
        """(summary, note) of an activity of this kind, for the deadline as it stands.

        A statutory deadline and an internal target are never worded alike: only the
        first is a time limit of the Act, and only its passing deems the request refused.
        """
        self.ensure_one()
        values = {"ref": self.name, "date": self.response_deadline}
        statutory = self.deadline_basis == "statutory"
        if kind == "answer":
            if statutory:
                summary = self.env._("Answer request %(ref)s by %(date)s", **values)
            else:
                summary = self.env._(
                    "Answer request %(ref)s by %(date)s (internal target)", **values)
            note = self.env._(
                "Verify the identity of the applicant, then answer in writing. Nothing "
                "is sent to the person by the system.")
        elif kind == "reminder":
            if statutory:
                summary = self.env._("Request %(ref)s is due on %(date)s", **values)
                note = self.env._("Reminder before the response deadline.")
            else:
                summary = self.env._(
                    "Request %(ref)s: internal target on %(date)s", **values)
                note = self.env._(
                    "Reminder before the internal target. This target is the "
                    "organization's own: it is not a time limit set by the Act.")
        elif statutory:
            summary = self.env._(
                "OVERDUE: request %(ref)s was due on %(date)s", **values)
            note = self.env._(
                "The statutory deadline has passed: the request is deemed refused "
                "(s. 32). Answer in writing without further delay.")
        else:
            summary = self.env._(
                "Internal target passed: request %(ref)s, %(date)s", **values)
            note = self.env._(
                "The internal target for this request has passed. This target is the "
                "organization's own: it is not a time limit set by the Act, and the "
                "request is not deemed refused.")
        return summary, note

    def _schedule_for_responsible(self, kind, deadline):
        """An internal activity of this kind for the responsible. False when nobody
        can be told."""
        self.ensure_one()
        user = self.user_id
        if not user or not self._user_can_be_responsible(user):
            return False
        summary, note = self._activity_wording(kind)
        # Never born overdue.
        self.activity_schedule(
            ACTIVITY_TYPES[kind], summary=summary, note=note, user_id=user.id,
            date_deadline=max(self._today_of(user), deadline))
        return True

    def _schedule_creation_activity(self):
        for request in self:
            request = request._in_register_language()
            done = request._schedule_for_responsible("answer", request.response_deadline)
            if not done:
                _logger.warning(
                    "privacy.rights.request %s has nobody in charge: name a privacy "
                    "officer on company %s", request.id, request.company_id.id)

    # === Entry points ==================================================================

    @api.model
    def register_request(self, values, origin="backoffice"):
        """Single entry point to open a request, for the back office, a bridge or a form.

        ``values`` carries plain field values. Only the fields that describe the request
        as received are kept: the state, the identity check and the response are never
        set from outside.

        This method is public, so callable by RPC like ``create``: it trusts its caller
        no more. Only the superuser (the intake route, a bridge, a scheduled job) states
        an origin and an external reference; from anybody else the origin is
        "backoffice" and the reference is ignored. An account could otherwise reserve
        the reference of a submission to come, and the real delivery would be swallowed
        as a duplicate. For the superuser, a second call with the same
        ``external_reference`` in the same company returns the request already opened.
        """
        # The acting account first: the search below is made as superuser.
        self.check_access("create")
        allowed = ("request_type", "partner_id", "requester_name", "requester_email",
                   "requester_capacity", "channel", "description", "received_date",
                   "company_id", "external_reference", "response_lang")
        vals = {key: values[key] for key in allowed if values.get(key)}
        if origin not in dict(self._fields["origin"].selection):
            raise UserError(self.env._("Unknown origin for a request."))
        reference = vals.get("external_reference") if self.env.su else None
        if reference:
            # Within the company of the request only: the same reference elsewhere is
            # another request, and is nobody's to be handed.
            company_id = vals.get("company_id") or self.env.company.id
            existing = self.sudo().search([
                ("external_reference", "=", reference),
                ("company_id", "=", company_id)], limit=1)
            if existing:
                return existing.with_env(self.env)
        vals["origin"] = origin
        return self._create_records([vals])

    @api.model_create_multi
    def create(self, vals_list):
        return self._create_records(vals_list)

    @api.model
    def _create_records(self, vals_list):
        """The one create, behind ``create`` and ``register_request``.

        Both are public and callable by RPC: neither is trusted. Only the superuser
        keeps an origin, an external reference or a state; from anybody else every
        reserved field is reset here.
        """
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            if not self.env.su:
                # The ORM adds the defaults of the context and of `ir.default` to the
                # keys that are ABSENT: each reserved field gets an explicit safe value.
                for name in self._SYSTEM_FIELDS:
                    if name in ("name", "response_deadline", "deadline_basis"):
                        vals.pop(name, None)
                    elif name == "origin":
                        vals[name] = "backoffice"
                    elif self._fields[name].type == "many2many":
                        vals[name] = [(6, 0, [])]
                    else:
                        vals[name] = False
                vals["state"] = "received"
                vals["correction_reason"] = False
            if vals.get("identity_verified"):
                vals["identity_verified_by_id"] = self.env.uid
                vals["identity_verified_on"] = fields.Datetime.now()
            if not vals.get("received_date"):
                # The day of whoever acts; for an account without a timezone, the
                # company's day, not the server's (UTC).
                company = self.env["res.company"].browse(
                    vals.get("company_id") or self.env.company.id)
                vals["received_date"] = self._acting_today(company)
            if not vals.get("name") or vals["name"] == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code(
                    "privacy.rights.request") or "/"
            prepared.append(vals)
        requests = super().create(prepared)
        if not self.env.su:
            # Nobody opens a request on a contact they cannot read. Judged on what was
            # written, so a contact slipped in by a default of the context counts too.
            requests.partner_id.check_access("read")
        for request in requests:
            fill = {}
            if not request.requester_name and request.partner_id:
                fill["requester_name"] = request.partner_id.name
            if not request.requester_email and request.partner_id.email:
                fill["requester_email"] = request.partner_id.email
            if not request.user_id:
                responsible = request._default_responsible()
                if responsible:
                    fill["user_id"] = responsible.id
            if fill:
                # The activity tells the responsible: no second "assigned to you" notice.
                super(PrivacyRightsRequest, request.with_context(
                    mail_auto_subscribe_no_notify=True)).write(fill)
        requests._check_identity_coherent()
        requests._schedule_creation_activity()
        return requests

    # === Guards ========================================================================

    def _changes(self, vals, names):
        """The names of `names` whose value `vals` really changes on one of the records.

        The web client resends fields it did not touch and a merge rewrites what does
        not move: only a real difference counts.
        """
        changed = set()
        for name in names:
            if name not in vals:
                continue
            field = self._fields[name]
            for request in self:
                if field.type in ("many2many", "one2many"):
                    target = request._x2many_target(name, vals[name])
                    moved = target is None or target != set(request[name].ids)
                else:
                    new = field.convert_to_cache(vals[name], request)
                    old = field.convert_to_cache(request[name], request)
                    moved = (new or False) != (old or False)
                if moved:
                    changed.add(name)
                    break
        return changed

    def _x2many_target(self, name, commands):
        """The ids a list of commands leaves in a relation. None: it cannot be told."""
        self.ensure_one()
        ids = set(self[name].ids)
        for command in commands or []:
            if not isinstance(command, (list, tuple)) or not command:
                return None
            if command[0] == 6:
                ids = set(command[2])
            elif command[0] == 5:
                ids = set()
            elif command[0] == 4:
                ids.add(command[1])
            elif command[0] == 3:
                ids.discard(command[1])
            else:
                return None
        return ids

    def _labels(self, names):
        return ", ".join(self._fields[name]._description_string(self.env) for name in names)

    def _required_to_close(self, new_state, vals):
        """What a closing state requires, read on the values the record will have."""
        self.ensure_one()

        def value(name):
            return vals[name] if name in vals else self[name]

        missing = []

        def filled(name):
            # A required text made of blanks says nothing: it is not filled in.
            current = value(name)
            return bool(current.strip()) if isinstance(current, str) else bool(current)

        def need(*names):
            missing.extend(name for name in names if not filled(name))

        if new_state in ("answered", "refused"):
            need("response_date", "response_form")
        if new_state == "refused" or (new_state == "answered" and value("partial_refusal")):
            # s. 34: reasons, provision relied on, remedies and their time limit.
            need("refusal_reason", "refusal_legal_provision", "refusal_recourse")
        if (new_state == "answered" and value("request_type") == "dissemination"
                and not value("partial_refusal")):
            # s. 28.1: the written response attests what was done.
            need("dissemination_action")
        if new_state == "answered" and value("fee_amount") and not value("fee_notified_on"):
            # s. 33: the charge is announced before proceeding.
            need("fee_notified_on")
        if new_state == "cancelled":
            need("cancel_reason")
        return missing

    def _state_label(self, state):
        return dict(self._fields["state"]._description_selection(self.env)).get(state, state)

    def _check_transition(self, new_state, vals):
        self.ensure_one()
        if new_state == self.state:
            return
        if new_state not in self._TRANSITIONS.get(self.state, set()):
            raise UserError(self.env._(
                "A request cannot go from \"%(old)s\" to \"%(new)s\".",
                old=self._state_label(self.state), new=self._state_label(new_state)))
        request_type = vals.get("request_type", self.request_type)
        verified = (vals["identity_verified"] if "identity_verified" in vals
                    else self.identity_verified)
        # s. 30: considered only once the applicant has proved their identity. A complaint
        # is not a request for access or rectification: it may be handled without it. A
        # refusal or a closing never needs it (an identity that cannot be established is
        # itself a reason to refuse).
        identity_needed = new_state == "identity_verified" or (
            new_state in ("in_progress", "answered") and request_type != "complaint")
        if identity_needed and not verified:
            raise UserError(self.env._(
                "The identity of the applicant is not verified: tick the box and say "
                "how it was established before going further (s. 30)."))
        missing = self._required_to_close(new_state, vals)
        if missing:
            raise UserError(self.env._(
                "To close the request as \"%(state)s\", fill in: %(fields)s.",
                state=self._state_label(new_state), fields=self._labels(missing)))
        response_date = fields.Date.to_date(vals.get("response_date", self.response_date))
        received = fields.Date.to_date(vals.get("received_date", self.received_date))
        if (new_state in ("answered", "refused") and response_date and received
                and response_date < received):
            raise UserError(self.env._("The response cannot be dated before the request."))

    def _check_identity_coherent(self):
        """Judged after every create and every write, not only when the state moves."""
        for request in self:
            if request.identity_verified and not request.identity_method:
                raise ValidationError(self.env._(
                    "Say how the identity was verified. No identity document is "
                    "copied or attached: only the method and a note are kept."))
            # s. 30, whatever path led here: a type changed after the fact counts too.
            needs_identity = request.state == "identity_verified" or (
                request.state in ("in_progress", "answered")
                and request.request_type != "complaint")
            if needs_identity and not request.identity_verified:
                raise ValidationError(self.env._(
                    "Request %(ref)s is being processed or answered: unless it is a "
                    "complaint, the identity of the applicant must be verified (s. 30).",
                    ref=request.name))

    @api.constrains("received_date")
    def _check_received_date(self):
        # The day of whoever enters it, not the server's (UTC) plus one. An account
        # without a timezone is judged on the company's day.
        user_today = fields.Date.context_today(self)
        for request in self:
            latest = max(user_today, self._company_today(request.company_id, warn=False))
            if request.received_date and request.received_date > latest:
                raise ValidationError(self.env._(
                    "A request cannot be received in the future."))

    @api.constrains("response_date")
    def _check_response_date(self):
        for request in self:
            if request.response_date and request.response_date > max(
                    fields.Date.context_today(self),
                    self._company_today(request.company_id, warn=False)):
                raise ValidationError(self.env._(
                    "A response cannot be dated in the future."))

    @api.constrains("partner_id", "requester_name")
    def _check_requester(self):
        for request in self:
            if not request.partner_id and not (request.requester_name or "").strip():
                raise ValidationError(self.env._(
                    "Name the applicant, or select the person concerned."))

    @api.constrains("consent_ids", "destruction_request_ids", "partner_id")
    def _check_linked_to_the_person(self):
        """What is linked is the person's own, on an open request as on a closed one."""
        for request in self.sudo():
            person = request.partner_id
            if request.consent_ids.filtered(lambda c, person=person: (
                    not person or c.subject_partner_id != person)):
                raise ValidationError(self.env._(
                    "Request %(ref)s: only the consents of the person concerned can be "
                    "linked to it.", ref=request.name))
            if request.destruction_request_ids.filtered(lambda d, person=person: (
                    not person or d.partner_id != person)):
                raise ValidationError(self.env._(
                    "Request %(ref)s: only the destruction requests of the person "
                    "concerned can be linked to it.", ref=request.name))

    def _check_acting_account(self, vals):
        """What the acting account may not do, whatever its rights on the request."""
        if (vals.get("correction_reason") or "").strip() and not self._acts_as_officer():
            raise AccessError(self.env._(
                "The reason for a correction is written by the privacy officer."))
        if vals.get("partner_id") and self._changes(vals, ("partner_id",)):
            # Nobody links a contact they cannot read.
            self.env["res.partner"].browse(vals["partner_id"]).check_access("read")
        if (vals.get("company_id") and self._changes(vals, ("company_id",))
                and vals["company_id"] not in self.env.user.company_ids.ids):
            raise AccessError(self.env._(
                "A request is moved only to a company you belong to."))

    def _check_person_stays(self, vals):
        """The identity was verified, and the export produced, for ONE person at ONE
        company: neither changes under them."""
        if "partner_id" not in vals and "company_id" not in vals:
            return
        unchecking = "identity_verified" in vals and not vals["identity_verified"]
        for request in self:
            moved = request._changes(vals, ("partner_id", "company_id"))
            if not moved:
                continue
            verified = (vals["identity_verified"] if "identity_verified" in vals
                        else request.identity_verified)
            if "partner_id" in moved and verified:
                raise UserError(self.env._(
                    "The identity was verified for the person now on request %(ref)s: "
                    "withdraw the verification before selecting another person. Once "
                    "the request has moved on, close it and open another.",
                    ref=request.name))
            # Unchecking a verified identity removes the files in the same write.
            if request._own_export_attachments() and not (
                    unchecking and request.identity_verified):
                raise UserError(self.env._(
                    "Export files were produced for the person and the company now on "
                    "request %(ref)s: remove them before changing either.",
                    ref=request.name))

    def _deadline_after(self, vals):
        """The deadline this request will have once `vals` is written.

        The stored one, unless the date of receipt or the type really changes: the
        deadline is recomputed only then, with the internal target as it is set that
        day. A target raised since the request was received does not move a deadline
        that nobody touches.
        """
        self.ensure_one()
        if not self._changes(vals, ("received_date", "request_type")):
            return self.response_deadline
        return self._deadline_of(
            fields.Date.to_date(vals.get("received_date", self.received_date)),
            vals.get("request_type", self.request_type))[0]

    def _time_gained(self, vals):
        """What `vals` gives this request in time, as sentences. Empty: nothing.

        A later date of receipt ; another type once the deadline has passed, or a type
        that moves the deadline later ; a deadline that moves later for any other cause
        (an internal target raised since) ; a response dated on or before a deadline
        that is already missed on the day the request is closed.
        """
        self.ensure_one()
        today = self._acting_today(self.company_id)
        received = fields.Date.to_date(vals.get("received_date", self.received_date))
        request_type = vals.get("request_type", self.request_type)
        old_deadline = self.response_deadline
        new_deadline = self._deadline_after(vals)
        gained = []
        if received and self.received_date and received > self.received_date:
            gained.append(self.env._(
                "date of receipt moved from %(old)s to %(new)s",
                old=self.received_date, new=received))
        if request_type != self.request_type and old_deadline and (
                old_deadline < today or (new_deadline and new_deadline > old_deadline)):
            types = dict(self._fields["request_type"]._description_selection(self.env))
            gained.append(self.env._(
                "type changed from \"%(old)s\" to \"%(new)s\", deadline %(deadline)s",
                old=types.get(self.request_type), new=types.get(request_type),
                deadline=new_deadline))
        if not gained and old_deadline and new_deadline and new_deadline > old_deadline:
            # Whatever the cause. An internal target raised since the request was
            # received would move its deadline at the first correction of its date.
            gained.append(self.env._(
                "deadline moved from %(old)s to %(new)s",
                old=old_deadline, new=new_deadline))
        new_state = vals.get("state")
        if new_state in ("answered", "refused") and new_state != self.state:
            response_date = fields.Date.to_date(
                vals.get("response_date", self.response_date)) or today
            if new_deadline and new_deadline < today and response_date <= new_deadline:
                gained.append(self.env._(
                    "response dated %(date)s, on or before a deadline (%(deadline)s) "
                    "that had passed when the request was closed",
                    date=response_date, deadline=new_deadline))
        return gained

    def _check_time_gained(self, vals):
        """A correction that gives a request more time is the privacy officer's, with a
        reason. Returns, per request concerned: (what is gained, why), for the log."""
        gained = {}
        for request in self:
            what = request._time_gained(vals)
            if not what:
                continue
            if not self._acts_as_officer():
                raise UserError(self.env._(
                    "Only the privacy officer makes this correction to request "
                    "%(ref)s, with a reason, because it gives more time: %(what)s.",
                    ref=request.name, what=" ; ".join(what)))
            reason = (vals.get("correction_reason") or request.correction_reason
                      or "").strip()
            if not reason:
                raise UserError(self.env._(
                    "Say why in \"Reason for the correction\": this gives request "
                    "%(ref)s more time (%(what)s).",
                    ref=request.name, what=" ; ".join(what)))
            gained[request.id] = (request._in_register_language()._time_gained(vals), reason)
        return gained

    def _log_correction(self, what, reason):
        self.ensure_one()
        log = self._in_register_language()
        log._message_log(body=log.env._(
            "Correction made by the privacy officer: %(what)s. Reason: %(reason)s",
            what=" ; ".join(what), reason=reason))

    def write(self, vals):
        vals = dict(vals)
        gained = {}
        if not self.env.su:
            touched = self._changes(vals, self._SYSTEM_FIELDS)
            if touched:
                raise UserError(self.env._(
                    "These fields are written by the system only: %(fields)s.",
                    fields=self._labels(sorted(touched))))
            closed = self.filtered(lambda r: r.state in CLOSED_STATES)
            if closed and closed._changes(vals, self._FROZEN_WHEN_CLOSED):
                raise UserError(self.env._(
                    "Request %(ref)s is closed: what it was answered on can no longer "
                    "be changed. Add a note in the discussion instead.",
                    ref=closed[0].name))
            self._check_acting_account(vals)
        self._check_person_stays(vals)
        new_state = vals.get("state")
        if new_state:
            for request in self:
                request._check_transition(new_state, vals)
        unchecking = "identity_verified" in vals and not vals["identity_verified"]
        if unchecking and self.filtered(
                lambda r: r.identity_verified and r.state != "received"):
            raise UserError(self.env._(
                "The identity check cannot be withdrawn once the request has moved on."))
        if not self.env.su:
            gained = self._check_time_gained(vals)
        unchecked = self.filtered("identity_verified") if unchecking else self.browse()
        closing = self.filtered(
            lambda r: new_state in CLOSED_STATES and r.state != new_state)
        deadlines = {request.id: request.response_deadline for request in self}
        result = True
        if new_state or "identity_verified" in vals or gained:
            for request in self:
                stamps = request._stamps(vals)
                if request.id in gained:
                    # Each correction carries its own reason: it is logged, then emptied.
                    stamps["correction_reason"] = False
                result = super(PrivacyRightsRequest, request).write(dict(vals, **stamps))
        else:
            result = super().write(vals)
        self._check_identity_coherent()
        for request in self.filtered(lambda r: r.id in gained):
            request._log_correction(*gained[request.id])
        unchecked._withdraw_export_files(closing=False)
        if closing:
            closing._close_activities()
            closing._withdraw_export_files(closing=True)
        if "user_id" in vals:
            self._reassign_activities()
        self.filtered(
            lambda r: r.response_deadline != deadlines[r.id])._follow_deadline()
        return result

    def _stamps(self, vals):
        """What the system writes along with a change of state or of identity check."""
        self.ensure_one()
        stamps = {}
        if "identity_verified" in vals:
            if vals["identity_verified"] and not self.identity_verified:
                stamps["identity_verified_by_id"] = self.env.uid
                stamps["identity_verified_on"] = fields.Datetime.now()
            elif not vals["identity_verified"] and self.identity_verified:
                stamps["identity_verified_by_id"] = False
                stamps["identity_verified_on"] = False
        new_state = vals.get("state")
        if new_state in CLOSED_STATES and new_state != self.state:
            # The REAL day of closing, never the date the response bears: the retention
            # of the request is counted from it.
            today = self._acting_today(self.company_id)
            # The deadline the request carried, not one recomputed with today's settings.
            deadline = self._deadline_after(vals)
            stamps["closed_on"] = today
            stamps["closed_late"] = bool(deadline and today > deadline)
            if new_state == "cancelled":
                # Closed without a response: there is no date of response.
                stamps["response_date"] = False
                stamps["answered_late"] = False
            else:
                response_date = fields.Date.to_date(
                    vals.get("response_date", self.response_date)) or today
                stamps["answered_late"] = bool(deadline and response_date > deadline)
            stamps["export_with_response"] = (
                new_state == "answered" and bool(self._own_export_attachments()))
            stamps["correction_reason"] = False
        return stamps

    def _withdraw_export_files(self, closing):
        """Remove the export files, and say so in the discussion. What stays on the
        request: their fingerprints, their date, their author and the summary of what
        they held."""
        for request in self:
            # As superuser: the files of THIS request only, and the removal must not
            # depend on what the acting account may still do once the request is closed.
            files = request._own_export_attachments().sudo()
            if not files:
                continue
            files.unlink()
            log = request._in_register_language()
            if closing:
                body = log.env._(
                    "Export files removed at closing. Their fingerprints, date, author "
                    "and summary are kept.")
            else:
                body = log.env._(
                    "Identity check withdrawn: the export files were removed. Their "
                    "fingerprints, date, author and summary are kept.")
            log._message_log(body=body)

    @api.model
    def _retention_days(self):
        return max(RETENTION_FLOOR_DAYS, self._int_param(
            "privacy_consent.rights_request_retention_days", RETENTION_DEFAULT_DAYS, 0))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_when_old(self):
        """The request is the proof of what was answered and when: it is kept.

        Refused for everyone, superuser included: nothing in the system has a reason to
        delete an open request or a recent one.
        """
        days = self._retention_days()
        today = fields.Date.today()
        for request in self:
            if request.state in OPEN_STATES:
                raise UserError(self.env._(
                    "Request %(ref)s is still open: it is answered, refused or closed, "
                    "never deleted.", ref=request.name))
            if not request.closed_on or request.closed_on + timedelta(days=days) > today:
                raise UserError(self.env._(
                    "Request %(ref)s is kept as proof for %(days)s days after it was "
                    "closed: it cannot be deleted yet.", ref=request.name, days=days))

    # === Buttons =======================================================================

    def action_verify_identity(self):
        for request in self:
            request.write({"identity_verified": True, "state": "identity_verified"})
        return True

    def action_start(self):
        self.write({"state": "in_progress"})
        return True

    def _close_as(self, state):
        for request in self:
            vals = {"state": state}
            if not request.response_date:
                vals["response_date"] = request._acting_today(request.company_id)
            request.write(vals)
        return True

    def action_answer(self):
        return self._close_as("answered")

    def action_refuse(self):
        return self._close_as("refused")

    def action_cancel(self):
        self.write({"state": "cancelled"})
        return True

    def action_print_response(self):
        self.ensure_one()
        self._response_document_record()
        return self.env.ref(
            "privacy_consent.action_report_rights_response").report_action(self)

    def _response_document_record(self):
        """The record the response document is rendered from: refused to an account
        that cannot read the request or the contact it names."""
        self.ensure_one()
        self.check_access("read")
        self.partner_id.check_access("read")
        return self

    # --- Response document -------------------------------------------------------------

    def _response_language(self):
        """The language of the response: chosen on the request, else the person's, else
        the company's. Always an installed language."""
        self.ensure_one()
        installed = {code for code, _name in self.env["res.lang"].get_installed()}
        candidates = (self.response_lang, self.partner_id.lang,
                      self.company_id.sudo().partner_id.lang, self.env.lang)
        for lang in candidates:
            if lang and lang in installed:
                return lang
        return "en_US"

    @api.model
    def _response_wording_is_validated(self):
        """The wording of the document is a proposal until the privacy officer says so."""
        value = self.env["ir.config_parameter"].sudo().get_param(
            "privacy_consent.rights_response_wording_validated")
        return str(value or "").strip().lower() in ("1", "true")

    def _response_print_date(self):
        self.ensure_one()
        return self.response_date or self._acting_today(self.company_id)

    def _selection_label(self, name):
        self.ensure_one()
        return dict(self._fields[name]._description_selection(self.env)).get(self[name], "")

    def _consent_status_label(self, consent):
        return dict(consent._fields["status"]._description_selection(self.env)).get(
            consent.status, "")

    def action_view_person_consents(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Consents of the person"),
            "res_model": "privacy.consent",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("subject_partner_id", "=", self.partner_id.id)],
            "context": {"active_test": False},
        }

    def action_create_destruction_request(self):
        """Open the destruction request of the family for this person, and link it."""
        self.ensure_one()
        if not self.partner_id:
            raise UserError(self.env._("Select the person concerned first."))
        if not self.identity_verified:
            raise UserError(self.env._(
                "The identity of the applicant is not verified: nothing is destroyed "
                "on the strength of an unverified request."))
        destruction = self.env[
            "privacy.destruction.request"].create_partner_destruction_request(
            self.partner_id.id, reason=self.env._("Request %(ref)s", ref=self.name))
        self.write({"destruction_request_ids": [(4, destruction.id)]})
        return {
            "type": "ir.actions.act_window",
            "res_model": "privacy.destruction.request",
            "res_id": destruction.id,
            "views": [[False, "form"]],
        }

    def action_open_privacy_lookup(self):
        """Odoo's lookup wizard, prefilled. It matches by NAME as well as by address,
        so it also lists namesakes: an aid to search, never the source of an export."""
        self.ensure_one()
        if "privacy.lookup.wizard" not in self.env:
            raise UserError(self.env._("The lookup tool is not installed."))
        return {
            "type": "ir.actions.act_window",
            "res_model": "privacy.lookup.wizard",
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_name": self.partner_id.name or self.requester_name or "",
                "default_email": self.partner_id.email or self.requester_email or "",
            },
        }

    # === Activities ====================================================================

    def _own_activities(self, kind=None):
        """The open activities this model scheduled: all of them, or those of one kind."""
        type_ids = [
            activity_type.id for activity_type in (
                self.env.ref(xmlid, raise_if_not_found=False)
                for name, xmlid in ACTIVITY_TYPES.items() if kind in (None, name))
            if activity_type]
        if not type_ids or not self.ids:
            return self.env["mail.activity"].sudo()
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", self._name), ("res_id", "in", self.ids),
            ("activity_type_id", "in", type_ids)])

    def _close_activities(self):
        # Removed, not "done": nobody did them, the request was closed.
        self._own_activities().unlink()

    def _reassign_activities(self):
        for request in self:
            responsible = request.user_id
            if responsible and request.state in OPEN_STATES:
                request._own_activities().filtered(
                    lambda a, responsible=responsible: a.user_id != responsible).write(
                    {"user_id": responsible.id})

    def _follow_deadline(self):
        """The deadline moved: the open activities say the new date, and none is added.

        A reminder or an overdue notice that the new date makes untrue is withdrawn, and
        its mark with it: the daily pass gives it again when it becomes true.
        """
        lead = self._int_param("privacy_consent.rights_reminder_days", 7, 0)
        for request in self.filtered(
                lambda r: r.state in OPEN_STATES and r.response_deadline):
            request = request._in_register_language()
            deadline = request.response_deadline
            today = request._today_of(request.user_id)
            still_true = {
                "answer": True,
                "reminder": 0 <= (deadline - today).days <= lead,
                "overdue": deadline < today,
            }
            marks = {}
            for kind, mark in (("answer", None), ("reminder", "reminder_for"),
                               ("overdue", "overdue_notified_for")):
                activities = request._own_activities(kind)
                kept = bool(activities) and still_true[kind]
                if kept:
                    summary, note = request._activity_wording(kind)
                    activities.write({"summary": summary, "note": note,
                                      "date_deadline": max(today, deadline)})
                else:
                    activities.unlink()
                if mark:
                    marks[mark] = deadline if kept else False
            super(PrivacyRightsRequest, request).write(marks)

    @api.model
    def cron_rights_deadlines(self):
        """Daily: put someone in charge, remind before the deadline, flag what is overdue.

        Internal activities only. Each reminder is given once per deadline, and is not
        remembered when nobody could receive it: it comes once someone can. Each request
        is served on its own: one that fails is logged, the others are still served.
        """
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_rights_deadlines()
        lead = self._int_param("privacy_consent.rights_reminder_days", 7, 0)
        for request in self.search([("state", "in", OPEN_STATES)]):
            try:
                with self.env.cr.savepoint():
                    request._deadline_pass(lead)
            except Exception:
                _logger.exception(
                    "privacy.rights.request %s: the daily pass failed on this request, "
                    "the others are still served", request.id)
        return True

    def _deadline_pass(self, lead):
        """The daily pass, for one request."""
        self.ensure_one()
        if not self._user_can_be_responsible(self.user_id):
            user = self._default_responsible()
            if not user:
                _logger.warning(
                    "privacy.rights.request %s has nobody in charge: name a privacy "
                    "officer on company %s", self.id, self.company_id.id)
                return
            super(PrivacyRightsRequest, self.with_context(
                mail_auto_subscribe_no_notify=True)).write({"user_id": user.id})
            self._reassign_activities()
            if not self._own_activities():
                self._schedule_creation_activity()
        deadline = self.response_deadline
        today = self._today_of(self.user_id)
        if deadline < today:
            if (self.overdue_notified_for != deadline
                    and self._schedule_for_responsible("overdue", today)):
                # The reminder is overtaken: one notice says where the request stands.
                self._own_activities("reminder").unlink()
                super(PrivacyRightsRequest, self).write({"overdue_notified_for": deadline})
        elif (deadline - today).days <= lead:
            if (self.reminder_for != deadline
                    and self._schedule_for_responsible("reminder", deadline)):
                super(PrivacyRightsRequest, self).write({"reminder_for": deadline})

    # === Export (s. 27, 3rd para.) =====================================================

    # Named fields only, and no free text: a note typed by the team may describe
    # somebody else.
    _EXPORT_PERSON_FIELDS = (
        "name", "email", "phone", "mobile", "street", "street2", "city", "zip",
        "lang", "function", "website",
    )
    _EXPORT_CONSENT_FIELDS = (
        "status", "requested_at", "granted_at", "refused_at", "withdrawn_at",
        "expires_at", "collection_method", "is_minor", "active",
    )
    _EXPORT_PREFERENCE_FIELDS = (
        "allow_service_email", "allow_marketing_email", "allow_phone", "allow_sms",
        "do_not_contact", "preferred_language", "preferred_contact_time",
        "opt_out_reason", "opt_out_date",
    )
    # The session of the person: kept only when the person acted themselves.
    _EXPORT_OWN_SESSION_ACCESS = ("portal_authenticated", "portal_public", "email_link")

    @api.model
    def _export_scalar(self, value):
        if value is False or value is None:
            return None
        if isinstance(value, (bool, int, float, str)):
            return value
        if hasattr(value, "isoformat"):
            return value.isoformat()
        raise ValidationError(self.env._(
            "Export: a value is not a plain scalar (%(kind)s).", kind=type(value).__name__))

    def _export_row(self, record, names):
        return {name: self._export_scalar(record[name])
                for name in names if name in record._fields}

    def _rights_export_sections(self, partner):
        """Hook for bridges: what ELSE the system holds that was collected from `partner`.

        Override, call ``super()``, add a key of your own:
        ``{"my_bridge": [{"field": value, ...}, ...]}``. Checked on return: flat rows of
        plain scalars, a section name that is not one of the register's. What cannot be
        checked is yours to keep: select by ``partner.id`` exactly, never by name, by
        address or by the commercial entity, and never return a field that describes
        somebody else. The call is made as superuser, so that a record rule of the
        acting account cannot silently shorten the copy: scope the search to
        ``self.company_id`` yourself.
        """
        self.ensure_one()
        return {}

    def _export_payload(self):
        """Everything the register holds on the person concerned, and on nobody else."""
        self.ensure_one()
        sudo = self.sudo()
        partner = sudo.partner_id
        companies = [self.company_id.id, False]

        person = self._export_row(partner, self._EXPORT_PERSON_FIELDS)
        person["state"] = partner.state_id.name or None
        person["country"] = partner.country_id.name or None
        # Named only when it is a company: a parent contact that is a person (a relative,
        # a household) is somebody else.
        person["organization"] = (
            partner.parent_id.name
            if partner.parent_id.is_company and not partner.is_company else None)

        # Exactly this contact as SUBJECT. A consent the person gave for someone else
        # (a child) describes that other person and stays out. Archived ones are held too.
        consents = sudo.env["privacy.consent"].with_context(active_test=False).search(
            [("subject_partner_id", "=", partner.id), ("company_id", "in", companies)],
            order="id")
        consent_rows, evidence_rows = [], []
        for consent in consents:
            by_someone_else = bool(consent.given_by_partner_ids - partner)
            row = {
                "reference": consent.id,
                "purpose": consent.purpose_id.name or None,
                "notice": consent.notice_id.name or None,
                "notice_version": consent.notice_version_id.display_name or None,
            }
            row.update(self._export_row(consent, self._EXPORT_CONSENT_FIELDS))
            row["given_by_a_representative"] = by_someone_else
            consent_rows.append(row)
            for evidence in consent.evidence_ids.sorted("id"):
                # A minor does not consent alone: the session was a parent's or a
                # guardian's, even when none is recorded on the consent.
                own_session = (not by_someone_else and not consent.is_minor
                               and evidence.access_type in self._EXPORT_OWN_SESSION_ACCESS)
                evidence_rows.append({
                    "reference": evidence.id,
                    "consent": consent.id,
                    "type": evidence.evidence_type or None,
                    "action": evidence.consent_action or None,
                    "access": evidence.access_type or None,
                    "collected_at": self._export_scalar(evidence.collected_at),
                    "has_file": bool(evidence.attachment_filename),
                    # Never the session identifier, the referrer (it carries the access
                    # token), the snapshot, the hash or the signature. The address and
                    # the browser only when the session was the person's own.
                    "ip_address": (evidence.ip_address or None) if own_session else None,
                    "user_agent": (evidence.user_agent or None) if own_session else None,
                })
        preferences = sudo.env["privacy.contact.preference"].with_context(
            active_test=False).search(
            [("partner_id", "=", partner.id), ("company_id", "in", companies)], order="id")
        payload = {
            "format": "privacy_consent.rights_export",
            "version": 1,
            "generated_at": fields.Datetime.now().isoformat() + "Z",
            "organization": self.company_id.name,
            "request": {
                "reference": self.name,
                "type": self.request_type,
                "received_on": self._export_scalar(self.received_date),
            },
            "person": person,
            "consents": consent_rows,
            "evidence": evidence_rows,
            "preferences": [self._export_row(preference, self._EXPORT_PREFERENCE_FIELDS)
                            for preference in preferences],
        }
        extra = sudo._rights_export_sections(partner) or {}
        for key, rows in extra.items():
            if not isinstance(key, str) or not key or key in payload:
                raise ValidationError(self.env._(
                    "Export: a bridge returned an invalid or reserved section name."))
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValidationError(self.env._(
                    "Export: section \"%(key)s\" is not a list of rows.", key=key))
            payload[key] = [
                {str(name): self._export_scalar(value) for name, value in row.items()}
                for row in rows]
        return payload

    @api.model
    def _csv_cell(self, value):
        """A cell that a spreadsheet will not run as a formula.

        A leading apostrophe makes a spreadsheet read the cell as text. It is given to
        any cell whose first visible character is `=`, `@`, `+` or `-`, or that starts
        with a tab or a carriage return. One exception, so that a telephone number stays
        readable: a cell made of a sign followed by digits, spaces, dots, parentheses
        and hyphens only is left as typed. It holds no letter, so no function, no DDE
        call and no link can be formed from it; the worst a spreadsheet does is to
        reformat it as a number. The JSON twin always holds the exact value.
        """
        text = "" if value is None else str(value)
        risky = text[:1] in ("\t", "\r") or text.lstrip(" \t\r\n")[:1] in (
            "=", "+", "-", "@")
        if risky and not _CSV_SIGNED_NUMBER.fullmatch(text.strip()):
            return "'" + text
        return text

    def _export_files(self, payload):
        """(name, mimetype, bytes) of the JSON file and of its flat CSV twin."""
        self.ensure_one()
        stem = "export-%s" % (self.name or str(self.id)).replace("/", "-")
        as_json = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        buffer = io.StringIO()
        writer = csv.writer(buffer, quoting=csv.QUOTE_ALL)
        writer.writerow(["section", "record", "field", "value"])
        for section, content in payload.items():
            if isinstance(content, dict):
                content = [content]
            # Every column: a bridge chooses its section and field names, and its
            # references.
            if not isinstance(content, list):
                writer.writerow([self._csv_cell(cell) for cell in (
                    "export", "", section, content)])
                continue
            for index, row in enumerate(content, start=1):
                for name, value in row.items():
                    writer.writerow([self._csv_cell(cell) for cell in (
                        section, row.get("reference", index), name, value)])
        return [
            (stem + ".json", "application/json", as_json),
            (stem + ".csv", "text/csv", buffer.getvalue().encode("utf-8-sig")),
        ]

    @api.model
    def _export_summary(self, payload):
        """Sections of an export and the number of records in each. No content."""
        lines = []
        for section, content in payload.items():
            if section == "request" or not isinstance(content, (list, dict)):
                continue
            if isinstance(content, dict):
                filled = sum(1 for value in content.values() if value is not None)
                lines.append("%s: 1 (%s fields)" % (section, filled))
            else:
                lines.append("%s: %s" % (section, len(content)))
        return "\n".join(lines)

    def _own_export_attachments(self):
        """The export files of THIS request, whatever the relation was made to hold."""
        self.ensure_one()
        return self.export_attachment_ids.filtered(
            lambda a: a.res_model == self._name and a.res_id == self.id)

    def action_generate_export(self):
        """Produce the copy. A file is produced: sending it stays a human gesture."""
        self.ensure_one()
        # The acting account first, before anything is read as superuser: it may write
        # the request, and it may read the contact the copy is made from.
        self.check_access("write")
        self.partner_id.check_access("read")
        if self.state not in OPEN_STATES:
            raise UserError(self.env._(
                "The request is closed: no new export is produced."))
        if not self.partner_id:
            raise UserError(self.env._(
                "Select the person concerned: the export is built from one contact, "
                "never from a name or an address."))
        if not self.identity_verified:
            raise UserError(self.env._(
                "The identity of the applicant is not verified: no copy is produced "
                "before it is (s. 30)."))
        payload = self._export_payload()
        files = self._export_files(payload)
        self._own_export_attachments().unlink()
        attachments = self.env["ir.attachment"].create([{
            "name": name, "mimetype": mimetype, "raw": content,
            "res_model": self._name, "res_id": self.id,
        } for name, mimetype, content in files])
        digest = "\n".join(
            "%s  %s" % (hashlib.sha256(content).hexdigest(), name)
            for name, _mimetype, content in files)
        super(PrivacyRightsRequest, self).write({
            "export_attachment_ids": [(6, 0, attachments.ids)],
            "export_generated_on": fields.Datetime.now(),
            "export_generated_by_id": self.env.uid,
            "export_digest": digest,
            "export_summary": self._export_summary(payload),
        })
        log = self._in_register_language()
        log._message_log(body=log.env._(
            "Export produced: %(consents)s consent(s), %(evidence)s evidence record(s), "
            "%(preferences)s preference record(s). Nothing was sent.",
            consents=len(payload["consents"]), evidence=len(payload["evidence"]),
            preferences=len(payload["preferences"])))
        return True

    def action_remove_export_files(self):
        """Remove the files once communicated, or produced by mistake. Their
        fingerprints, date, author and summary stay."""
        self.ensure_one()
        self.check_access("write")
        self._own_export_attachments().unlink()
        log = self._in_register_language()
        log._message_log(body=log.env._(
            "Export files removed. Their fingerprints, date, author and summary are "
            "kept."))
        return True

    # Models that point to a contact for plumbing, not because they hold something on it.
    _INVENTORY_SKIP = (
        "res.partner", "res.users", "mail.followers", "mail.notification",
        "discuss.channel.member", "mail.message", "mail.activity", "bus.presence",
        "privacy.rights.request",
    )

    def action_holdings_inventory(self):
        """Count, model by model, what points to exactly this contact.

        Odoo's `privacy_lookup` answers a similar question by NAME, which also catches
        namesakes. This one follows the contact's identifier only, and returns counts,
        never content: it tells the officer where to look to answer beyond the register.
        Counted in SQL on the stored columns, across every company and archived rows
        included: a count made through the ORM would be cut by the record rules of the
        acting account, and would say "nothing" where there is something.
        """
        self.ensure_one()
        self.check_access("write")
        if not (self.env.su or self.env.user.has_group(
                "privacy_consent.group_privacy_manager")):
            raise AccessError(self.env._(
                "The inventory counts records across the whole system: it requires "
                "the Privacy Manager role."))
        if self.state not in OPEN_STATES:
            raise UserError(self.env._(
                "The request is closed: its inventory is no longer redone."))
        if not self.partner_id:
            raise UserError(self.env._("Select the person concerned first."))
        partner_id = self.partner_id.id
        self.env.flush_all()
        lines = []
        for model_name in sorted(self.env.registry.models):
            model = self.env[model_name]
            if (model_name in self._INVENTORY_SKIP or model._abstract or model._transient
                    or not model._auto):
                continue
            names = [name for name, field in model._fields.items()
                     if field.type == "many2one" and field.comodel_name == "res.partner"
                     and field.store and field.column_type and not field.company_dependent]
            if not names:
                continue
            self.env.cr.execute(SQL(
                "SELECT count(*) FROM %s WHERE %s", SQL.identifier(model._table),
                SQL(" OR ").join(SQL("%s = %s", SQL.identifier(name), partner_id)
                                 for name in names)))
            total = self.env.cr.fetchone()[0]
            if total:
                label = self.env["ir.model"]._get(model_name).name or model._description
                lines.append("%s (%s) : %s" % (label, model_name, total))
        super(PrivacyRightsRequest, self).write({
            "holdings_inventory": "\n".join(lines) or self.env._("Nothing found.")})
        return True
