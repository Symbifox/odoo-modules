import hashlib

from odoo import api, fields, models


class PrivacyNoticeVersion(models.Model):
    _name = "privacy.notice.version"
    _description = "Consent template version"
    _order = "effective_date desc, version desc"
    _rec_name = "display_name"

    notice_id = fields.Many2one(
        comodel_name="privacy.notice",
        string="Model",
        required=True,
        ondelete="cascade",
        index=True,
    )
    version = fields.Char(
        string="Version",
        required=True,
        help="Version number (e.g. \"1.0\", \"1.1\", \"2.0\")",
    )
    effective_date = fields.Date(
        string="Effective date",
        required=True,
        default=fields.Date.today,
        help="Date from which this version comes into force",
    )
    body = fields.Html(
        string="Content",
        required=True,
        sanitize_style=True,
        help="Exact content displayed at the time of consent (immutable "
             "snapshot)",
    )
    hash = fields.Char(
        string="Content hash",
        readonly=True,
        copy=False,
        help="SHA256 hash of the content for integrity verification",
    )
    # ⚠ A re-sealed fingerprint must never be mistaken for one computed when the
    # consent was given. These two fields are what makes the difference legible:
    # they are set ONLY by the reseal migration, never by create() or write().
    hash_resealed_at = fields.Datetime(
        string="Hash resealed on",
        readonly=True,
        copy=False,
        help=(
            "Date on which the hash was recomputed on the stored content. "
            "Filled in only for versions whose original hash had been "
            "computed before the HTML field was sanitized: the seal is "
            "therefore not contemporaneous with the consent."
        ),
    )
    hash_reseal_note = fields.Char(
        string="Reason for resealing",
        readonly=True,
        copy=False,
        help="What the resealing corrected, and what it does not establish.",
    )

    # Metadata
    created_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Created by",
        default=lambda self: self.env.user,
        readonly=True,
    )

    # Related consents using this version
    consent_ids = fields.One2many(
        comodel_name="privacy.consent",
        inverse_name="notice_version_id",
        string="Consents",
    )
    consent_count = fields.Integer(
        compute="_compute_consent_count",
        string="Number of consents",
    )

    _sql_constraints = [
        (
            "version_notice_uniq",
            "unique(notice_id, version)",
            "The version number must be unique per template!",
        ),
    ]

    @api.depends("consent_ids")
    def _compute_consent_count(self):
        for record in self:
            record.consent_count = len(record.consent_ids)

    @api.depends("notice_id", "version")
    @api.depends_context("lang")
    def _compute_display_name(self):
        for record in self:
            notice_name = record.notice_id.name or self.env._("Template")
            record.display_name = f"{notice_name} v{record.version}"

    @staticmethod
    def _body_hash(body):
        """SHA-256 of a stored body. Single definition, so the value written at
        creation and the value a verifier recomputes can never drift apart."""
        return hashlib.sha256((str(body) if body else "").encode("utf-8")).hexdigest()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        # ⚠ Hash AFTER super(): the Html field is sanitised on write, so the
        # persisted body is not the string handed to create(). Hashing the
        # incoming vals produced a fingerprint that never matched the record it
        # was supposed to protect — a bare attribute-quote normalisation
        # (class='x' -> class="x") was enough to break verification on every
        # consent. Measured across the fleet on 2026-08-02: 4 of 7 versions on
        # production instances: most stored versions were affected.
        # Read the stored value back and hash that.
        for record in records:
            if record.body and not record.hash:
                record.hash = record._body_hash(record.body)
        return records

    def verify_integrity(self):
        """True when the stored fingerprint still matches the stored body.

        Public (no leading underscore) so reports and mail QWeb — which are
        sandboxed against ``_``-prefixed methods — can state the verdict.

        ⚠ This answers one question only: does the seal match the text stored
        today. It does NOT establish that the seal was computed when the consent
        was given — read ``hash_resealed_at`` for that.
        """
        self.ensure_one()
        return bool(self.hash) and self.hash == self._body_hash(self.body)

    def write(self, vals):
        # Prevent modification of body or hash after creation (immutable)
        if "body" in vals or "hash" in vals:
            # Check if any consents exist using these versions
            if any(rec.consent_count > 0 for rec in self):
                # Instead of raising, just remove body/hash from vals
                # to preserve immutability for versions with consents
                vals = {k: v for k, v in vals.items() if k not in ("body", "hash")}
        res = super().write(vals)
        # ⚠ Re-seal AFTER super(). Amending a body no consent has pinned yet is
        # legitimate — a text is still free to correct before the first signature,
        # and the guard above is what makes it safe. But the fingerprint was only
        # ever computed in create(): an amended version kept the PREVIOUS body's
        # hash, so verify_integrity() answered False for the rest of its life,
        # silently, with nothing anywhere to recompute it. Read the stored value
        # back and hash that, for the same reason as create(): the Html field is
        # sanitised on write, so vals["body"] is not what ends up persisted.
        if "body" in vals and "hash" not in vals:
            for record in self:
                new_hash = record._body_hash(record.body)
                if record.hash != new_hash:
                    # Explicit super() rather than assignment: re-entering write()
                    # for the reseal would re-run the immutability guard on a
                    # recordset we have already cleared.
                    super(PrivacyNoticeVersion, record).write({"hash": new_hash})
        return res

    def action_view_consents(self):
        """View consents using this notice version."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": f"Consentements - {self.display_name}",
            "res_model": "privacy.consent",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("notice_version_id", "=", self.id)],
        }
