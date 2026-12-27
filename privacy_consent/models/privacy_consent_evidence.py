import base64
import hashlib
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PrivacyConsentEvidence(models.Model):
    _name = "privacy.consent.evidence"
    _description = "Consent evidence"
    _order = "collected_at desc"

    consent_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Consent",
        required=True,
        ondelete="cascade",
        index=True,
    )
    # File upload fields (standard Odoo pattern)
    attachment_file = fields.Binary(
        string="File",
        attachment=True,
        help="PDF, screenshot or other proof document",
    )
    attachment_filename = fields.Char(
        string="File name",
    )
    evidence_type = fields.Selection(
        selection=[
            ("pdf_signed", "Signed PDF"),
            ("screenshot", "Screenshot"),
            ("document", "Document"),
            ("verbal_note", "Verbal confirmation note"),
            ("email", "Email confirmation"),
            ("portal_log", "Portal activity log"),
            ("consent_granted", "Consent granted"),
            ("consent_refused", "Consent refused"),
            ("consent_withdrawn", "Consent withdrawn"),
            ("consent_renewed", "Consent renewed"),
            ("notice_sent", "Information notice given"),
            ("void_note", "Voiding note"),
            ("other", "Other"),
        ],
        string="Evidence type",
        required=True,
        default="document",
    )
    note = fields.Text(
        string="Note",
        help="Description or notes about this evidence",
    )

    # Collection metadata
    collected_by_user_id = fields.Many2one(
        comodel_name="res.users",
        string="Collected by",
        default=lambda self: self.env.user,
    )
    collected_at = fields.Datetime(
        string="Collected on",
        default=fields.Datetime.now,
    )

    # =========================================================================
    # Technical/Forensic metadata (for Canadian court requirements - PIPEDA/Law 25)
    # =========================================================================
    ip_address = fields.Char(
        string="IP address",
        help="IP address at the time of the consent action",
    )
    user_agent = fields.Char(
        string="User agent",
        size=512,
        help="Browser user agent string",
    )
    # Additional forensic fields
    session_id = fields.Char(
        string="Session fingerprint",
        help="Fingerprint (SHA-256) of the visitor's session for this interaction. The "
             "session identifier itself is never kept: it would let whoever reads it take "
             "over the session.",
    )
    accept_language = fields.Char(
        string="Accepted language",
        help="Browser language preference header",
    )
    referer_url = fields.Char(
        string="Referrer URL",
        help="The URL the user came from",
    )
    request_method = fields.Char(
        string="Request method",
        help="HTTP method used (GET, POST)",
    )
    consent_action = fields.Selection(
        selection=[
            ("grant", "Granted"),
            ("refuse", "Refused"),
            ("withdraw", "Withdrawn"),
            ("renew", "Renewed"),
            ("view", "Viewed"),
            ("inform", "Informed"),
        ],
        string="Action performed",
        help="The specific consent action performed by the user",
    )
    access_type = fields.Selection(
        selection=[
            ("portal_authenticated", "Portal (authenticated)"),
            ("portal_public", "Portal (public link)"),
            ("email_link", "Email link"),
            ("api", "API"),
            ("manual", "Manual entry"),
        ],
        string="Access type",
        help="How the consent was accessed or submitted",
    )
    # Timestamp in UTC for legal precision
    timestamp_utc = fields.Char(
        string="Timestamp (UTC)",
        help="Precise UTC timestamp in ISO 8601 format",
    )
    # Integrity hash
    evidence_hash = fields.Char(
        string="Evidence hash",
        readonly=True,
        help="SHA-256 hash of the evidence data, for integrity verification",
    )
    # Snapshot of consent state at time of action
    consent_snapshot = fields.Text(
        string="Consent snapshot",
        help="JSON snapshot of the consent record at the time of the action",
    )

    # Digital signature of the PDF certificate
    digital_signature = fields.Text(
        string="Digital signature",
        readonly=True,
        help="RSA signature of the PDF certificate (base64)",
    )

    @api.depends("evidence_type", "collected_at")
    @api.depends_context("lang")
    def _compute_display_name(self):
        # Libellé TRADUIT : `.selection` rend la source (anglaise depuis 18.0.6.1.0).
        types = dict(self._fields["evidence_type"]._description_selection(self.env))
        for record in self:
            type_label = types.get(
                record.evidence_type, record.evidence_type
            )
            date_str = record.collected_at.strftime("%Y-%m-%d") if record.collected_at else ""
            record.display_name = f"{type_label} ({date_str})"

    #: What only the system records, from an HTTP request or a signature: never typed in.
    _SYSTEM_ONLY_AT_CREATION = ("evidence_hash", "digital_signature")

    @api.model_create_multi
    def create(self, vals_list):
        """Record a proof: who records it by hand is named, and the hash is the system's.

        * Anyone who may create a proof can do it (a note of a call, a scanned form): the
          integrity hash is then written as the system, since the write guard below
          refuses every change to an existing proof, the first hash included (until
          18.0.6.5.0 this made every creation by a user fail).
        * A proof created by a user says so: it is attributed to that user and marked
          "Manual entry", whatever the values sent. Only the system (the portal routes,
          the bridges) records a proof "by the public link" or in someone else's name.
        * The session identifier is never kept: a value that is not already a
          fingerprint is replaced by its fingerprint, whoever sends it (a bridge used to
          send the raw identifier).
        """
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            if vals.get("session_id"):
                vals["session_id"] = self._session_fingerprint(vals["session_id"])
            if not self.env.su:
                vals["collected_by_user_id"] = self.env.uid
                vals["access_type"] = "manual"
                for name in self._SYSTEM_ONLY_AT_CREATION:
                    vals.pop(name, None)
            prepared.append(vals)
        records = super().create(prepared)
        records.sudo()._compute_evidence_hash()
        return records

    # ------------------------------------------------------------------
    # A proof is not rewritten
    # ------------------------------------------------------------------
    #: What a user may still fill on an existing proof, and only while it is empty: the
    #: signed form found after the fact. Neither enters `evidence_hash`.
    _USER_FILLABLE = ("attachment_file", "attachment_filename")

    def write(self, vals):
        self._privacy_check_evidence_write(vals)
        return super().write(vals)

    def _privacy_check_evidence_write(self, vals):
        """Refuse any change to an existing proof, judged on values, at the ORM.

        Lifted only for the system (`env.su`): the certificate signed at creation, the
        anonymisation and the destruction primitives write that way. Never by a context
        key. Does not hold against a superuser, a `sudo()` in another module, or SQL.
        """
        if self.env.su:
            return
        for record in self:
            for name, new in vals.items():
                field = record._fields.get(name)
                if field is None:
                    continue
                if name in self._USER_FILLABLE:
                    if not record[name]:
                        continue
                elif field.type == 'many2one':
                    if (new or False) == (record[name].id or False):
                        continue
                elif field.type == 'datetime':
                    if fields.Datetime.to_datetime(new or None) == (record[name] or None):
                        continue
                elif field.type not in ('binary', 'many2many', 'one2many'):
                    if (new or False) == (record[name] or False):
                        continue
                raise UserError(self.env._(
                    'A proof of consent cannot be changed (%(field)s). Add a new proof '
                    'instead: both stay in the register.',
                    field=field._description_string(self.env)))

    @api.ondelete(at_uninstall=False)
    def _unlink_never_by_hand(self):
        if not self.env.su:
            raise UserError(self.env._(
                'A proof of consent cannot be deleted by hand. It leaves with its consent, '
                'through a destruction request, which leaves a certificate.'))

    @api.model
    def _session_fingerprint(self, sid):
        """What is kept of a visitor's session: a fingerprint, never the identifier."""
        if not sid:
            return False
        if str(sid).startswith("sha256:"):
            return sid
        return "sha256:" + hashlib.sha256(str(sid).encode()).hexdigest()[:40]

    def _compute_evidence_hash(self):
        """Generate SHA-256 hash of evidence data for integrity verification."""
        for record in self:
            hash_data = {
                "consent_id": record.consent_id.id,
                "evidence_type": record.evidence_type,
                "consent_action": record.consent_action,
                "collected_at": record.collected_at.isoformat() if record.collected_at else None,
                "timestamp_utc": record.timestamp_utc,
                "ip_address": record.ip_address,
                "user_agent": record.user_agent,
                "note": record.note,
            }
            hash_string = json.dumps(hash_data, sort_keys=True)
            record.evidence_hash = hashlib.sha256(hash_string.encode()).hexdigest()

    @api.model
    def _get_client_ip(self, httprequest):
        """Client IP for the evidence record — socket peer only.

        ⚠ This value is not a metric, it is EVIDENCE: it lands in
        ``privacy.consent.evidence.ip_address``, the record this module exists
        to produce under art. 14 of Law 25. Reading X-Forwarded-For / X-Real-IP
        (as this did) means the person consenting chooses the IP written to
        their own file — the public routes
        ``/privacy/consent/<id>/<token>/respond|withdraw|renew`` are
        unauthenticated, so nothing distinguishes a real address from a picked
        one, and the register loses its probative value.

        Odoo runs behind the proxy with ``proxy_mode = True``, so ProxyFix has
        already resolved ``remote_addr`` from a *trusted* hop count. If a
        deployment ever genuinely needs to traverse an extra proxy, do it with a
        configured trusted-proxy list, never by reading the header directly.
        """
        return httprequest.remote_addr

    @api.model
    def create_from_http_request(self, consent, action, note, request_obj, access_type="portal_public"):
        """Create evidence record with full forensic data from HTTP request.

        Args:
            consent: privacy.consent record
            action: 'grant', 'refuse', 'withdraw', 'renew', 'view'
            note: Description of the action
            request_obj: Odoo HTTP request object
            access_type: Type of access (portal_authenticated, portal_public, etc.)

        Returns:
            Created privacy.consent.evidence record
        """
        from datetime import datetime, timezone

        # Get HTTP request details
        httprequest = request_obj.httprequest

        # Get real client IP (handling reverse proxy)
        client_ip = self._get_client_ip(httprequest)

        # Create consent snapshot
        snapshot = {
            "id": consent.id,
            "status": consent.status,
            "purpose": consent.purpose_id.name if consent.purpose_id else None,
            "subject": consent.subject_partner_id.name if consent.subject_partner_id else None,
            "notice_version": consent.notice_version_id.id if consent.notice_version_id else None,
            "requested_at": consent.requested_at.isoformat() if consent.requested_at else None,
            "granted_at": consent.granted_at.isoformat() if consent.granted_at else None,
            "expires_at": consent.expires_at.isoformat() if consent.expires_at else None,
        }

        # Map action to evidence type
        evidence_type_map = {
            "grant": "consent_granted",
            "refuse": "consent_refused",
            "withdraw": "consent_withdrawn",
            "renew": "consent_renewed",
            "view": "portal_log",
        }

        vals = {
            "consent_id": consent.id,
            "evidence_type": evidence_type_map.get(action, "portal_log"),
            "consent_action": action,
            "note": note,
            "access_type": access_type,
            # Forensic data - use real client IP
            "ip_address": client_ip,
            # The header as received: the parsed object is falsy for an agent it does not
            # recognise (a mail client posting a one-click unsubscribe), and the proof
            # then kept nothing of it.
            "user_agent": (httprequest.headers.get("User-Agent") or "")[:512] or None,
            "session_id": self._session_fingerprint(getattr(request_obj.session, 'sid', None)),
            "accept_language": httprequest.headers.get("Accept-Language", "")[:255],
            "referer_url": httprequest.headers.get("Referer", "")[:512],
            "request_method": httprequest.method,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "consent_snapshot": json.dumps(snapshot, default=str),
            "collected_at": fields.Datetime.now(),
        }

        record = self.sudo().create(vals)
        # Generate signed PDF certificate for portal actions
        if action in ("grant", "refuse", "withdraw", "renew"):
            record._generate_signed_certificate()
        return record

    @api.model
    def _privacy_record_unsubscribe(self, consent, reason, when, request_obj=None):
        """The proof of a withdrawal made by unsubscribing.

        With the request of the gesture, the proof carries what is known of it: how the
        person came (signed in, or by the link of an email), the page, the IP address,
        the browser, the fingerprint of the session, and the signed certificate. Without
        one, only what the caller knows.
        """
        if request_obj is not None:
            return self.create_from_http_request(
                consent, "withdraw",
                "%s (%s)" % (reason, request_obj.httprequest.path),
                request_obj,
                access_type=("portal_authenticated" if request_obj.session.uid
                             else "email_link"))
        return self.sudo().create({
            "consent_id": consent.id,
            "evidence_type": "consent_withdrawn",
            "consent_action": "withdraw",
            "collected_at": when,
            "timestamp_utc": when.isoformat() + "Z",
            "note": reason,
        })

    def _generate_signed_certificate(self):
        """Generate a branded PDF certificate and digitally sign it.

        Uses the QWeb report engine to render the certificate, then signs
        the PDF content with an RSA key via the ``cryptography`` library.
        The signed PDF is stored on the evidence record's attachment fields.
        """
        self.ensure_one()
        try:
            report = self.env.ref(
                "privacy_consent.action_report_consent_certificate",
                raise_if_not_found=False,
            )
            if not report:
                _logger.warning("Consent certificate report not found")
                return

            # Render the PDF
            pdf_content, _content_type = self.env["ir.actions.report"].sudo()._render_qweb_pdf(
                report, self.ids
            )

            if not pdf_content:
                _logger.warning("Empty PDF generated for evidence %s", self.id)
                return

            # Sign the PDF content
            signature = self._sign_pdf(pdf_content)

            # Store on the evidence record
            action_label = {
                "grant": "Accord",
                "refuse": "Refus",
                "withdraw": "Retrait",
                "renew": "Renouvellement",
            }.get(self.consent_action, "Action")

            self.sudo().write({
                "attachment_file": base64.b64encode(pdf_content),
                "attachment_filename": (
                    f"Certificat_{action_label}_CONS-{self.consent_id.id}-{self.id}.pdf"
                ),
                "digital_signature": signature,
            })

        except Exception:
            _logger.exception("Failed to generate consent certificate for evidence %s", self.id)

    def _sign_pdf(self, pdf_content):
        """Sign PDF content with RSA private key.

        Returns the base64-encoded RSA signature.
        A server-level RSA key is auto-generated on first use and stored
        as a system parameter.
        """
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding, rsa

            # Get or generate signing key
            ICP = self.env["ir.config_parameter"].sudo()
            key_pem = ICP.get_param("privacy_consent.signing_key")

            if not key_pem:
                # Generate a new 2048-bit RSA key
                private_key = rsa.generate_private_key(
                    public_exponent=65537,
                    key_size=2048,
                )
                key_pem = private_key.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.PKCS8,
                    encryption_algorithm=serialization.NoEncryption(),
                ).decode()
                ICP.set_param("privacy_consent.signing_key", key_pem)

                # Also store the public key for verification
                pub_pem = private_key.public_key().public_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PublicFormat.SubjectPublicKeyInfo,
                ).decode()
                ICP.set_param("privacy_consent.signing_public_key", pub_pem)
            else:
                private_key = serialization.load_pem_private_key(
                    key_pem.encode(), password=None,
                )

            # Sign the PDF content
            signature = private_key.sign(
                pdf_content,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH,
                ),
                hashes.SHA256(),
            )

            return base64.b64encode(signature).decode()

        except Exception:
            _logger.exception("Failed to sign PDF")
            return None

    def _privacy_anonymize(self):
        """Une preuve de consentement : le fichier, la note et les traces techniques.

        L'adresse IP, l'agent utilisateur, la langue acceptée et
        la provenance sont des renseignements personnels à part entière : la
        version d'avant ne vidait que le fichier et la note, par la branche
        inline de `_execute_destruction`.

        🔴 **`consent_snapshot` et `digital_signature`**. L'instantané est un JSON écrit par
        `create_from_http_request`, et il porte `"subject":
        consent.subject_partner_id.name` : le NOM de la personne, en clair, dans
        le champ que la version d'avant laissait intact. C'est l'argument qui
        fait REFUSER l'anonymisation d'un `privacy.consent` (son sujet reste
        désigné), appliqué à sa preuve avec la conclusion inverse. La signature
        RSA du PDF, elle, scelle un document qui nommait la personne : la garder
        sans son document n'atteste plus rien.

        ⚠ Aucun des deux n'entre dans `evidence_hash` (il porte le
        consentement, le type, les horodatages, l'IP, l'agent et la note) : les
        vider ne casse pas une empreinte que l'anonymisation ne périmerait pas
        déjà.
        """
        self.ensure_one()
        vals = {}
        for champ in ("attachment_file", "attachment_filename", "ip_address",
                      "user_agent", "session_id", "accept_language",
                      "referer_url", "consent_snapshot", "digital_signature"):
            if champ in self._fields:
                vals[champ] = False
        if "note" in self._fields:
            vals["note"] = _("[ANONYMIZED on %s]", fields.Date.today())
        self.sudo().write(vals)
        return sorted(vals)
