import logging
import uuid
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import format_datetime

_logger = logging.getLogger(__name__)

# Les états depuis lesquels le lien reçu par la personne peut encore produire
# un consentement (écran de reconsentement du portail).
#
# ⚠ `refused` en est EXCLU — décision de gouvernance du 2026-08-03 : « un consentement refusé doit annuler le lien d'origine ;
# impossible de le transformer en accordé, il faut renvoyer une nouvelle
# demande ». Un refus est une réponse, pas un brouillon : le lien qui l'a
# recueilli est consommé. Rouvrir la porte se fait par une NOUVELLE demande,
# avec son propre identifiant et son propre jeton, émise par l'organisation
# (`action_new_request_after_refusal`) — de sorte que le refus garde son
# enregistrement, sa date et sa preuve, et qu'on ne perde jamais la trace de
# ce qui a été refusé, ni QUAND.
#
# `withdrawn` y reste : le retrait est un droit exercé sur un consentement
# déjà accordé, et son retour en arrière passe par l'écran de reconsentement.
PORTAL_RENEWABLE_STATES = ("granted", "expired", "withdrawn")

#: States in which the person has answered, or the answer has run its course.
DECIDED_STATES = ("granted", "refused", "withdrawn", "expired")

#: Facts of a consent that no longer change once it is decided: who, what, under which
#: text, how and when. Any Privacy user could rewrite them.
FROZEN_ONCE_DECIDED = (
    "subject_partner_id", "given_by_partner_ids", "is_minor", "purpose_id", "notice_id",
    "notice_version_id", "collection_method", "consent_form", "informed_at",
    "requested_at", "granted_at", "refused_at", "withdrawn_at", "expires_at",
    "company_id",
)

#: What a withdrawal fixes on top of the rest: the reason, often the person's own words.
FROZEN_ONCE_WITHDRAWN = ("withdrawal_reason",)

#: The public link of a consent: its token and its term. Written by the system only (the
#: creation, a send, a new link): whoever could set them would choose the address of a
#: public page that answers in the person's place.
SYSTEM_ONLY_FIELDS = ("access_token", "access_token_expires_at")

#: An entry voided for error says when, by whom and why. Written by the "Void for error"
#: action only, as the system: never by hand, and never taken back.
VOID_FIELDS = ("voided_at", "voided_by_id", "void_reason")

#: Status changes a user may make by hand. Every other change belongs to the person
#: (portal link, signature) or to the scheduled jobs, which all run as the system.
#: An expired, withdrawn or refused consent never comes back: the sanctioned paths are
#: a renewal or a new request, which create a NEW consent and keep the old one as it was.
USER_TRANSITIONS = {
    "draft": ("pending", "granted", "refused"),
    "pending": ("draft", "granted", "refused"),
    "granted": ("withdrawn",),
    "refused": (),
    "withdrawn": (),
    "expired": (),
}

#: Durée de vie d'un lien public par jeton. Au-delà,
#: le lien mène à une page qui offre d'en recevoir un neuf par courriel.
ACCESS_TOKEN_VALIDITY_DAYS = 90


