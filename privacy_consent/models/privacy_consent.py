import uuid
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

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
    purpose_id = fields.Many2one(
        comodel_name="privacy.purpose",
        string="Purpose",
        index=True,
        tracking=True,
    )
    notice_version_id = fields.Many2one(
        comodel_name="privacy.notice.version",
        string="Template version",
        tracking=True,
        domain="[('notice_id', '=', notice_id)]",
        help="The exact template version displayed at the time of consent",
    )

    # Status Workflow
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
    )

    # Timestamps
    requested_at = fields.Datetime(
        string="Requested on",
        help="Date the consent request was sent",
    )
    granted_at = fields.Datetime(
        string="Granted on",
        tracking=True,
    )
    refused_at = fields.Datetime(
        string="Refused on",
        tracking=True,
    )
    withdrawn_at = fields.Datetime(
        string="Withdrawn on",
        tracking=True,
    )
    expires_at = fields.Datetime(
        string="Expires on",
        tracking=True,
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
        ],
        string="Collection method",
        default="email",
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
    notes = fields.Text(string="Notes")
    withdrawal_reason = fields.Text(
        string="Withdrawal reason",
        help="Reason given when the consent was withdrawn",
    )

    # Public Access Token (for email links without login)
    access_token = fields.Char(
        string="Access token",
        copy=False,
        readonly=True,
        index=True,
        help="Unique token for public access to this consent request",
    )
    access_token_expires_at = fields.Datetime(
        string="Public link expiry",
        copy=False,
        readonly=True,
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
    active = fields.Boolean(default=True)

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
        return super().create(vals_list)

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
        for consent in self.filtered("access_token"):
            if not consent.access_token_expires_at or consent.access_token_expires_at < echeance:
                consent.sudo().write({"access_token_expires_at": echeance})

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

    def _compute_expiry_date(self):
        """Calculate expiry date based on purpose validity."""
        self.ensure_one()
        validity_days = self.purpose_id.default_validity_days
        if validity_days > 0:
            return fields.Datetime.now() + timedelta(days=validity_days)
        return False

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
            if consent.status in ("granted", "withdrawn"):
                raise UserError(self.env._('Granted or withdrawn consents cannot be reset.'))
            consent.write({"status": "draft"})
        return True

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
            ("expires_at", "<=", warning_date),
            ("expires_at", ">", now),
        ])
        todo = self.env.ref("mail.mail_activity_data_todo")
        for consent in expiring:
            # Renewed AND the renewal granted: the successor carries on, nothing to warn.
            # A renewal still in draft or pending, refused, expired or archived does not.
            successor = consent.renewed_to_id
            if successor.active and successor.status == "granted":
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
            user = consent.create_uid or self.env.user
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
        expired = self.search([
            ("status", "=", "granted"),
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
        # Vérifier s'il existe déjà un utilisateur (actif ou non)
        existing = self.env["res.users"].sudo().search([
            ("partner_id", "=", partner.id),
        ], limit=1)
        if existing:
            if not existing.active:
                existing.active = True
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
        if self.is_minor and self.given_by_partner_ids:
            return self.given_by_partner_ids[0]
        return self.subject_partner_id

    def _get_email_recipients(self):
        """Tous les destinataires d'un courriel de consentement : les responsables
        d'un mineur qui ont une adresse, sinon la personne concernée si elle en a une.

        Avant la 18.0.5.5.0, seule la demande passait par les responsables. Les rappels,
        l'avis d'expiration et les confirmations partaient à l'enfant, avec le lien
        qui lui permettait d'accorder ou de retirer à la place du responsable.
        """
        self.ensure_one()
        if self.is_minor and self.given_by_partner_ids:
            return self.given_by_partner_ids.filtered("email")
        return self.subject_partner_id.filtered("email")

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
        contacts = self._get_email_recipients()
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
            pending = self.search([
                ("status", "=", "pending"),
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