class PrivacyConsent(models.Model):
    _name = "privacy.consent"
    _description = "Consent record"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "create_date desc"
    _rec_name = "display_name"

    # Subject and Given By
    subject_partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Person concerned",
        required=True,
        index=True,
        tracking=True,
        help="The person whose consent is being tracked",
    )
    given_by_partner_ids = fields.Many2many(
        comodel_name="res.partner",
        relation="privacy_consent_given_by_rel",
        column1="consent_id",
        column2="partner_id",
        string="Given by",
        tracking=True,
        help="For minors: the persons having parental authority or tutors "
             "authorized to act on behalf of the person concerned",
    )
    is_minor = fields.Boolean(
        string="Is a minor",
        help="Check if the person concerned is under 14 years of age "
             "(special Law 25 rules)",
    )

    # Consent Details
    notice_id = fields.Many2one(
        comodel_name="privacy.notice",
        string="Consent template",
        index=True,
        tracking=True,
    )
    # A purpose that consents refer to is not deleted: the default, "set
    # null", emptied a frozen fact of every consent recorded for it. It is archived.
    purpose_id = fields.Many2one(
        comodel_name="privacy.purpose",
        string="Purpose",
        index=True,
        tracking=True,
        ondelete="restrict",
    )
    notice_version_id = fields.Many2one(
        comodel_name="privacy.notice.version",
        string="Template version",
        tracking=True,
        domain="[('notice_id', '=', notice_id)]",
        help="The exact template version displayed at the time of consent",
    )

    # Status Workflow
    # A copy is a new DRAFT: neither the answer nor its dates are carried
    # over (`copy=False` on the status, the dates and the reason of a withdrawal). The
    # renewal paths name what they set.
    status = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("pending", "Pending"),
            ("granted", "Granted"),
            ("refused", "Refused"),
            ("withdrawn", "Withdrawn"),
            ("expired", "Expired"),
        ],
        string="Status",
        default="draft",
        required=True,
        tracking=True,
        index=True,
        copy=False,
    )

    # Timestamps
    requested_at = fields.Datetime(
        string="Requested on",
        copy=False,
        help="Date the consent request was sent",
    )
    granted_at = fields.Datetime(
        string="Granted on",
        tracking=True,
        copy=False,
    )
    refused_at = fields.Datetime(
        string="Refused on",
        tracking=True,
        copy=False,
    )
    withdrawn_at = fields.Datetime(
        string="Withdrawn on",
        tracking=True,
        copy=False,
    )
    expires_at = fields.Datetime(
        string="Expires on",
        tracking=True,
        copy=False,
    )

    # Collection Method
    collection_method = fields.Selection(
        selection=[
            ("portal", "Portal"),
            ("email", "Email"),
            ("signature", "Digital signature"),
            ("verbal", "Verbal"),
            ("written", "Written form"),
            ("import", "Imported"),
            ("notice", "Information notice"),
        ],
        string="Collection method",
        default="email",
    )
    # Form of the consent (Act respecting the protection of personal information in the
    # private sector, s. 8.3, 12 and 13). Express: the person made a positive
    # gesture (a box ticked, a signature, a click, words noted by staff). Implied: the
    # person was told what s. 8 requires and went ahead without refusing. Left empty when
    # nobody can tell (an import, or a consent granted before this field existed): the
    # form is never filled in after the fact.
    consent_form = fields.Selection(
        selection=[
            ("express", "Express"),
            ("implied", "Implied"),
        ],
        string="Form of consent",
        tracking=True,
        copy=False,
        help="Express: the person made a positive gesture (a box ticked, a signature, a "
             "click). Implied: the person was informed and went ahead without refusing. "
             "Empty when the form was not recorded.",
    )
    informed_at = fields.Datetime(
        string="Informed on",
        copy=False,
        help="When the person received the information that comes before the consent "
             "(purposes, means, rights). For an implied consent, this is the notice the "
             "consent is deduced from.",
    )

    # Context Links
    project_id = fields.Many2one(
        comodel_name="project.project",
        string="Project",
        index=True,
        help="Project this consent is specifically linked to",
    )
    context_ref = fields.Reference(
        selection="_selection_context_ref",
        string="Context reference",
        help="Optional link to a related record (project, contact)",
    )

    # Computed: notice body for email templates (avoids complex Jinja in HTML)
    email_notice_body = fields.Html(
        compute="_compute_email_notice_body",
        string="Notice body (email)",
        sanitize=False,
    )

    # Additional Fields
    # Staff notes. A portal account reads its own consents (access rule): these notes
    # are not meant for the person, so the field is kept to internal users.
    notes = fields.Text(string="Notes", groups="base.group_user")
    withdrawal_reason = fields.Text(
        string="Withdrawal reason",
        copy=False,
        help="Reason given when the consent was withdrawn",
    )

    # Public Access Token (for email links without login)
    # Kept to internal users: a portal account reads its own consents, and
    # the token is what lets anyone answer WITHOUT signing in. A minor signed in to the
    # portal read it by RPC, then answered alone through the public link. The portal
    # routes read it as the system.
    access_token = fields.Char(
        string="Access token",
        copy=False,
        readonly=True,
        index=True,
        groups="base.group_user",
        help="Unique token for public access to this consent request",
    )
    access_token_expires_at = fields.Datetime(
        string="Public link expiry",
        copy=False,
        readonly=True,
        groups="base.group_user",
        help="After this date, the link received by email no longer opens "
             "the consent: it offers to send a new one.",
    )

    # Evidence
    evidence_ids = fields.One2many(
        comodel_name="privacy.consent.evidence",
        inverse_name="consent_id",
        string="Evidence",
    )
    evidence_count = fields.Integer(
        compute="_compute_evidence_count",
        string="Evidence count",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        required=True,
    )
    # Archiving a consent is written to its history.
    active = fields.Boolean(default=True, tracking=True)

    # Voided for error. Archiving a refusal no longer lifts it, so an entry that
    # is FALSE (a refusal recorded on the wrong contact, a forged entry, a test) needs an
    # honest way out: it is voided, with a reason. The entry is neither deleted nor
    # changed (status, dates and proofs stay as they were); it says who voided it, when
    # and why, and it no longer counts as the person's word
    # (`_privacy_latest_decisions`). A voided entry stays voided: the right answer is a
    # new entry.
    voided_at = fields.Datetime(
        string="Voided on", readonly=True, copy=False, tracking=True)
    voided_by_id = fields.Many2one(
        comodel_name="res.users", string="Voided by", readonly=True, copy=False,
        tracking=True)
    void_reason = fields.Text(
        string="Reason for voiding", readonly=True, copy=False, tracking=True)
    void_summary = fields.Char(
        string="Voided for error", compute="_compute_void_summary")

    # DocuSeal Integration
    docuseal_submission_id = fields.Char(
        string="DocuSeal submission ID",
        readonly=True,
        copy=False,
        help="Submission ID in DocuSeal",
    )
    docuseal_status = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("pending", "Awaiting signature"),
            ("completed", "Completed"),
            ("declined", "Refused"),
            ("expired", "Expired"),
        ],
        string="DocuSeal status",
        readonly=True,
        copy=False,
    )
    docuseal_sent_at = fields.Datetime(
        string="Sent to DocuSeal on",
        readonly=True,
        copy=False,
    )
    docuseal_completed_at = fields.Datetime(
        string="Completed in DocuSeal on",
        readonly=True,
        copy=False,
    )

    # LibreSign Integration
    libresign_file_uuid = fields.Char(
        string="LibreSign file UUID",
        readonly=True,
        copy=False,
        help="File UUID in LibreSign",
    )
    libresign_status = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("pending", "Awaiting signature"),
            ("completed", "Completed"),
            ("declined", "Refused"),
            ("expired", "Expired"),
        ],
        string="LibreSign status",
        readonly=True,
        tracking=True,
        copy=False,
    )
    libresign_sent_at = fields.Datetime(
        string="Sent to LibreSign on",
        readonly=True,
        copy=False,
    )
    libresign_completed_at = fields.Datetime(
        string="Completed in LibreSign on",
        readonly=True,
        copy=False,
    )

    # Email Sequence Tracking
    last_reminder_sent_at = fields.Datetime(
        string="Last reminder sent",
        readonly=True,
        copy=False,
    )
    reminder_count = fields.Integer(
        string="Reminder count",
        default=0,
        readonly=True,
        copy=False,
    )

    # Renewal tracking
    renewed_from_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Renewed from",
        readonly=True,
        copy=False,
        help="The previous consent from which this one was renewed",
    )
    renewed_to_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Renewed to",
        readonly=True,
        copy=False,
        help="The new consent created at renewal",
    )

    # Expiry warning: the 30-day warning is given ONCE per expiry date. Without this
    # memory, a completed to-do came back the next morning, every morning until expiry.
    expiry_warning_for = fields.Datetime(
        string="Expiry warning issued for",
        readonly=True,
        copy=False,
        help="Expiry date for which the 30-day warning was already issued. "
             "The warning is not repeated for that date.",
    )

    # -------------------------------------------------------------------------
    # CRUD Methods
    # -------------------------------------------------------------------------

    def _message_track(self, fields_iter, initial_values_dict):
        """Le suivi (« Accordé → Expiré ») s'écrit dans la langue de la maison.

        Le libellé d'une valeur suivie est FIGÉ au chatter dans la langue de l'environnement
        qui écrit. Un travail planifié (contexte sans langue) ou une page publique (langue du
        navigateur) l'auraient figé en anglais, la source depuis la bascule.
        """
        langue = self.env["privacy.destruction.register"].sudo()._langue_du_registre()
        if self.env.lang != langue:
            return super(PrivacyConsent, self.with_context(lang=langue))._message_track(
                fields_iter, initial_values_dict)
        return super()._message_track(fields_iter, initial_values_dict)

    @api.model_create_multi
    def create(self, vals_list):
        """Generate access token and auto-fill notice_id / purpose_id / guardian."""
        for vals in vals_list:
            if not self.env.su:
                # The public link is the system's (`SYSTEM_ONLY_FIELDS`): a user does not
                # choose it at creation either.
                for name in SYSTEM_ONLY_FIELDS:
                    vals.pop(name, None)
                # Nor is an entry born voided. An explicit value, not a `pop`: a default
                # from the context (`default_voided_at`) or from `ir.default` would
                # otherwise fill the gap inside `super().create()`.
                for name in VOID_FIELDS:
                    vals[name] = False
            if not vals.get('access_token'):
                vals['access_token'] = self._generate_access_token()
            vals.setdefault('access_token_expires_at', self._access_token_deadline())
            # Auto-fill minor / guardian from partner
            if vals.get('subject_partner_id'):
                partner = self.env['res.partner'].browse(vals['subject_partner_id'])
                if partner.is_minor_child:
                    vals.setdefault('is_minor', True)
                    if partner.legal_guardian_ids and not vals.get('given_by_partner_ids'):
                        vals['given_by_partner_ids'] = [(6, 0, partner.legal_guardian_ids.ids)]
            # Auto-fill from notice_id
            if vals.get('notice_id'):
                notice = self.env['privacy.notice'].browse(vals['notice_id'])
                if not vals.get('purpose_id') and notice.purpose_id:
                    vals['purpose_id'] = notice.purpose_id.id
                if not vals.get('notice_version_id') and notice.current_version_id:
                    vals['notice_version_id'] = notice.current_version_id.id
            # Fallback: auto-fill from notice_version_id
            elif vals.get('notice_version_id'):
                version = self.env['privacy.notice.version'].browse(vals['notice_version_id'])
                if not vals.get('notice_id') and version.notice_id:
                    vals['notice_id'] = version.notice_id.id
                if not vals.get('purpose_id') and version.notice_id.purpose_id:
                    vals['purpose_id'] = version.notice_id.purpose_id.id
            # Expiry at grant: a consent BORN granted (a booking checkbox, a bridge)
            # never went through action_grant and stayed without a term. A caller that names
            # `expires_at`, even empty, has decided: its value is kept.
            # Form at grant: a consent born granted says how it was given. Every
            # path that grants today is a positive gesture, so the default is "express";
            # an implied consent names itself (`_privacy_grant_implied`), and an import
            # stays empty because nobody knows.
            if (vals.get('status') == 'granted' and 'consent_form' not in vals
                    and vals.get('collection_method') != 'import'):
                vals['consent_form'] = 'express'
            if (vals.get('status') == 'granted' and 'expires_at' not in vals
                    and vals.get('purpose_id')):
                expiry = self._expiry_for_purpose(
                    self.env['privacy.purpose'].sudo().browse(vals['purpose_id']),
                    since=fields.Datetime.to_datetime(vals.get('granted_at')))
                if expiry:
                    vals['expires_at'] = expiry
        consents = super().create(vals_list)
        if not self.env.su:
            consents._privacy_log_recorded_by_hand()
        return consents

    def _privacy_log_recorded_by_hand(self):
        """A consent a user records directly as answered says so in its history.

        Staff may record what the person answered elsewhere (a signed paper
        form), with its dates: that stays possible. Nothing told such a record from an
        answer given by the person through the portal; the history now names who
        entered it, in which state and with which dates.
        """
        dated = ('requested_at', 'granted_at', 'refused_at', 'withdrawn_at', 'expires_at')
        for consent in self.filtered(lambda c: c.status in DECIDED_STATES):
            dates = ['%s: %s' % (consent._fields[name]._description_string(self.env),
                                 format_datetime(self.env, consent[name]))
                     for name in dated if consent[name]]
            consent._message_log(body=self.env._(
                'Recorded by hand as "%(status)s" by %(user)s, not answered through the '
                'portal. Dates entered: %(dates)s.',
                status=consent._privacy_status_label(consent.status),
                user=self.env.user.display_name,
                dates='; '.join(dates) or self.env._('none')))

    def write(self, vals):
        """Expiry at grant: a consent that BECOMES granted without a term gets one.

        The purpose's duration, counted from the moment the consent was given. Nothing is set
        for a purpose with no duration, for a write that names `expires_at` itself, nor for a
        consent that was already granted (writing the same status again decides nothing). A
        term already in the past is replaced: on a consent just granted it is a leftover.

        The follow-up write goes straight to the base model: it must not replay what the
        bridges do on a change of status, nor meet a bridge that freezes `expires_at` on its
        own mirrors (those have no duration, hence no term).
        """
        self._privacy_check_register_write(vals)
        withdrawing = self.browse()
        if vals.get('status') == 'withdrawn':
            withdrawing = self.filtered(lambda c: c.status == 'granted')
        becoming = self.browse()
        formless = self.browse()
        if vals.get('status') == 'granted':
            newly = self.filtered(lambda c: c.status != 'granted')
            if 'expires_at' not in vals:
                becoming = newly
            if 'consent_form' not in vals:
                # Only a consent with NO form yet: a form already recorded (a bridge that
                # prepared an implied consent, a previous grant) is never rewritten here.
                formless = newly.filtered(lambda c: not c.consent_form)
        res = super().write(vals)
        now = fields.Datetime.now()
        for consent in becoming.filtered(lambda c: not c.expires_at or c.expires_at <= now):
            expiry = consent.sudo()._compute_expiry_date(since=consent.granted_at)
            if expiry:
                super(PrivacyConsent, consent).write({'expires_at': expiry})
        # Form at grant, same reasoning as in `create`: a consent that becomes
        # granted without a form is express, except an import, where nobody knows.
        # Calling express a consent that was implied would be the serious mistake, so a
        # form already there stays; whoever grants again names the form of the new gesture.
        express = formless.filtered(lambda c: c.collection_method != 'import')
        if express:
            super(PrivacyConsent, express).write({'consent_form': 'express'})
        if withdrawing:
            withdrawing._privacy_after_withdrawal()
        return res

    # ------------------------------------------------------------------
    # The register is not rewritten
    # ------------------------------------------------------------------
    def _privacy_changed_fields(self, vals, names):
        """Among `names`, the fields this write would really change on this record."""
        self.ensure_one()
        changed = []
        for name in names:
            if name not in vals:
                continue
            field = self._fields[name]
            new = vals[name]
            if field.type == 'many2one':
                same = (new or False) == (self[name].id or False)
            elif field.type in ('many2many', 'one2many'):
                # The set this write would LEAVE, against the set there is (note:
                # `False` empties the field, and used to be read as "nothing written").
                same = self._privacy_x2many_result(name, new) == set(self[name].ids)
            elif field.type == 'datetime':
                same = fields.Datetime.to_datetime(new or None) == (self[name] or None)
            else:
                same = (new or False) == (self[name] or False)
            if not same:
                changed.append(name)
        return changed

    def _privacy_x2many_result(self, name, value):
        """The ids a write of `value` would leave in the x2many field `name`.

        Every form the ORM accepts: `False` (empties), a recordset or a list of ids
        (replaces), a list of commands. None when a command creates a record: that is a
        change whatever the rest.
        """
        self.ensure_one()
        if value is False or value is None:
            return set()
        if isinstance(value, models.BaseModel):
            return set(value.ids)
        if isinstance(value, tuple) or (
                isinstance(value, list) and value
                and not isinstance(value[0], (tuple, list))):
            return set(value)
        result = set(self[name].ids)
        for command in value:
            code = command[0]
            if code == fields.Command.CREATE:
                return None
            if code in (fields.Command.DELETE, fields.Command.UNLINK):
                result.discard(command[1])
            elif code == fields.Command.LINK:
                result.add(command[1])
            elif code == fields.Command.CLEAR:
                result = set()
            elif code == fields.Command.SET:
                result = set(command[2])
        return result

    def _privacy_was_sent(self):
        """A request that left, or that carries a proof, belongs to the register."""
        self.ensure_one()
        return bool(self.requested_at or self.sudo().evidence_ids)

    def _privacy_refuse_back_to_draft(self):
        raise UserError(self.env._(
            'This request was sent, or a proof is attached to it: it cannot go back to '
            'draft, where it could be deleted. It stays in the register as it is.'))

    def _privacy_check_register_write(self, vals):
        """Refuse what would rewrite the register. Judged on values, at the ORM.

        Three rules, lifted only for the system (`env.su`: the portal link, the bridges
        and the scheduled jobs all write that way), never by a context key:

        * a status only moves along `USER_TRANSITIONS`. An expired consent put back to
          draft, then granted by staff, was a consent without the person;
        * once decided, the facts in `FROZEN_ONCE_DECIDED` are amended only by the
          privacy officer, and the amendment is written to the record's history;
        * a decided consent is archived or restored only by the privacy officer, and
          the history says so;
        * a request that was sent, or that carries a proof, does not go back to draft
          (a draft can be deleted);
        * the reason of a withdrawal is frozen with it (`FROZEN_ONCE_WITHDRAWN`);
        * the public link (`SYSTEM_ONLY_FIELDS`) is written by the system only, privacy
          officer included;
        * the fields of a voiding (`VOID_FIELDS`) are written by its action only, and
          a voided entry keeps its status and its facts, the privacy officer included.

        What this does NOT hold against: a superuser, a server action or a module that
        writes with `sudo()`, and SQL. Those leave their own traces.
        """
        if self.env.su:
            return
        officer = self.env.user.has_group('privacy_consent.group_privacy_officer')
        new_status = vals.get('status')
        amended = {}
        for consent in self:
            if consent._privacy_changed_fields(vals, SYSTEM_ONLY_FIELDS):
                raise UserError(self.env._(
                    'The public link of a consent (its token and its expiry) is set by '
                    'the system: it cannot be written by hand. To give the person a new '
                    'link, send the link again.'))
            if consent._privacy_changed_fields(vals, VOID_FIELDS):
                raise UserError(self.env._(
                    'An entry of the register is voided for error with its button, and '
                    'stays voided: these fields cannot be written by hand. To record the '
                    'right answer, create a new entry.'))
            if consent.voided_at and (
                    (new_status and new_status != consent.status)
                    or consent._privacy_changed_fields(
                        vals, FROZEN_ONCE_DECIDED + FROZEN_ONCE_WITHDRAWN)):
                consent._privacy_refuse_voided()
            if new_status == 'draft' != consent.status and consent._privacy_was_sent():
                consent._privacy_refuse_back_to_draft()
            if new_status and new_status != consent.status:
                if new_status not in USER_TRANSITIONS.get(consent.status, ()):
                    raise UserError(self.env._(
                        'A consent cannot go from "%(old)s" to "%(new)s" by hand. To give '
                        'the person another chance to consent, renew the consent or send a '
                        'new request: a separate record is created and this one stays as it '
                        'was.',
                        old=consent._privacy_status_label(consent.status),
                        new=consent._privacy_status_label(new_status)))
            if consent.status not in DECIDED_STATES:
                continue
            frozen = consent._privacy_changed_fields(vals, FROZEN_ONCE_DECIDED)
            if consent.status == 'withdrawn':
                frozen += consent._privacy_changed_fields(vals, FROZEN_ONCE_WITHDRAWN)
            if consent.status == 'granted' and new_status == 'withdrawn':
                # The withdrawal itself dates the withdrawal.
                frozen = [name for name in frozen if name != 'withdrawn_at']
            if frozen and not officer:
                raise UserError(self.env._(
                    'This consent is %(status)s: its facts (%(fields)s) can no longer be '
                    'changed. Only the privacy officer can amend the register, and the '
                    'amendment is recorded.',
                    status=consent._privacy_status_label(consent.status),
                    fields=', '.join(consent._fields[name]._description_string(self.env)
                                     for name in frozen)))
            if 'active' in vals and bool(vals['active']) != consent.active and not officer:
                raise UserError(self.env._(
                    'Only the privacy officer can archive or restore a consent the person '
                    'has answered.'))
            if frozen:
                amended[consent.id] = frozen
        for consent in self.filtered(lambda c: c.id in amended):
            consent._message_log(body=self.env._(
                'Register amended by %(user)s: %(fields)s.',
                user=self.env.user.display_name,
                fields=', '.join(consent._fields[name]._description_string(self.env)
                                 for name in amended[consent.id])))

    def _privacy_status_label(self, status):
        return dict(self._fields['status']._description_selection(self.env)).get(status, status)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        """A consent that was sent or answered leaves by a destruction request only.

        The destruction primitives write as the system; a user, manager included, can
        delete a draft that never left.
        """
        if self.env.su:
            return
        if self.filtered('voided_at'):
            raise UserError(self.env._(
                'An entry voided for error is kept: it shows what was recorded, and why '
                'it no longer counts.'))
        # A draft that was sent before, or that carries a proof, is no longer "a draft
        # that never left": its proofs would leave with it.
        if self.filtered(lambda c: c.status != 'draft' or c._privacy_was_sent()):
            raise UserError(self.env._(
                'A consent that was sent or answered is part of the register: it cannot be '
                'deleted. Use a destruction request, which leaves a certificate.'))

    # ------------------------------------------------------------------
    # A withdrawal that has an effect
    # ------------------------------------------------------------------
    def _privacy_after_withdrawal(self):
        """What a withdrawal sets in motion, wherever it comes from.

        The portal page promises that the processing stops. Until now a withdrawal
        wrote its status and nobody was told. Here: the automatic effects are applied
        (`_privacy_withdrawal_effects`, which a bridge extends), then someone who can
        act is asked to make sure the processing has stopped.
        """
        for consent in self.sudo():
            effects = consent._privacy_withdrawal_effects()
            if consent._privacy_withdrawal_needs_follow_up():
                consent._privacy_schedule_withdrawal_follow_up(effects)

    def _privacy_withdrawal_effects(self):
        """Apply the automatic effects of this withdrawal; return what happened (texts).

        Base effect: a withdrawn consent to commercial messages (purpose marked "Covers
        commercial messages"; the context "marketing" is not enough, a testimonial has
        it too) puts the person's address on the mailing blacklist, which is what the
        mass mailing tools read. The blacklist is global: it is used only when
        the person holds no other consent to commercial messages still granted,
        otherwise it would silence messages the person still agrees to, and the
        register would then withdraw those consents in the person's place. In that case
        the to-do says so and a person takes the address off the lists concerned.
        A bridge adds its own effects with `super()`.
        """
        self.ensure_one()
        return list(self._privacy_withdrawal_blacklist_effects())

    def _privacy_withdrawal_blacklist_effects(self):
        """The base effect of a withdrawal, apart from the others (texts).

        A bridge that knows the person asked for LESS than the blacklist (they left one
        mailing list) overrides this method alone, and goes on calling
        `super()._privacy_withdrawal_effects()`: the effects of the other bridges are
        then never skipped.
        """
        self.ensure_one()
        effects = []
        if self.purpose_id.commercial_messages and 'mail.blacklist' in self.env:
            email = self.subject_partner_id.email_normalized
            Blacklist = self.env['mail.blacklist'].sudo().with_context(active_test=False)
            entry = Blacklist.search([('email', '=', email)], limit=1) if email else Blacklist
            if not email:
                pass
            elif entry and entry.active:
                # Said FIRST: when the person unsubscribed, the address is already there
                # while each of their consents is being withdrawn.
                effects.append(self.env._(
                    'The address was already on the mailing blacklist.'))
            elif self.sudo().search_count([
                    ('subject_partner_id', 'in', self._privacy_partners_at(email).ids),
                    ('status', '=', 'granted'),
                    ('voided_at', '=', False),
                    ('purpose_id.commercial_messages', '=', True),
                    ('id', '!=', self.id)], limit=1):
                # Judged on the ADDRESS, like the blacklist itself: another consent of
                # this person, or the consent of another contact who shares the address.
                effects.append(self.env._(
                    'The address was NOT put on the mailing blacklist: a consent to other '
                    'commercial messages is still granted at this address. Take the person '
                    'off the lists this consent covered.'))
            else:
                self.env['mail.blacklist'].sudo()._add(email, message=self.env._(
                    'Consent to commercial messages withdrawn (consent no. %s).',
                    self.id))
                effects.append(self.env._(
                    'The address was added to the mailing blacklist.'))
                # The preference centre must not go on showing "marketing: yes".
                self.env['privacy.contact.preference'].sudo().with_context(
                    skip_blacklist_sync=True).search([
                        ('partner_id', '=', self.subject_partner_id.id),
                        ('allow_marketing_email', '=', True),
                    ]).write({
                        'allow_marketing_email': False,
                        'opt_out_date': fields.Date.context_today(self),
                        'marketing_choice_at': fields.Datetime.now(),
                    })
        return effects

    @api.model
    def _privacy_partners_at(self, email):
        """Every contact holding this normalised address, ARCHIVED ones included.

        An archived contact still holds its consents, and its address is
        still the one the mailing blacklist silences. Every search of contacts by
        address in the register goes through here.
        """
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        if not email:
            return Partner.browse()
        return Partner.search([('email_normalized', '=', email)])

    def _privacy_withdrawal_needs_follow_up(self):
        """A bridge that stops the processing entirely by itself returns False."""
        self.ensure_one()
        return True

    def _privacy_schedule_withdrawal_follow_up(self, effects):
        """One to-do for someone who can act: make sure the processing has stopped."""
        self.ensure_one()
        user = self._expiry_warning_user()
        if not user:
            return
        lines = [self.env._(
            '%(person)s withdrew the consent "%(purpose)s". The processing covered by '
            'this consent must stop.',
            person=self.subject_partner_id.display_name,
            purpose=self.purpose_id.display_name or self.notice_id.display_name or '')]
        lines.extend(effects)
        # A withdrawal made from a public or portal session: the to-do is created by the
        # system, not by "Public user".
        record = self.with_user(SUPERUSER_ID) if self.env.user.share else self
        record.activity_schedule(
            'mail.mail_activity_data_todo',
            summary=self.env._('Consent withdrawn: make sure the processing stops'),
            note=Markup('<br/>').join(lines),
            user_id=user.id,
            date_deadline=fields.Date.context_today(self),
        )

    @api.constrains('consent_form', 'purpose_id', 'status')
    def _check_express_form_required(self):
        """A purpose that requires an express consent refuses an implied one.

        `requires_express_opt_in` was a flag nobody read. The Act asks for an
        express consent for sensitive information and for a use the person would not
        expect (s. 12 and 13); a consent deduced from a notice cannot carry those.
        """
        for consent in self:
            if (consent.status == 'granted' and consent.consent_form == 'implied'
                    and consent.sudo().purpose_id.requires_express_opt_in):
                raise ValidationError(self.env._(
                    'The purpose "%(purpose)s" requires an express consent: an implied '
                    'consent, deduced from a notice, cannot be recorded for it.',
                    purpose=consent.sudo().purpose_id.display_name))

    # ------------------------------------------------------------------
    # Latest word of a person, and consent deduced from a notice
    # ------------------------------------------------------------------
    def _privacy_decision_date(self):
        """When the person's decision carried by this consent was made."""
        self.ensure_one()
        # Never `write_date`: a note typed on an undated refusal made it
        # the person's latest word again, over a later yes.
        if self.status == 'refused':
            return self.refused_at or self.create_date
        if self.status == 'withdrawn':
            return self.withdrawn_at or self.granted_at or self.create_date
        return self.granted_at or self.create_date

    @api.model
    def _privacy_latest_decisions(self, partners, purposes, company=None):
        """The consent carrying each person's LATEST word for each purpose.

        A word is a consent granted (still valid or expired since), refused or withdrawn.
        Drafts and pending requests say nothing, and neither does a REQUEST that ran out
        unanswered: it is "expired" too, but it was never granted (no `granted_at`), and
        silence must not lift the refusal that came before it. Returns a dict
        `{(partner_id, purpose_id): consent}`; a pair with no word is absent.

        Two rules decide which entries are read:

        * an entry voided for error is skipped: it is nobody's word;
        * `active` changes nothing, either way: an archived refusal still stands
, and an archived grant later than a refusal is still the latest
          word. That rule is written in ONE place, marked below.

        A refusal stands until the person says yes: an expired consent is a past yes, it
        is not a refusal, and a refusal older than a later grant no longer stands.
        """
        if not partners or not purposes:
            return {}
        domain = [
            ('subject_partner_id', 'in', partners.ids),
            ('purpose_id', 'in', purposes.ids),
            ('voided_at', '=', False),
            '|', ('status', 'in', ('granted', 'refused', 'withdrawn')),
            '&', ('status', '=', 'expired'), ('granted_at', '!=', False),
        ]
        if company:
            domain.append(('company_id', 'in', (False, company.id)))
        latest = {}
        # THE "archived" rule: archived entries are read like the others.
        register = self.sudo().with_context(active_test=False)
        for consent in register.search(domain):
            key = (consent.subject_partner_id.id, consent.purpose_id.id)
            current = latest.get(key)
            if (not current
                    or (consent._privacy_decision_date(), consent.id)
                    > (current._privacy_decision_date(), current.id)):
                latest[key] = consent
        return latest

    @api.model
    def _privacy_standing_refusals(self, partners, purposes, company=None):
        """Consents whose refusal or withdrawal is the person's latest word."""
        latest = self._privacy_latest_decisions(partners, purposes, company=company)
        ids = [c.id for c in latest.values() if c.status in ('refused', 'withdrawn')]
        return self.sudo().browse(ids)

    @api.model
    def _privacy_grant_implied(self, partner, purpose, informed_at, notice_version=None,
                               granted_at=None, context_ref=None, note=None, company=None):
        """Record a consent deduced from a notice (s. 8.3): informed, then went ahead.

        The caller vouches for two facts: the person received the information on
        `informed_at` (the version shown is `notice_version`), and the person then went
        ahead without refusing (`granted_at`, now by default). Nothing is recorded, and an
        empty recordset is returned, when the person's latest word for this purpose is a
        refusal or a withdrawal: silence never overrides a no. The same holds, for a
        purpose that covers commercial messages, when the person said no elsewhere than
        in a consent: the address is on the mailing blacklist, or a contact preference
        carries a dated "no". A consent still in force is returned as is,
        except an implied one when the purpose has since come to require an express
        consent: it is not "in force" for that purpose, and the creation
        below is refused by the constraint. The purpose must accept an implied consent
        (`requires_express_opt_in` unset), otherwise the constraint refuses.

        `informed_at` is required and cannot be later than `granted_at`: an
        implied consent is deduced from information received BEFORE going ahead.

        The proof is created AFTER the consent and names the version actually shown.
        """
        partner.ensure_one()
        purpose.ensure_one()
        Consent = self.sudo()
        now = fields.Datetime.now()
        granted_at = fields.Datetime.to_datetime(granted_at) or now
        informed = fields.Datetime.to_datetime(informed_at)
        if not informed or informed > granted_at:
            raise ValidationError(Consent._privacy_implied_needs_information())
        latest = Consent._privacy_latest_decisions(partner, purpose, company=company).get(
            (partner.id, purpose.id))
        if latest and latest.status in ('refused', 'withdrawn'):
            return Consent.browse()
        if (latest and latest.status == 'granted'
                and (not latest.expires_at or latest.expires_at > now)
                and not (latest.consent_form == 'implied'
                         and purpose.sudo().requires_express_opt_in)):
            return latest
        if (purpose.sudo().commercial_messages
                and Consent._privacy_marketing_refused_elsewhere(partner, company=company)):
            return Consent.browse()
        vals = {
            'subject_partner_id': partner.id,
            'purpose_id': purpose.id,
            'status': 'granted',
            'consent_form': 'implied',
            'collection_method': 'notice',
            'granted_at': granted_at,
            'informed_at': informed_at,
        }
        if notice_version:
            vals['notice_version_id'] = notice_version.id
        if context_ref:
            vals['context_ref'] = '%s,%s' % (context_ref._name, context_ref.id)
        if company:
            vals['company_id'] = company.id
        consent = Consent.create(vals)
        Consent.env['privacy.consent.evidence'].create({
            'consent_id': consent.id,
            'evidence_type': 'notice_sent',
            'consent_action': 'inform',
            'collected_at': informed,
            'timestamp_utc': informed.isoformat() + 'Z' if informed else False,
            'collected_by_user_id': self.env.uid,
            'note': note or self.env._(
                'Information given before the consent (notice version: %(version)s). '
                'The person went ahead without refusing: implied consent.',
                version=notice_version.display_name if notice_version else '-'),
        })
        return consent

    def _privacy_implied_needs_information(self):
        return self.env._(
            'An implied consent is deduced from information the person received before '
            'going ahead: the date the person was informed is required, and it cannot '
            'be later than the consent.')

    @api.constrains('consent_form', 'informed_at', 'granted_at', 'status')
    def _check_implied_was_informed(self):
        """An implied consent in force names when the person was informed, and that is
        not after the consent."""
        for consent in self:
            if consent.status != 'granted' or consent.consent_form != 'implied':
                continue
            if not consent.informed_at or (
                    consent.granted_at and consent.informed_at > consent.granted_at):
                raise ValidationError(self._privacy_implied_needs_information())

    @api.model
    def _privacy_marketing_refused_elsewhere(self, partner, company=None):
        """Did this person say no to commercial messages elsewhere than in a consent?

        Two places: the mailing blacklist holds the address, or a contact
        preference of this person carries a DATED choice that says no (a bare record,
        with no date, says nothing).
        """
        partner = partner.sudo()
        email = partner.email_normalized
        if email and 'mail.blacklist' in self.env and self.env['mail.blacklist'].sudo(
                ).search_count([('email', '=', email)], limit=1):
            return True
        domain = [
            ('partner_id', '=', partner.id), ('marketing_choice_at', '!=', False),
            '|', ('do_not_contact', '=', True), ('allow_marketing_email', '=', False),
        ]
        if company:
            domain.append(('company_id', 'in', (False, company.id)))
        return bool(self.env['privacy.contact.preference'].sudo().search_count(
            domain, limit=1))

    @api.model
    def _access_token_deadline(self):
        return fields.Datetime.now() + timedelta(days=ACCESS_TOKEN_VALIDITY_DAYS)

    def _access_token_expired(self):
        self.ensure_one()
        return bool(self.access_token_expires_at
                    and self.access_token_expires_at < fields.Datetime.now())

    def _extend_access_token(self):
        """Repousser à 90 jours l'échéance du lien public, sans changer le jeton.

        Décision du 2026-10-02 : chaque courriel qui porte le
        lien le prolonge. Avant, l'avis d'expiration d'un consentement de plus de
        90 jours partait avec un lien déjà échu. Le jeton reste le même : le lien
        qu'on envoie vaut, et ceux des courriels précédents revivent avec lui. Un
        nouveau jeton à chaque envoi aurait mené les liens précédents à « Lien
        invalide », une page qui n'offre pas d'en recevoir un neuf.
        """
        echeance = self._access_token_deadline()
        # Lu et écrit sous le système : le jeton et son échéance sont réservés aux usagers
        # internes, et ne s'écrivent que par le système (S33).
        for consent in self.sudo().filtered("access_token"):
            if not consent.access_token_expires_at or consent.access_token_expires_at < echeance:
                consent.write({"access_token_expires_at": echeance})

    def _renew_access_token_and_send(self):
        """Nouveau jeton, nouvelle échéance, et le lien part aux destinataires au dossier.

        L'ancien jeton cesse aussitôt de valoir : un même lien échu ne peut donc
        demander qu'un seul envoi.
        """
        self.ensure_one()
        self.sudo().write({
            "access_token": self._generate_access_token(),
            "access_token_expires_at": self._access_token_deadline(),
        })
        self._send_consent_link_email()

    def _generate_access_token(self):
        """Generate a unique access token for public URL access."""
        return str(uuid.uuid4())

    def get_portal_url(self):
        """Get the public portal URL for this consent (with token)."""
        self.ensure_one()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        return f"{base_url}/privacy/consent/{self.id}/{self.access_token}"

    @api.model
    def _selection_context_ref(self):
        return [
            ("project.project", self.env._("Project")),
            ("res.partner", "Contact"),
        ]

    @api.onchange("subject_partner_id")
    def _onchange_subject_partner_id(self):
        """Auto-fill minor info from the partner's legal guardians."""
        if self.subject_partner_id and self.subject_partner_id.is_minor_child:
            self.is_minor = True
            guardians = self.subject_partner_id.legal_guardian_ids
            if guardians:
                self.given_by_partner_ids = [(6, 0, guardians.ids)]
        elif self.subject_partner_id:
            self.is_minor = False
            self.given_by_partner_ids = [(5,)]

    @api.onchange("notice_id")
    def _onchange_notice_id(self):
        """Auto-fill purpose_id, notice_version_id and expires_at from selected notice."""
        if self.notice_id:
            self.purpose_id = self.notice_id.purpose_id
            self.notice_version_id = self.notice_id.current_version_id
            # Auto-calculate expiration from default_validity_days
            validity_days = self.notice_id.default_validity_days
            if validity_days > 0:
                self.expires_at = fields.Datetime.now() + timedelta(days=validity_days)
            else:
                self.expires_at = False
        else:
            self.purpose_id = False
            self.notice_version_id = False
            self.expires_at = False

    @api.depends("evidence_ids")
    def _compute_evidence_count(self):
        for record in self:
            record.evidence_count = len(record.evidence_ids)

    @api.depends("notice_version_id", "purpose_id")
    def _compute_email_notice_body(self):
        """Return notice body for email templates.

        Prefers the notice version body (immutable snapshot shown at consent
        time), falls back to the purpose's plain language summary.
        """
        for rec in self:
            if rec.notice_version_id and rec.notice_version_id.body:
                rec.email_notice_body = rec.notice_version_id.body
            elif rec.purpose_id and rec.purpose_id.plain_language_summary:
                rec.email_notice_body = rec.purpose_id.plain_language_summary
            else:
                rec.email_notice_body = False

    @api.depends("subject_partner_id", "notice_id", "purpose_id", "status")
    def _compute_display_name(self):
        for rec in self:
            partner = rec.subject_partner_id.name or "N/A"
            label = rec.notice_id.name or rec.purpose_id.name or "N/A"
            rec.display_name = f"{partner} - {label}"

    @api.model
    def _expiry_for_purpose(self, purpose, since=None):
        """When a consent given at `since` (now if empty) for this purpose ends, or False."""
        validity_days = purpose.default_validity_days
        if validity_days > 0:
            return (since or fields.Datetime.now()) + timedelta(days=validity_days)
        return False

    def _compute_expiry_date(self, since=None):
        """Calculate expiry date based on purpose validity.

        `since`: when the consent was given, if that is not now.
        """
        self.ensure_one()
        return self._expiry_for_purpose(self.purpose_id, since=since)

    def _expiry_warning_user(self):
        """Who is told that this consent nears its end. May be nobody.

        The author, when it is someone who can open the consent. A consent written under the
        public account (a booking, a public link) had its warning assigned to that account,
        which nobody reads. It now goes to the privacy officer designated on the company,
        then to the members of the privacy officer group, then to a privacy manager; within
        a group, the administration account comes after every other member.
        """
        self.ensure_one()
        candidates = self.create_uid
        candidates |= self.company_id.sudo().partner_id.privacy_officer_partner_id.user_ids.sorted("id")
        # The administration account is put back in the officer group by every upgrade
        # (security data): at a client it is the integrator's account. It is tried LAST in
        # each group, so that a real member of the organisation is preferred.
        admin = self.env.ref("base.user_admin", raise_if_not_found=False) or self.env["res.users"]
        for xmlid in ("privacy_consent.group_privacy_officer",
                      "privacy_consent.group_privacy_manager"):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                members = group.sudo().users
                candidates |= (members - admin).sorted("id")
                candidates |= (members & admin)
        for user in candidates:
            # An internal, active account that can open this consent. Access is judged on the
            # companies of that account, not on those of whoever runs the job. `share` is read
            # first: a portal account never reaches the access check.
            if (user.active and not user.share and self.with_user(user).with_context(
                    allowed_company_ids=False).has_access("read")):
                return user
        return self.env["res.users"]

    # === Workflow Actions ===

    def action_send_request(self):
        """Send consent request (mark as pending)."""
        for consent in self:
            if consent.status != "draft":
                raise UserError(self.env._('Only draft consents can be sent.'))
            consent.write({
                "status": "pending",
                "requested_at": fields.Datetime.now(),
            })
            consent.message_post(
                body="Demande de consentement envoyée.",
                message_type="notification",
            )
        return True

    def action_grant(self):
        """Mark consent as granted."""
        for consent in self:
            if consent.status not in ("draft", "pending"):
                raise UserError(self.env._('Only draft or pending consents can be granted.'))
            consent.write({
                "status": "granted",
                "granted_at": fields.Datetime.now(),
                "expires_at": consent._compute_expiry_date(),
            })
            consent.message_post(
                body="Consentement accordé.",
                message_type="notification",
            )
        return True

    def action_refuse(self):
        """Mark consent as refused."""
        for consent in self:
            if consent.status not in ("draft", "pending"):
                raise UserError(self.env._('Only draft or pending consents can be refused.'))
            consent.write({
                "status": "refused",
                "refused_at": fields.Datetime.now(),
            })
            consent.message_post(
                body="Consentement refusé.",
                message_type="notification",
            )
        return True

    def action_withdraw(self):
        """Open withdrawal wizard."""
        self.ensure_one()
        self._privacy_refuse_voided()
        if self.status != "granted":
            raise UserError(self.env._('Only granted consents can be withdrawn.'))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Withdraw consent"),
            "res_model": "privacy.consent.withdraw.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_consent_id": self.id},
        }

    def action_reset_to_draft(self):
        """Reset to draft status (for correction).

        ⚠ Un consentement REFUSÉ ne se réinitialise pas. La remise en brouillon
        rendait le bouton « Accorder » au même enregistrement : le refus était
        écrasé sur place, sans nouvel identifiant ni nouveau jeton, et plus rien
        n'attestait qu'il avait eu lieu. Décision de gouvernance du 2026-08-03.
        Le chemin sanctionné est `action_new_request_after_refusal`.
        """
        for consent in self:
            if consent.status == "refused":
                raise UserError(
                    self.env._('A refused consent cannot be reset to draft: the refusal would be overwritten and its trace lost.\n\nTo give another chance to consent, use "Send a new request": a separate request is created, with its own link, and the refusal stays on file.')
                )
            if consent.status in ("granted", "withdrawn", "expired"):
                raise UserError(self.env._('Granted, withdrawn or expired consents cannot be reset. To ask again, renew the consent: a separate record is created.'))
            # Whoever asks, the system included.
            if consent.status != "draft" and consent._privacy_was_sent():
                consent._privacy_refuse_back_to_draft()
            consent.write({"status": "draft"})
        return True

    # ------------------------------------------------------------------
    # Voided for error
    # ------------------------------------------------------------------
    @api.depends('voided_at', 'voided_by_id', 'void_reason')
    @api.depends_context('lang', 'tz')
    def _compute_void_summary(self):
        for consent in self:
            consent.void_summary = (
                consent._privacy_void_summary() if consent.voided_at else False)

    def _privacy_void_summary(self):
        """One sentence: when, by whom, why."""
        self.ensure_one()
        return self.env._(
            'Voided for error on %(date)s by %(user)s: %(reason)s',
            date=format_datetime(self.env, self.voided_at),
            user=self.voided_by_id.sudo().display_name or '?',
            reason=self.void_reason or '')

    def action_void_for_error(self):
        """Open the wizard that asks why this entry is voided."""
        self.ensure_one()
        self._privacy_check_may_void()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Void for error"),
            "res_model": "privacy.consent.void.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_consent_id": self.id},
        }

    def _privacy_check_may_void(self):
        """Who may void an entry: the privacy officer and the privacy managers.

        Judged on the USER, before anything is written as the system: `sudo()` does not
        open this door, a public or portal session never passes."""
        if self.env.user.has_group('privacy_consent.group_privacy_manager'):
            return
        raise AccessError(self.env._(
            'Only the privacy officer or a privacy manager can void an entry of the '
            'register.'))

    def _privacy_refuse_voided(self):
        """Nothing more is done from an entry voided for error.

        Called by the write guard (a status or a fact changed by hand) and by the
        gestures of the form that write nothing themselves or that reach the person: a
        send, a signature request, a renewal, a new request, the withdrawal wizard.
        """
        if self.filtered('voided_at'):
            raise UserError(self.env._(
                'This entry was voided for error: it stays as it was, and nothing more '
                'is done from it. To record the right answer, create a new entry.'))

    def _privacy_void(self, reason):
        """Void entries recorded by mistake, with the reason.

        Neither the status, nor the dates, nor the proofs change: the entry stays
        readable as it was. It gains who voided it, when and why, a line in its history
        and a proof that carries the reason; from then on it is skipped wherever the
        register is read for the person's word. What the entry had set off (the mailing
        blacklist, a contact preference, a follow-up to-do) is NOT undone here: a to-do
        asks for it (`_privacy_flag_voided_entry`).

        An entry is voided once, and stays voided.
        """
        self._privacy_check_may_void()
        # Before any `sudo()`: a manager of one company does not void the entries of
        # another (the company rule of the register).
        self.check_access('write')
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._(
                'A reason is required to void an entry of the register.'))
        if self.filtered('voided_at'):
            raise UserError(self.env._(
                'This entry is already voided. A voided entry stays voided: to record '
                'the right answer, create a new entry.'))
        now = fields.Datetime.now()
        Evidence = self.env['privacy.consent.evidence'].sudo()
        for consent in self:
            # As the system: the register guard keeps these fields from every hand.
            consent.sudo().write({
                'voided_at': now, 'voided_by_id': self.env.uid, 'void_reason': reason})
            summary = consent._privacy_void_summary()
            Evidence.create({
                'consent_id': consent.id,
                'evidence_type': 'void_note',
                'access_type': 'manual',
                'collected_by_user_id': self.env.uid,
                'collected_at': now,
                'timestamp_utc': now.isoformat() + 'Z',
                'note': summary,
            })
            consent._message_log(body=Markup('<p>%s</p><p>%s</p>') % (
                summary, self.env._(
                    'This entry stays as it was (status, dates, proofs). It no longer '
                    'counts as the word of the person.')))
            consent._privacy_flag_voided_entry()
        return True

    def _privacy_flag_voided_entry(self):
        """Ask whoever voids to look at what the entry had set off. Returns the to-do.

        A withdrawal puts an address on the mailing blacklist, turns a contact
        preference to "no" and leaves a follow-up to-do; a consent to commercial
        messages lifts the blacklist; a bridge may have acted on the answer. Voiding
        undoes none of it: nobody can tell from here what else rests on it. An entry
        that was never answered (draft, pending) set nothing off.
        """
        self.ensure_one()
        if self.status not in DECIDED_STATES:
            return self.env['mail.activity']
        return self.activity_schedule(
            'mail.mail_activity_data_todo',
            summary=self.env._(
                'Entry voided: review the mailing blacklist and the contact preferences '
                'of the person'),
            user_id=self.env.uid,
            date_deadline=fields.Date.context_today(self),
            note=self.env._(
                'The entry "%(status)s" of %(person)s (%(purpose)s) was voided for '
                'error. What it had set off was NOT undone: the mailing blacklist, the '
                'contact preferences and the follow-up to-dos stay as they are. Check '
                'each of them and put it right by hand.',
                status=self._privacy_status_label(self.status),
                person=self.subject_partner_id.display_name,
                purpose=self.purpose_id.display_name or self.notice_id.display_name or ''))

    def action_view_evidence(self):
        """View evidence attachments."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Evidence - %s", self.display_name),
            "res_model": "privacy.consent.evidence",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("consent_id", "=", self.id)],
            "context": {"default_consent_id": self.id},
        }

    # === Cron Jobs ===

    @api.model
    def cron_check_expiring_consents(self):
        """Send warnings for consents expiring in 30 days."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_check_expiring_consents()
        now = fields.Datetime.now()
        warning_date = now + timedelta(days=30)
        expiring = self.search([
            ("status", "=", "granted"),
            ("voided_at", "=", False),
            ("expires_at", "<=", warning_date),
            ("expires_at", ">", now),
        ])
        todo = self.env.ref("mail.mail_activity_data_todo")
        for consent in expiring:
            # Renewed AND the renewal granted: the successor carries on, nothing to warn.
            # A renewal still in draft or pending, refused, expired or archived does not.
            successor = consent.renewed_to_id
            if (successor.active and successor.status == "granted"
                    and not successor.voided_at):
                continue
            # Warned once for this expiry date: a to-do marked done must not come back.
            # A new expiry date (consent extended, then nearing its end again) warns anew.
            if consent.expiry_warning_for == consent.expires_at:
                continue
            existing = self.env["mail.activity"].search([
                ("res_model", "=", "privacy.consent"),
                ("res_id", "=", consent.id),
                ("activity_type_id", "=", todo.id),
            ])
            if existing:
                # An open To-Do (ours for an older date, or one planned by hand) holds the warning
                # back, as before; it is NOT remembered, so it comes once that to-do is done.
                continue
            user = consent._expiry_warning_user()
            if not user:
                # Nobody to tell: the warning is NOT remembered, it comes once someone can
                # receive it (a privacy officer named or restored).
                _logger.warning(
                    "privacy.consent %s nears its end and nobody can be warned: "
                    "name a privacy officer", consent.id)
                continue
            # The assignee's today, not the server's: under the root cron it is the UTC date,
            # already yesterday for someone ahead of UTC.
            today = fields.Date.context_today(self.with_context(tz=user.tz or "UTC"))
            consent.activity_schedule(
                "mail.mail_activity_data_todo",
                note=f"Consentement expirant le {consent.expires_at.strftime('%Y-%m-%d')}",
                user_id=user.id,
                # Never born overdue: inside the last week, the deadline is today.
                date_deadline=max(today, consent.expires_at.date() - timedelta(days=7)),
            )
            consent.expiry_warning_for = consent.expires_at

    @api.model
    def cron_mark_expired_consents(self):
        """Mark expired consents."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_mark_expired_consents()
        # As the system: a scheduled job set to run under a named user must still be able
        # to let a consent run out (the register guard only lets a user withdraw).
        # An entry voided for error stays as it was: it does not run out.
        expired = self.sudo().search([
            ("status", "=", "granted"),
            ("voided_at", "=", False),
            ("expires_at", "<=", fields.Datetime.now()),
        ])
        for consent in expired:
            consent.write({"status": "expired"})
            consent.message_post(
                body="Le consentement a expiré.",
                message_type="notification",
            )

    # === Portal Access ===

    def _get_portal_return_action(self):
        """Return action for portal."""
        return {
            "type": "ir.actions.act_url",
            "url": "/my/privacy/consents",
        }

    def action_send_portal_link(self):
        """Envoyer le lien du consentement, avec le texte qui convient à son état.

        Ce bouton envoyait le gabarit de DEMANDE, « Répondre à cette demande », même
        pour un consentement déjà accordé.
        """
        self.ensure_one()
        self._privacy_refuse_voided()
        if not self._get_email_recipients():
            raise UserError(
                "Aucun destinataire n'a d'adresse courriel. / "
                "No recipient has an email address."
            )
        self._send_consent_link_email()
        return True

    # === Email ===

    def _ensure_portal_access(self, partner):
        """Créer un compte portail pour le contact si nécessaire.

        Le compte est créé silencieusement (sans courriel d'invitation)
        puisque le courriel de consentement sert déjà de point d'entrée.
        """
        if not partner or not partner.email:
            return
        # Un compte existant, actif OU ARCHIVÉ, et on n'y touche pas.
        # Sans `active_test=False`, un compte archivé n'était pas trouvé : la
        # création qui suivait levait sur le login en double (la demande ne
        # partait pas), ou ouvrait un second compte portail ACTIF. Un compte
        # archivé l'a été exprès ; le lien à jeton du courriel suffit pour
        # répondre.
        existing = self.env["res.users"].sudo().with_context(active_test=False).search([
            ("partner_id", "=", partner.id),
        ], limit=1)
        if existing:
            return
        # L'adresse est déjà le login d'un AUTRE contact, casse près : la
        # création lèverait sur le login en double (la demande ne partirait
        # pas), ou ouvrirait un compte au login qui ne diffère que par la casse
        #. `=ilike` ignore la casse ; `%`, `_` et `\` sont échappés,
        # sinon `_` serait un joker.
        motif = (partner.email.strip().replace("\\", "\\\\")
                 .replace("%", "\\%").replace("_", "\\_"))
        if self.env["res.users"].sudo().with_context(active_test=False).search_count(
                [("login", "=ilike", motif)]):
            return
        group_portal = self.env.ref("base.group_portal")
        self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": partner.name,
            "login": partner.email,
            "partner_id": partner.id,
            "groups_id": [(6, 0, [group_portal.id])],
            "active": True,
        })

    # === One language per email (2026-09-27) ===
    # Until 18.0.5.1.0 every consent email was bilingual, with a grey button, a
    # placeholder privacy address (privacy@example.com) and links that opened in the
    # visitor's browser language.

    def _privacy_mail_lang(self):
        """The language of the email being rendered: the contact the code writes to
        (context), else the recipient, else the company."""
        self.ensure_one()
        lang = self.env.context.get("privacy_contact_lang")
        if not lang:
            recipient = self._get_email_recipient()
            lang = recipient.lang or self.company_id.partner_id.lang
        return lang or self.env.lang or "fr_CA"

    def _privacy_mail_is_en(self):
        return (self._privacy_mail_lang() or "").startswith("en")

    def _privacy_url_lang(self):
        """The website's prefix for the email's language ("/fr"), so a link opens in the
        reader's language rather than the browser's. Empty without the website."""
        self.ensure_one()
        if "website" not in self.env:
            return ""
        lang = self.env["res.lang"]._lang_get(self._privacy_mail_lang())
        return "/%s" % lang.url_code if lang and lang.active else ""

    def _privacy_officer_email(self):
        """The privacy officer's address: the one designated on the company, else the
        configured parameter, else the company's own address."""
        company = self[:1].company_id or self.env.company
        designated = company.partner_id._privacy_officer_address()[1]
        param = self.env["ir.config_parameter"].sudo().get_param("privacy_consent.privacy_officer_email")
        return (designated or param or company.email or "").strip()

    def _get_email_recipient(self):
        """Return the partner to email for this consent.

        For minors, returns the first guardian from given_by_partner_ids.
        Otherwise, returns the subject_partner_id.
        """
        self.ensure_one()
        if self.is_minor:
            return self.given_by_partner_ids[:1]
        return self.subject_partner_id

    def _get_email_recipients(self):
        """Tous les destinataires d'un courriel de consentement : les responsables
        d'un mineur qui ont une adresse, sinon la personne concernée si elle en a une.

        Avant la 18.0.5.5.0, seule la demande passait par les responsables. Les rappels,
        l'avis d'expiration et les confirmations partaient à l'enfant, avec le lien
        qui lui permettait d'accorder ou de retirer à la place du responsable.
        """
        self.ensure_one()
        if self.is_minor:
            # With nobody on file to answer for the minor, the link went
            # to the child, who could then answer alone. Nobody is written to, and
            # staff is asked to put the parent or tutor on file
            # (`_privacy_flag_minor_without_guardian`).
            return self.given_by_partner_ids.filtered("email")
        return self.subject_partner_id.filtered("email")

    def _privacy_flag_minor_without_guardian(self):
        """Ask staff, once, to name who answers for this minor. Returns the to-do.

        The consent of a minor under 14 is given by the person having parental authority
        or by the tutor (s. 14): a message about it is never sent to the child.
        """
        self.ensure_one()
        Activity = self.env["mail.activity"].sudo()
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        user = self._expiry_warning_user()
        summary = self.env._("Minor under 14: nobody on file to answer for them")
        if not todo or not user or Activity.search_count([
                ("res_model", "=", self._name), ("res_id", "=", self.id),
                ("activity_type_id", "=", todo.id), ("summary", "=", summary)], limit=1):
            return Activity.browse()
        record = self.with_user(SUPERUSER_ID) if self.env.user.share else self
        return record.activity_schedule(
            "mail.mail_activity_data_todo", summary=summary, user_id=user.id,
            note=self.env._(
                "No message was sent about this consent: %(person)s is under 14, and no "
                "parent or tutor with an email address is on file. The consent of a "
                "minor under 14 is given by the person having parental authority or by "
                "the tutor. Add that person under \"Given by\", then send the request "
                "again.",
                person=self.subject_partner_id.display_name))

    def _privacy_mail_partner_to(self):
        """Le champ « À » des gabarits : les mêmes destinataires, pour un envoi à la main."""
        return ",".join(str(partner_id) for partner_id in self._get_email_recipients().ids)

    def _send_consent_mail(self, template, quoi):
        """Envoyer `template` à chaque destinataire, dans sa langue, et le noter au chatter.

        Le lien prolonge son échéance (`_extend_access_token`) et ne paraît pas au
        chatter (`_send_single_consent_email` retire la copie). `quoi` complète
        « Courriel … envoyé à ». Rend les adresses dont l'envoi n'a pas échoué ; un
        échec SMTP est écrit comme tel au chatter, avec sa raison.
        """
        self.ensure_one()
        if self.voided_at:
            # Nobody is written to about an entry voided for error (reminders included).
            return []
        contacts = self._get_email_recipients()
        if self.is_minor and not contacts:
            self._privacy_flag_minor_without_guardian()
        if not template or not contacts:
            return []
        # Le gabarit suit l'environnement du consentement : depuis le portail, celui-ci
        # est en sudo, le gabarit lu par l'utilisateur public ne l'est pas.
        template = template.with_env(self.env)
        self._extend_access_token()
        echecs = {}
        for contact in contacts:
            echec = self._send_single_consent_email(template, contact)
            if echec:
                echecs[contact.email] = echec
        emails = [e for e in contacts.mapped("email") if e not in echecs]
        corps = Markup()
        if emails:
            liste = Markup(", ").join(Markup("<a href='mailto:%s'>%s</a>") % (e, e) for e in emails)
            if self.is_minor and self.given_by_partner_ids:
                corps += Markup("<p>Courriel %s envoyé aux responsables de %s : %s.</p>") % (
                    quoi, self.subject_partner_id.name, liste)
            else:
                corps += Markup("<p>Courriel %s envoyé à %s.</p>") % (quoi, liste)
        for email, raison in echecs.items():
            corps += Markup("<p>⚠ Courriel %s NON envoyé à %s : %s</p>") % (quoi, email, raison)
        self.message_post(body=corps, message_type="notification")
        return emails

    def _send_consent_link_email(self):
        """Le lien du consentement, avec le texte de son état : lien neuf
        demandé depuis la page d'un lien échu, ou bouton « Envoyer lien portail »."""
        template = self.env.ref("privacy_consent.mail_template_consent_link", raise_if_not_found=False)
        return self._send_consent_mail(template, "du lien vers le consentement")

    def _send_consent_request_email(self):
        """Send consent request email using template.

        The notice body HTML is injected server-side after template
        rendering via a placeholder comment, because Odoo 18's HTML
        sanitizer escapes Jinja ``{{ }}`` expressions inside ``<div>``
        elements during ``send_mail()``.

        For minors: the email is sent to all given_by_partner_ids
        (parents/guardians) and the greeting references the child.

        Security: The chatter message is sanitized to remove the consent
        link. The consent URL with access token must only be delivered
        via email to the subject — not visible in the chatter where
        anyone with record access could consent on their behalf.
        """
        self.ensure_one()
        template = self.env.ref(
            "privacy_consent.mail_template_consent_request",
            raise_if_not_found=False,
        )
        if not template:
            return

        # Un compte portail pour chaque destinataire (les responsables d'un mineur)
        for contact in self._get_email_recipients():
            self._ensure_portal_access(contact)

        self._send_consent_mail(template, "de demande de consentement")

    def _send_single_consent_email(self, template, contact):
        """Envoyer un courriel de consentement à un contact spécifique.

        Gère l'injection du contenu de l'avis et la personnalisation
        pour les mineurs.
        """
        self.ensure_one()
        PLACEHOLDERS = [
            "<span>NOTICE_BODY_PLACEHOLDER</span>",
            "NOTICE_BODY_PLACEHOLDER",
        ]

        # The email speaks the contact's language: a guardian may not share the child's.
        mail_id = template.with_context(
            privacy_contact_lang=contact.lang or self.company_id.partner_id.lang,
        ).send_mail(self.id, force_send=False)
        if not mail_id:
            return "rendu impossible"

        mail = self.env["mail.mail"].sudo().browse(mail_id)
        if not mail.exists():
            return "rendu impossible"

        # Rediriger vers le contact cible.
        #
        # ATTENTION : ne JAMAIS renseigner `email_to` ET `recipient_ids` en meme
        # temps. `mail.mail._prepare_outgoing_list()` produit alors DEUX
        # livraisons pour un seul enregistrement — une pour l'adresse brute, une
        # pour le partenaire — avec le meme Message-ID. Le destinataire recevait
        # la demande de consentement en double, a une seconde d'intervalle.
        # Mesure en boite reelle au QA du 2026-08-01 : 8 cas sur 8, et
        # 4 courriels pour un mineur a deux responsables legaux.
        # Le defaut etait invisible cote Odoo, parce que cette methode supprime
        # ensuite son propre `mail.mail` (cascade via `mail_message_id`).
        child = self.subject_partner_id
        mail.write({
            "email_to": contact.email,
            "recipient_ids": [(5, 0, 0)],
        })

        # Pour les mineurs : personnaliser la salutation
        if self.is_minor and contact.id != child.id and mail.body_html:
            mail.body_html = mail.body_html.replace(
                f"Bonjour {child.name},",
                f"Bonjour {contact.name},<br/>"
                f"<span style=\"font-size:13px; color:#6B7280;\">"
                f"En tant que responsable de {child.name}</span>",
            )
            mail.body_html = mail.body_html.replace(
                f"Hello {child.name},",
                f"Hello {contact.name},<br/>"
                f"<span style=\"font-size:13px; color:#6B7280;\">"
                f"As guardian of {child.name}</span>",
            )

        # Injecter le contenu de l'avis
        notice_body = self.email_notice_body or ""
        if mail.body_html:
            for ph in PLACEHOLDERS:
                if ph in mail.body_html:
                    mail.body_html = mail.body_html.replace(ph, notice_body)
                    break

            # Injecter la durée de validité
            days = self.purpose_id.default_validity_days
            validity_fr = (
                f"pour une durée de {days} jours"
                if days
                else "pour une durée indéterminée (sans expiration)"
            )
            validity_en = (
                f"{days} days" if days
                else "an indefinite period (no expiration)"
            )
            for tag, val in [
                ("VALIDITY_FR_PLACEHOLDER", validity_fr),
                ("VALIDITY_EN_PLACEHOLDER", validity_en),
            ]:
                mail.body_html = mail.body_html.replace(
                    f"<span>{tag}</span>", val
                ).replace(tag, val)

        mail.send()
        # Lu AVANT l'effacement : la note du chatter doit dire un échec comme un échec.
        echec = mail.state == "exception" and (mail.failure_reason or "échec d'envoi")[:300]

        # Supprimer le message chatter auto-généré (on ajoute le nôtre après)
        if mail.mail_message_id:
            mail.mail_message_id.sudo().unlink()
        return echec

    # === DocuSeal Integration ===

    def action_send_docuseal(self):
        """Open wizard to send for DocuSeal signature."""
        self.ensure_one()
        self._privacy_refuse_voided()
        if self.status not in ("draft", "pending"):
            raise UserError(self.env._('Only draft or pending consents can be sent for signature.'))

        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send for signature"),
            "res_model": "privacy.docuseal.send.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_consent_id": self.id},
        }

    def _process_docuseal_completion(self, submission_data, documents=None):
        """Process DocuSeal submission completion.

        Called by webhook when signature is completed.
        """
        self.ensure_one()

        # Update consent status
        self.write({
            "docuseal_status": "completed",
            "docuseal_completed_at": fields.Datetime.now(),
            "collection_method": "signature",
        })

        # Create evidence from signed documents
        if documents:
            Evidence = self.env["privacy.consent.evidence"]
            for doc in documents:
                Evidence.create({
                    "consent_id": self.id,
                    "evidence_type": "pdf_signed",
                    "attachment_file": doc.get("content"),
                    "attachment_filename": doc.get("name", "signed_consent.pdf"),
                    "note": f"Signé via DocuSeal (Soumission : {self.docuseal_submission_id})",
                })

        # Auto-grant the consent
        self.action_grant()

        self.message_post(
            body="Document signé via DocuSeal. Consentement accordé automatiquement.",
            message_type="notification",
        )

    # === LibreSign Integration ===

    def action_send_libresign(self):
        """Open wizard to send for LibreSign signature."""
        self.ensure_one()
        self._privacy_refuse_voided()
        if self.status not in ("draft", "pending"):
            raise UserError(self.env._('Only draft or pending consents can be sent for signature.'))

        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send for signature (LibreSign)"),
            "res_model": "privacy.libresign.send.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_consent_id": self.id},
        }

    def _process_libresign_completion(self, file_data, documents=None):
        """Process LibreSign file signed completion.

        Called by webhook when signature is completed.
        """
        self.ensure_one()

        # Update consent status
        self.write({
            "libresign_status": "completed",
            "libresign_completed_at": fields.Datetime.now(),
            "collection_method": "signature",
        })

        # Create evidence from signed documents
        if documents:
            Evidence = self.env["privacy.consent.evidence"]
            for doc in documents:
                Evidence.create({
                    "consent_id": self.id,
                    "evidence_type": "pdf_signed",
                    "attachment_file": doc.get("content"),
                    "attachment_filename": doc.get("name", "signed_consent.pdf"),
                    "note": f"Signé via LibreSign (UUID : {self.libresign_file_uuid})",
                })

        # Auto-grant the consent
        self.action_grant()

        self.message_post(
            body="Document signé via LibreSign. Consentement accordé automatiquement.",
            message_type="notification",
        )

    # === Renewal ===

    def action_renew(self):
        """Create a renewal consent from this one."""
        self.ensure_one()
        self._privacy_refuse_voided()

        if self.status not in ("granted", "expired"):
            raise UserError(self.env._('Only granted or expired consents can be renewed.'))

        # Check if already renewed
        if self.renewed_to_id:
            raise UserError(self.env._('This consent has already been renewed.'))

        # Create new consent
        new_consent = self.copy({
            "status": "draft",
            "requested_at": False,
            "granted_at": False,
            "refused_at": False,
            "withdrawn_at": False,
            "expires_at": False,
            "docuseal_submission_id": False,
            "docuseal_status": False,
            "docuseal_sent_at": False,
            "docuseal_completed_at": False,
            "libresign_file_uuid": False,
            "libresign_status": False,
            "libresign_sent_at": False,
            "libresign_completed_at": False,
            "last_reminder_sent_at": False,
            "reminder_count": 0,
            "renewed_from_id": self.id,
            "notes": f"Renouvelé depuis le consentement #{self.id} le {fields.Date.today()}",
        })

        # Link old consent to new one
        self.renewed_to_id = new_consent.id

        self.message_post(
            body=f"Consentement renouvelé. Nouveau consentement : #{new_consent.id}",
            message_type="notification",
        )

        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Consent renewed"),
            "res_model": "privacy.consent",
            "view_mode": "form",
            "res_id": new_consent.id,
        }

    def action_new_request_after_refusal(self):
        """Émettre une NOUVELLE demande après un refus.

        C'est le seul chemin qui rouvre la porte une fois le consentement
        refusé — décision de gouvernance du 2026-08-03 : « un consentement
        refusé doit annuler le lien d'origine ; il faut renvoyer une nouvelle
        demande ». Le lien reçu par la personne ne produit donc plus rien, et
        c'est l'organisation qui décide de redemander.

        ⚠ Un NOUVEL enregistrement, jamais une remise à zéro de celui-ci. Le
        refus garde son identifiant, sa date, son jeton et sa preuve ; le
        nouveau porte les siens. Sans cette séparation, un « oui » plus tard
        effacerait le fait qu'un « non » a été exprimé, et le registre ne
        pourrait plus dire ce qui a été refusé ni quand.

        ⚠ La chaîne passe par `renewed_from_id` / `renewed_to_id`, comme un
        renouvellement — volontairement le MÊME chaînage, celui que parcourt
        déjà `action_view_renewal_history`.
        """
        self.ensure_one()
        self._privacy_refuse_voided()

        if self.status != "refused":
            raise UserError(
                self.env._('This action only applies to a refused consent. For a granted or expired consent, use "Renew".')
            )
        if self.renewed_to_id:
            raise UserError(
                self.env._('A new request has already been issued for this refusal (consent #%(id)s).', id=self.renewed_to_id.id)
            )

        # La version EN VIGUEUR, pas celle figée sur le consentement refusé :
        # la personne doit se prononcer sur le texte d'aujourd'hui.
        # ⚠ `notice_version_id` est `copy=True`, donc sans valeur explicite la
        # copie hériterait de la version épinglée sur le refus.
        current_version = self.notice_id.current_version_id if self.notice_id else False

        new_consent = self.copy({
            "status": "draft",
            "requested_at": False,
            "granted_at": False,
            "refused_at": False,
            "withdrawn_at": False,
            "expires_at": False,
            "docuseal_submission_id": False,
            "docuseal_status": False,
            "docuseal_sent_at": False,
            "docuseal_completed_at": False,
            "libresign_file_uuid": False,
            "libresign_status": False,
            "libresign_sent_at": False,
            "libresign_completed_at": False,
            "last_reminder_sent_at": False,
            "reminder_count": 0,
            "renewed_from_id": self.id,
            "notes": (
                f"Nouvelle demande émise après le refus du consentement "
                f"#{self.id} le {fields.Date.today()}"
            ),
            **({"notice_version_id": current_version.id} if current_version else {}),
        })

        self.renewed_to_id = new_consent.id

        self.message_post(
            body=(
                f"Nouvelle demande de consentement émise à la suite de ce refus. "
                f"Nouveau consentement : #{new_consent.id}. Le lien d'origine "
                f"reste sans effet."
            ),
            message_type="notification",
        )

        new_consent.action_send_request()
        if new_consent._get_email_recipients():
            new_consent._send_consent_request_email()
        else:
            # ⚠ `_send_consent_request_email` sort en silence sans adresse.
            # Sans cette note, la demande resterait « En attente » avec une
            # date d'envoi, sans que rien ne soit parti.
            new_consent.message_post(
                body=(
                    "Aucune adresse courriel disponible : la demande a été "
                    "créée mais AUCUN courriel n'a été envoyé. Transmettre le "
                    "lien par un autre canal."
                ),
                message_type="notification",
            )

        return {
            "type": "ir.actions.act_window",
            "name": self.env._("New consent request"),
            "res_model": "privacy.consent",
            "view_mode": "form",
            "res_id": new_consent.id,
        }

    def action_view_renewal_history(self):
        """View the renewal chain for this consent."""
        self.ensure_one()

        # Find all related consents in the chain
        consent_ids = [self.id]

        # Go back to find original
        current = self
        while current.renewed_from_id:
            consent_ids.append(current.renewed_from_id.id)
            current = current.renewed_from_id

        # Go forward to find latest
        current = self
        while current.renewed_to_id:
            consent_ids.append(current.renewed_to_id.id)
            current = current.renewed_to_id

        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Renewal history"),
            "res_model": "privacy.consent",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("id", "in", consent_ids)],
        }

    # === Email Sequence ===

    @api.model
    def cron_process_email_sequences(self):
        """Process email sequences for pending consents."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_process_email_sequences()
        Sequence = self.env["privacy.email.sequence"]

        # Les consentements en attente. Pas de filtre sur l'adresse de la personne :
        # celle d'un mineur n'en a souvent pas, ses responsables oui.
        pending = self.search([("status", "=", "pending")])

        for consent in pending:
            # Find applicable sequence
            sequences = Sequence.search([
                ("purpose_id", "=", consent.purpose_id.id),
                ("active", "=", True),
            ], order="sequence")

            if not sequences:
                continue

            # Determine which sequence step applies
            for seq in sequences:
                if consent.reminder_count < seq.sequence:
                    # Check if enough days have passed
                    if seq.sequence == 1:
                        # First reminder - days after initial request
                        reference_date = consent.requested_at
                    else:
                        # Subsequent reminders - days after last reminder
                        reference_date = consent.last_reminder_sent_at or consent.requested_at

                    if not reference_date:
                        continue

                    days_passed = (fields.Datetime.now() - reference_date).days
                    if days_passed >= seq.days_after_previous:
                        # Check mail tracking condition if applicable
                        if seq.only_if_not_opened:
                            # This would require mail_tracking integration
                            pass

                        # Le rappel part aux mêmes destinataires que la demande : les
                        # responsables d'un mineur, jamais l'enfant.
                        if seq.mail_template_id and consent._send_consent_mail(
                                seq.mail_template_id, f"de rappel n° {seq.sequence}"):
                            consent.write({
                                "last_reminder_sent_at": fields.Datetime.now(),
                                "reminder_count": seq.sequence,
                            })
                    break

    @api.model
    def cron_auto_expire_pending(self):
        """Auto-expire pending consents after configured days."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_auto_expire_pending()
        Purpose = self.env["privacy.purpose"]
        purposes = Purpose.search([("auto_expire_pending_days", ">", 0)])

        for purpose in purposes:
            expire_date = fields.Datetime.now() - timedelta(days=purpose.auto_expire_pending_days)
            # As the system, like `cron_mark_expired_consents`: the register guard lets a
            # user withdraw, not expire.
            pending = self.sudo().search([
                ("status", "=", "pending"),
                ("voided_at", "=", False),
                ("purpose_id", "=", purpose.id),
                ("requested_at", "<=", expire_date),
            ])

            for consent in pending:
                consent.write({"status": "expired"})
                consent.message_post(
                    body=f"La demande de consentement a expiré après {purpose.auto_expire_pending_days} jours sans réponse.",
                    message_type="notification",
                )

    # === Activity Scheduling ===

    def _schedule_follow_up_activity(self):
        """Schedule follow-up activity based on contact preferences."""
        self.ensure_one()

        # Get contact preferences
        preference = self.subject_partner_id.preference_id
        if not preference:
            # Default: schedule for tomorrow morning
            deadline = fields.Date.today() + timedelta(days=1)
        else:
            # Respect preferred contact time
            deadline = fields.Date.today() + timedelta(days=1)

        # Create activity
        activity_type = self.env.ref(
            "privacy_consent.mail_activity_type_consent_followup",
            raise_if_not_found=False,
        ) or self.env.ref("mail.mail_activity_data_call")

        self.activity_schedule(
            activity_type.id if hasattr(activity_type, "id") else "mail.mail_activity_data_call",
            note=f"Suivi de la demande de consentement pour {self.purpose_id.name}",
            user_id=self.create_uid.id or self.env.user.id,
            date_deadline=deadline,
        )

    def _privacy_anonymize(self):
        """Un consentement ne s'anonymise pas : il se supprime.

        🔴 `subject_partner_id` est OBLIGATOIRE (« Sujet », required=True) :
        quoi qu'on vide — les notes, les preuves, les traces techniques — la
        personne reste désignée par une clé étrangère vivante. Une entrée de
        registre disant « Anonymisation » sur un consentement est donc fausse
        par construction.

        Mesuré sur une base réelle : des demandes exécutées y attestent une
        anonymisation de consentements dont le sujet
        est toujours lié ().

        La sortie honnête est « Suppression » : depuis la garde du socle, il supprime
        vraiment le consentement, ses preuves d'abord pour que les fichiers du
        filestore partent avec.

        ⚠ Une autre sortie existe et n'est pas retenue ici : repointer le sujet
        vers une fiche « Personne anonymisée », comme `bf_appointment` le fait
        pour les participants d'une réservation. Elle demande une fiche de
        remplacement livrée avec le socle et une décision sur ce que deviennent
        les statistiques de consentement. À reprendre plus tard si le besoin se confirme.
        """
        self.ensure_one()
        raise UserError(_(
            "Consent \"%(nom)s\" cannot be anonymized: its \"Person "
            "concerned\" field is required, so the person remains "
            "identified even after the notes and evidence are cleared. "
            "Use \"Deletion\": the core really deletes, evidence first.",
            nom=self.display_name,
        ))
