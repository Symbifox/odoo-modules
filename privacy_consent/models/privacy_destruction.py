import hashlib
import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

from . import privacy_destruction_ops as destruction_ops

_logger = logging.getLogger(__name__)


class PrivacyDestructionRequest(models.Model):
    """Demande de destruction de données (Art. 23 LPRPSP).

    Gère la destruction de :
    - Enregistrements de consentement (anonymisation/archivage)
    - Documents classifiés contenant des RP
    - Identifiants de projet (effacement sécurisé) - si project_knowledge_matrix est installé,
      et SEULEMENT pour une demande de droit à l'effacement
    - Données Nextcloud (activité pour suppression manuelle), même condition
    """

    _name = "privacy.destruction.request"
    _description = "Data destruction request"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "scheduled_date, id"
    _rec_name = "certificate_number"

    # Request type
    request_type = fields.Selection(
        selection=[
            ("consent", "Consent"),
            ("document", "Document"),
            ("erasure_right", "Right to erasure"),
            ("campaign", "Campaign"),
        ],
        string="Request type",
        default="consent",
        required=True,
        tracking=True,
    )

    consent_id = fields.Many2one(
        comodel_name="privacy.consent",
        string="Consent",
        required=False,
        # 🔴 `set null`, PAS `cascade`. Tant que « Suppression » se contentait
        # d'archiver, le consentement n'était jamais supprimé et la cascade ne
        # se déclenchait pas. Depuis la 18.0.5.0.0 elle se déclencherait, et elle
        # emporterait la demande de destruction elle-même — au beau milieu de
        # `action_execute`, donc AVANT l'écriture de l'état, la génération du
        # certificat et l'entrée au registre. La destruction aurait lieu et
        # effacerait sa propre trace.
        #
        # La demande est la pièce d'audit de la destruction : elle doit
        # survivre à ce qu'elle détruit. Le lien tombe à NULL, et
        # `consent_snapshot` (voir `action_execute`) garde le nom.
        ondelete="set null",
        index=True,
    )
    policy_id = fields.Many2one(
        comodel_name="privacy.retention.policy",
        string="Retention policy",
        required=False,
        ondelete="restrict",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Person concerned",
        store=True,
        index=True,
        tracking=True,
    )
    purpose_id = fields.Many2one(
        related="consent_id.purpose_id",
        string="Purpose",
        store=True,
    )

    # Document destruction fields
    classification_ids = fields.Many2many(
        comodel_name="privacy.document.classification",
        string="Classified documents",
        help="Documents containing PI to destroy",
    )
    retention_calendar_id = fields.Many2one(
        comodel_name="privacy.retention.calendar",
        string="Retention rule",
        help="Applicable retention schedule rule",
    )
    campaign_id = fields.Many2one(
        comodel_name="privacy.destruction.campaign",
        string="Campaign",
        ondelete="set null",
    )
    register_entry_ids = fields.One2many(
        comodel_name="privacy.destruction.register",
        inverse_name="destruction_request_id",
        string="Register entries",
    )
    document_count = fields.Integer(
        string="Targeted documents",
        compute="_compute_document_count",
    )

    # Schedule
    trigger_date = fields.Datetime(
        string="Trigger date",
        required=True,
        help="Start date of the retention period (expiry or withdrawal)",
    )
    scheduled_date = fields.Date(
        string="Scheduled destruction date",
        required=True,
        index=True,
        help="Date on which the destruction must be carried out",
    )

    # State
    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("executed", "Executed"),
            ("cancelled", "Cancelled"),
        ],
        string="State",
        default="pending",
        required=True,
        tracking=True,
        index=True,
    )

    # Approval. Written by the approval itself, never by hand: the
    # destruction register reads them, where it used to read whoever was executing.
    approved_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Approved by",
        readonly=True,
        copy=False,
        tracking=True,
        # The account that approved a destruction is not deleted from under its approval.
        ondelete="restrict",
        help="The person who approved this request. Written by the approval; the "
             "destruction register reads it.",
    )
    approved_at = fields.Datetime(
        string="Approved on",
        readonly=True,
        copy=False,
    )
    # 🔴 The method is part of what is approved: it is frozen by the
    # approval and the execution reads it here, not on the policy or the rule, which
    # anyone who may write them could change between the approval and the execution.
    approved_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymization"),
            ("delete", "Deletion"),
            ("secure_wipe", "Secure erasure"),
            ("archive", "Archiving"),
            ("manual", "Manual"),
        ],
        string="Approved method",
        readonly=True,
        copy=False,
        tracking=True,
        help="The destruction method as it stood when the request was approved. The "
             "execution applies this one.",
    )
    planned_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymization"),
            ("delete", "Deletion"),
            ("secure_wipe", "Secure erasure"),
            ("archive", "Archiving"),
            ("manual", "Manual"),
        ],
        string="Method",
        compute="_compute_planned_method",
        help="The method this request will apply: the one of its retention policy or of "
             "its retention rule. A right-to-erasure request deletes when no valid "
             "anonymization assessment covers what it targets.",
    )
    method_notice = fields.Text(
        string="About the method",
        compute="_compute_planned_method",
    )
    # The proof stays while it still justifies something.
    justification_hold = fields.Text(
        string="Consent still needed for",
        compute="_compute_justification_hold",
        help="What the targeted consent still justifies. While this is not empty, the "
             "consent and its evidence cannot be deleted, by this request or by any "
             "other path: a request that targets nothing else is put on hold, and a "
             "right-to-erasure request destroys the rest and keeps them.",
    )
    job_block_logged = fields.Char(
        string="Hold recorded in the thread",
        readonly=True,
        copy=False,
        help="Why the scheduled job last left this request alone. The reason is written "
             "to the thread once, not at every run.",
    )
    hold_activity_id = fields.Many2one(
        comodel_name="mail.activity",
        string="Task that tells of the hold",
        readonly=True,
        copy=False,
        ondelete="set null",
        help="The task by which the privacy officer was told, once, that this request is "
             "on hold. It is removed the day the hold lifts.",
    )

    # Execution
    # `copy=False` on the four of them: the copy of an executed
    # request is a new request, which nobody has executed and nothing has certified.
    executed_at = fields.Datetime(
        string="Executed on",
        tracking=True,
        copy=False,
    )
    executed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Executed by",
        tracking=True,
        copy=False,
    )
    destruction_method_used = fields.Selection(
        selection=[
            ("anonymize", "Anonymized"),
            ("delete", "Deleted"),
            ("secure_wipe", "Secure erasure"),
            ("archive", "Archived"),
            ("manual", "Manual"),
        ],
        string="Method used",
        copy=False,
    )

    # Certificate
    certificate_number = fields.Char(
        string="Certificate number",
        readonly=True,
        copy=False,
        index=True,
    )
    verification_hash = fields.Char(
        string="Verification hash",
        readonly=True,
        copy=False,
        help="SHA-256 hash for verifying the integrity of the certificate",
    )
    certificate_content = fields.Text(
        string="Certified content",
        readonly=True,
        copy=False,
        help="Exact string on which the verification hash was computed. "
             "Without it, the hash shown on the certificate cannot be "
             "recomputed.",
    )

    # Résultat RÉEL de l'exécution.
    # ⚠ Ne jamais reconstruire ce qui a été détruit depuis `classification_ids` :
    # une destruction réussie ARCHIVE la classification, donc le many2many ne rend
    # plus que les documents SAUTÉS. Le certificat listait exactement l'inverse de
    # la vérité. Ces deux champs figent le résultat au moment de l'exécution.
    destroyed_classification_ids = fields.Many2many(
        comodel_name="privacy.document.classification",
        relation="privacy_destruction_destroyed_cls_rel",
        column1="request_id",
        column2="classification_id",
        string="Documents actually destroyed",
        readonly=True,
        copy=False,
        context={"active_test": False},
    )
    skipped_classification_ids = fields.Many2many(
        comodel_name="privacy.document.classification",
        relation="privacy_destruction_skipped_cls_rel",
        column1="request_id",
        column2="classification_id",
        string="Documents not destroyed",
        readonly=True,
        copy=False,
        context={"active_test": False},
        help="Targeted documents that the execution could not destroy "
             "(missing model, insufficient rights, record already "
             "deleted).",
    )
    destroyed_count = fields.Integer(
        string="Destroyed documents",
        readonly=True,
        copy=False,
    )
    skipped_count = fields.Integer(
        string="Skipped documents",
        readonly=True,
        copy=False,
    )
    # Parmi les sautés, ceux qui sont restés pour une raison qui se
    # LÈVE (aucune évaluation d'anonymisation valide ; un consentement gardé comme preuve).
    # Une exécution qui n'a rien détruit et qui en compte un ne se ferme pas « exécutée ».
    held_back_count = fields.Integer(
        string="Documents held back",
        readonly=True,
        copy=False,
        help="Among the skipped documents, those left in place for a reason that can be "
             "lifted: no valid anonymization assessment, or a consent kept as proof.",
    )
    execution_log = fields.Text(
        string="Execution log",
        readonly=True,
        copy=False,
        help="What the execution actually did, line by line, including "
             "failures.",
    )
    # 🔴 Le journal dit tout, y compris les refus ; celui-ci ne garde que
    # ce qui a VRAIMENT été détruit ou anonymisé. `action_execute` refuse de
    # certifier quand il est vide : un certificat de destruction qui ne détruit
    # rien est faux, et le registre ne se corrige pas.
    applied_effects = fields.Text(
        string="Actual effects",
        readonly=True,
        copy=False,
        help="What was actually destroyed or anonymized. Empty = nothing "
             "to certify.",
    )
    anonymized_fields = fields.Char(
        string="Anonymized fields (consent)",
        readonly=True,
        copy=False,
        help="Fields cleared by the anonymization of the targeted "
             "consent. Carried over by the register as \"Destroyed "
             "items\", under a partial scope.",
    )
    # 🔴 La portée partielle promise
    # ne s'écrivait QUE depuis le consentement, dont l'anonymiseur lève
    # toujours. Donc aucune demande n'écrivait jamais de portée partielle :
    # cinq pièces jointes anonymisées donnaient une entrée en portée
    # « entière ». Les champs vidés sur les DOCUMENTS se relèvent maintenant
    # aussi, modèle par modèle.
    document_anonymized_fields = fields.Char(
        string="Anonymized fields (documents)",
        readonly=True,
        copy=False,
        help="What the anonymization removed from the classified "
             "documents, by model. Carried over by the register as "
             "\"Destroyed items\".",
    )
    # 🔴 Le certificat nommait « Enregistrement de
    # consentement » dans les catégories détruites dès qu'un consentement était
    # VISÉ, sans égard à ce qui lui était arrivé. Ces deux champs disent ce qui
    # a été fait, et ce qui a été refusé, et le certificat les lit.
    consent_applied = fields.Char(
        string="Effect on the consent",
        readonly=True,
        copy=False,
        help="What the execution actually did to the targeted consent. "
             "Empty = nothing, so the certificate does not count it as "
             "destroyed.",
    )
    consent_refused_reason = fields.Text(
        string="Consent not destroyed, reason",
        readonly=True,
        copy=False,
        help="Why the targeted consent lost nothing: reasoned refusal by "
             "its anonymizer, or a method that removes nothing "
             "(archiving). Printed on the certificate, \"NOT DESTROYED\" "
             "section.",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        store=True,
    )

    notes = fields.Text(string="Notes")

    # External data destruction tracking
    # ⚠ Written by a right-to-erasure execution only, and reset at the start of
    # every execution. The certificate and the register read them.
    credentials_destroyed = fields.Integer(
        string="Credentials destroyed",
        default=0,
        readonly=True,
        copy=False,
        help="Number of project credentials securely erased",
    )
    nextcloud_activity_id = fields.Many2one(
        comodel_name="mail.activity",
        string="Nextcloud deletion activity",
        readonly=True,
        copy=False,
        help="Activity created for the manual deletion of the Nextcloud folder",
    )
    nextcloud_folder_path = fields.Char(
        string="Nextcloud folder path",
        readonly=True,
        copy=False,
        help="Path to the client folder in Nextcloud, for deletion",
    )

    def _compute_document_count(self):
        for record in self:
            record.document_count = len(record.classification_ids)

    @api.onchange("consent_id")
    def _onchange_consent_id(self):
        """Auto-fill partner from consent."""
        if self.consent_id and self.consent_id.subject_partner_id:
            self.partner_id = self.consent_id.subject_partner_id

    # Valid state transitions (from → allowed to states).
    # Enforced in write() so direct ORM writes cannot skip approval/execution.
    # ⚠ "approved" → "pending" sends a request back to be changed and
    # approved again; that return empties the approval (see `write`).
    _STATE_TRANSITIONS = {
        "pending": {"approved", "cancelled"},
        "approved": {"executed", "cancelled", "pending"},
        "executed": set(),
        "cancelled": set(),
    }

    # Who approved, when, and which method. Written by the approval.
    _APPROVAL_FIELDS = ("approved_by_id", "approved_at", "approved_method")

    # 🔴 What an approval covers, in ONE place: the target of the
    # request and how it is destroyed. On an approved request a write of any of these is
    # refused: without this, someone who may write a request changed its consent, its
    # person and its type after the approval, and the scheduled job destroyed what nobody
    # had approved under the name of the person who had approved something else. The method
    # itself is `approved_method`, written by the approval and by nothing else.
    _APPROVAL_COVERS = (
        "consent_id", "partner_id", "request_type", "classification_ids",
        "policy_id", "retention_calendar_id", "company_id",
    )

    # Where the default of a right-to-erasure request is set (see `_privacy_erasure_fallback`).
    _ERASURE_FALLBACK_KEY = "privacy_consent.erasure_method_without_assessment"

    def _privacy_is_system(self):
        """True for the system account itself. NOT for `sudo()`, which lifts the access
        rights and keeps the person: any server-side code can take it."""
        return self.env.uid == SUPERUSER_ID

    def _privacy_refuse_hand_written_approval(self, vals_list, creating=False):
        """Only the approval says who approved, when and which method.

        `readonly` holds on the screen only: without this, anyone who may write a request
        could, by RPC, name another person as its approver, and the sealed register would
        repeat it.
        """
        # On a write, the key alone is refused: emptying the approver erases who approved.
        # On a create, only a value is: an empty one names nobody, and `create` itself
        # leaves one in the caller's dict (see below).
        if any((vals.get(name) if creating else name in vals)
               for vals in vals_list for name in self._APPROVAL_FIELDS):
            raise UserError(self.env._(
                "The approver and the approval date of a destruction request are "
                "written by the approval itself: they cannot be set by hand."))

    def _privacy_check_approver(self):
        """Who may approve: a privacy manager or officer, in person.

        🔴 The group is read on the PERSON (`self.env.user`), not on the
        access rights: `with_user(someone).sudo()` lifted them, and the approval of someone
        who may approve nothing was recorded under their name. Only the system account
        itself goes without the group, and `_privacy_check_approval` says what it may approve.

        ⚠ "Who submits does not approve" is NOT built: in a small organisation one person
        often holds both roles. It would be added here, and in `_privacy_check_approval` for the request
        (`request.create_uid` against `self.env.user`).
        """
        if self._privacy_is_system():
            return
        if not self.env.user.has_group("privacy_consent.group_privacy_manager"):
            raise UserError(
                self.env._('Only a privacy manager or officer can approve a destruction request.')
            )

    def _privacy_check_approval(self):
        """Everything an approval has to pass, by the button, by a direct write or at birth.

        🔴 These refusals lived in `action_approve` only: a direct write
        of ``state = 'approved'`` skipped them, approved a request on hold and approved a
        second request on documents that an approved one already targeted.
        """
        self._privacy_check_approver()
        system = self._privacy_is_system()
        for request in self:
            # The system account approves what the system submitted, nothing else: an
            # approval is a person's decision (Loi 25 accountability).
            if system and request.create_uid and request.create_uid.id != SUPERUSER_ID:
                raise UserError(self.env._(
                    "Request %(num)s was submitted by a person: the system account does "
                    "not approve it. A privacy manager or the privacy officer does.",
                    num=request.certificate_number or request.id))
            # The proof does not leave before what it justifies.
            hold = request._privacy_hold_reason()
            if hold:
                raise UserError(self.env._(
                    "Request %(num)s cannot be approved: the consent it targets is "
                    "still the proof for %(what)s. The consent and its evidence stay "
                    "until what they justify is destroyed.",
                    num=request.certificate_number or request.id, what=hold))
            # Prevent two approved requests targeting the same classified documents
            if request.classification_ids:
                conflicting = self.search([
                    ("id", "!=", request.id),
                    ("state", "=", "approved"),
                    ("classification_ids", "in", request.classification_ids.ids),
                ], limit=1)
                if conflicting:
                    raise UserError(
                        self.env._('An already approved request (%(num)s) targets one or more of these documents. Execute or cancel it before approving this one.', num=conflicting.certificate_number)
                    )

    def write(self, vals):
        """Enforce valid state transitions (Art. 3.2 LPRPSP accountability)."""
        self._privacy_refuse_hand_written_approval([vals])
        new_state = vals.get("state")
        # 🔴 The flag is honoured for the system account only. A
        # caller sets its own context: by RPC, a privacy manager moved an executed request
        # back to "approved" with it.
        skip = self.env.context.get("skip_state_validation") and self._privacy_is_system()
        if "state" in vals and not skip:
            for record in self:
                allowed = self._STATE_TRANSITIONS.get(record.state, set())
                if new_state != record.state and new_state not in allowed:
                    raise UserError(
                        self.env._('Invalid state transition: "%(old)s" → "%(new)s". Use the approve, execute and cancel actions.', old=record.state, new=new_state)
                    )
        if any(name in vals for name in self._APPROVAL_COVERS):
            if new_state == "approved":
                # The refusals of an approval read the request as it stands: the target
                # is written first, the approval is given after.
                raise UserError(self.env._(
                    "A request is changed first and approved after: an approval covers "
                    "what the request says when it is given."))
            if new_state != "pending":
                for record in self:
                    if record.state == "approved":
                        raise UserError(self.env._(
                            "Request %(num)s is approved: what its approval covers (the "
                            "consent, the person concerned, the request type, the "
                            "targeted documents, the retention policy, the retention "
                            "rule, the company) cannot be changed. Send the request back "
                            "to pending, change it, then have it approved again.",
                            num=record.certificate_number or record.id))
        if new_state == "approved":
            # The approval, by the button or by a direct write: whoever moves the request
            # to "approved" is its approver, at that moment, for the method it has at that
            # moment. The stamp is added HERE, after the refusal above has read what the
            # caller sent.
            fresh = self.filtered(lambda r: r.state != "approved")
            if fresh:
                fresh._privacy_check_approval()
                now = fields.Datetime.now()
                for request in fresh:
                    super(PrivacyDestructionRequest, request).write(dict(
                        vals,
                        approved_by_id=self.env.user.id,
                        approved_at=now,
                        approved_method=request._privacy_resolve_method(),
                    ))
                # An approval went through: nothing holds these requests any more.
                fresh._privacy_drop_hold_task()
            if self - fresh:
                super(PrivacyDestructionRequest, self - fresh).write(vals)
            return True
        if new_state == "pending":
            # Sent back to pending: the approval covered the request as it was. It is
            # emptied, and the thread keeps who had given it.
            back = self.filtered(lambda r: r.state == "approved")
            if back:
                former = {r.id: (r.approved_by_id.name or "", r.approved_at or "") for r in back}
                super(PrivacyDestructionRequest, back).write(dict(
                    vals, approved_by_id=False, approved_at=False, approved_method=False))
                for request in back:
                    # `_message_log` notifies nobody.
                    request._message_log(body=self.env._(
                        "Sent back to pending by %(user)s. The approval given by "
                        "%(approver)s on %(date)s no longer holds: the request must be "
                        "approved again.",
                        user=self.env.user.name, approver=former[request.id][0],
                        date=former[request.id][1]))
                if self - back:
                    super(PrivacyDestructionRequest, self - back).write(vals)
                return True
        res = super().write(vals)
        if new_state in ("executed", "cancelled"):
            self._privacy_drop_hold_task()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        """Generate certificate number on creation and auto-fill partner."""
        self._privacy_refuse_hand_written_approval(vals_list, creating=True)
        for vals in vals_list:
            # Explicit values: a `default_approved_by_id` in the caller's context would
            # otherwise fill what the refusal above only reads in `vals`.
            vals.update(approved_by_id=False, approved_at=False, approved_method=False)
            if not vals.get("certificate_number"):
                vals["certificate_number"] = self.env["ir.sequence"].next_by_code(
                    "privacy.destruction.request"
                ) or "DEST-NEW"
            # Auto-fill partner from consent if not provided
            if not vals.get("partner_id") and vals.get("consent_id"):
                consent = self.env["privacy.consent"].browse(vals["consent_id"])
                if consent.exists() and consent.subject_partner_id:
                    vals["partner_id"] = consent.subject_partner_id.id
            # Auto-fill company from consent if not provided
            if not vals.get("company_id") and vals.get("consent_id"):
                consent = self.env["privacy.consent"].browse(vals["consent_id"])
                if consent.exists() and consent.company_id:
                    vals["company_id"] = consent.company_id.id
        requests = super().create(vals_list)
        # 🔴 The RECORDS are judged, not the values. A state can come
        # from a context default (`default_state`), which `vals` does not show.
        if not self._privacy_is_system() and requests.filtered(lambda r: r.state == "executed"):
            raise UserError(self.env._(
                "A destruction request is not created already executed: it is executed "
                "by its \"Execute destruction\" action, which destroys, certifies and "
                "writes the register."))
        # Born approved: its author is its approver, and it passes what any approval passes.
        born_approved = requests.filtered(lambda r: r.state == "approved")
        if born_approved:
            born_approved._privacy_check_approval()
            now = fields.Datetime.now()
            for request in born_approved:
                super(PrivacyDestructionRequest, request).write({
                    "approved_by_id": self.env.user.id,
                    "approved_at": now,
                    "approved_method": request._privacy_resolve_method(),
                })
        return requests

    def _compute_display_name(self):
        for record in self:
            record.display_name = record.certificate_number or f"Demande #{record.id}"

    # ------------------------------------------------------------------
    # The proof does not leave before what it justifies
    # ------------------------------------------------------------------

    def _privacy_hold_reason(self):
        """Why this request may not go ahead yet: what its consent still justifies. Or ''.

        Only for a request whose SOLE object is the consent: a "consent" request, and a
        right-to-erasure request that targets no document and no project credential
        (before, that one was executed, destroyed nothing, raised, and came back as a
        failure every day). A right-to-erasure request that has something else to destroy
        goes ahead, and its consent step keeps the consent (see `_execute_destruction`).
        Document and campaign requests have no consent step; a consent they classify as a
        document is refused by its own `unlink()` and logged as held.
        """
        self.ensure_one()
        consent = self.consent_id
        if not consent:
            return ""
        if self.request_type == "erasure_right":
            if self.classification_ids or self._privacy_partner_credentials(self.partner_id):
                return ""
        elif self.request_type != "consent":
            return ""
        # `sudo()`: what a consent justifies lives in other applications, whose access
        # rights are not those of the privacy groups.
        return consent.sudo()._privacy_justification_summary()

    def _compute_justification_hold(self):
        for request in self:
            hold = ""
            if request.consent_id and request.state in ("pending", "approved"):
                hold = request.consent_id.sudo()._privacy_justification_summary()
            request.justification_hold = hold or False

    # ------------------------------------------------------------------
    # The method, as it will be approved
    # ------------------------------------------------------------------

    def _privacy_base_method(self):
        """The method the request names: its policy's, else its retention rule's, else the
        historical default."""
        self.ensure_one()
        if self.policy_id:
            return self.policy_id.destruction_method
        if self.retention_calendar_id:
            return self.retention_calendar_id.destruction_method or "delete"
        return "anonymize"

    def _privacy_erasure_fallback(self):
        """``(method, uncovered models)`` when this right-to-erasure request cannot anonymize
        what it targets; None when the question does not arise.

        🔴 A right-to-erasure request anonymizes by default, an
        anonymization asks for a valid assessment since this train, and none exists the day
        of the upgrade: every document was skipped, the consent refused its own
        anonymization, and the request closed "executed" with a certificate for nothing.
        Such a request now DELETES, and its form says so before the approval.

        It anonymizes only when every targeted model is covered by a valid assessment: a
        request applies one method, and a document left for lack of an assessment is a
        right to erasure half honoured. With no classified document at all, what is left
        to destroy is the consent, which cannot be anonymized.

        ⚠ Where this default is set: the system parameter
        ``privacy_consent.erasure_method_without_assessment``. Absent, or any value but
        "anonymize": delete. "anonymize": the request keeps anonymizing, destroys nothing
        without an assessment, and its execution is refused until one is approved.
        """
        self.ensure_one()
        if self.request_type != "erasure_right" or self._privacy_base_method() != "anonymize":
            return None
        Assessment = self.env["privacy.anonymization.assessment"]
        company = self.company_id or self.env.company
        targeted = sorted({c.res_model for c in self.classification_ids if c.res_model})
        uncovered = [name for name in targeted
                     if not Assessment._privacy_valid_for(name, company=company)]
        if targeted and not uncovered:
            return None
        setting = self.env["ir.config_parameter"].sudo().get_param(
            self._ERASURE_FALLBACK_KEY, "delete")
        return ("anonymize" if setting == "anonymize" else "delete", uncovered)

    def _privacy_resolve_method(self):
        """The method this request applies as it stands now. Frozen by the approval."""
        self.ensure_one()
        fallback = self._privacy_erasure_fallback()
        return fallback[0] if fallback else self._privacy_base_method()

    def _privacy_method_notice(self):
        """What the person who approves has to know about the method, or ''."""
        self.ensure_one()
        _ = self.env._
        fallback = self._privacy_erasure_fallback()
        if self.state == "pending" and fallback:
            method, uncovered = fallback
        elif (self.state == "approved" and self.approved_method == "delete"
              and self.request_type == "erasure_right"
              and self._privacy_base_method() == "anonymize"):
            method, uncovered = "delete", (fallback[1] if fallback else [])
        else:
            return ""
        Model = self.env["ir.model"].sudo()
        labels = ", ".join(Model._get(name).name or name for name in uncovered)
        if method != "delete":
            return _(
                "No valid anonymization assessment covers what this request targets "
                "(%(models)s): nothing will be anonymized, and the execution will be "
                "refused until an anonymization assessment is approved.",
                models=labels or _("a consent, which cannot be anonymized"))
        if uncovered:
            return _(
                "No valid anonymization assessment covers these documents (%(models)s): "
                "they will be DELETED, not anonymized. To anonymize them, have an "
                "anonymization assessment approved first, then approve this request.",
                models=labels)
        return _(
            "This request targets no classified document, and a consent cannot be "
            "anonymized: what it targets will be DELETED, not anonymized.")

    # ⚠ The method also depends on what no field of the request says: the anonymization
    # assessments and one system parameter. The form reads it fresh at each load; the
    # approval does not read this field, it resolves the method itself.
    @api.depends("state", "approved_method", "destruction_method_used", "request_type",
                 "policy_id.destruction_method", "retention_calendar_id.destruction_method",
                 "classification_ids", "company_id")
    def _compute_planned_method(self):
        for request in self:
            if request.state == "executed":
                method = request.destruction_method_used
            elif request.state == "cancelled":
                method = False
            else:
                method = request.approved_method or request._privacy_resolve_method()
            request.planned_method = method or False
            request.method_notice = request._privacy_method_notice() or False

    def action_back_to_pending(self):
        """Send an approved request back to pending, to change it and approve it again."""
        for request in self:
            if request.state != "approved":
                raise UserError(self.env._('Only approved requests can be sent back to pending.'))
            request.write({"state": "pending"})
        return True

    def _privacy_job_block(self):
        """Why the scheduled job leaves this request alone today: ``(kind, text)`` or None."""
        self.ensure_one()
        hold = self._privacy_hold_reason()
        if hold:
            return ("hold", self.env._(
                "Request on hold: the consent it targets is still the proof for %s. No "
                "approval is asked for and nothing is executed until what it justifies "
                "is destroyed.", hold))
        if self.state == "approved" and not self.approved_by_id:
            return ("approver", self.env._(
                "Request not executed: it has no recorded approver (it was approved "
                "before approvals were recorded, or its approval could not be "
                "attributed to a person). Send it back to pending and have it approved "
                "again."))
        return None

    def _privacy_note_job_block(self, block):
        """Write the reason to the thread ONCE, not at every run. Clear it when it lifts.

        `_message_log` notifies nobody: the reason is there for whoever opens the request.

        🔴 A HOLD also tells the privacy officer, by ONE task. Nobody
        was told, and a request on hold is a consent that stays on file past its term: the
        person in charge has to know it and why. The task is removed the day the hold
        lifts, and the approval task takes over. When nobody can be told, nothing is
        recorded: the note and the task come at the first run after an officer is named.
        """
        self.ensure_one()
        kind = block[0] if block else False
        if (self.job_block_logged or False) == kind:
            return
        if kind == "hold":
            user = self._privacy_responsible_user(self, operation="read")
            if not user:
                _logger.warning(
                    "privacy.destruction.request %s is on hold and nobody can be told: "
                    "name a privacy officer", self.id)
                return
            self.hold_activity_id = self.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=self.env._("Destruction request on hold"),
                note=block[1],
                user_id=user.id,
                date_deadline=fields.Date.context_today(self.with_context(tz=user.tz or "UTC")),
            )
        else:
            # The hold lifted, or gave way to another reason.
            self._privacy_drop_hold_task()
        if block:
            self._message_log(body=block[1])
            _logger.info("privacy.destruction.request %s left alone: %s", self.id, kind)
        self.job_block_logged = kind

    def _privacy_drop_hold_task(self):
        """The hold is over: its task is no longer true. A task already marked done is
        history and stays."""
        for request in self.filtered("hold_activity_id"):
            stale = request.hold_activity_id.sudo()
            request.hold_activity_id = False
            if stale.active:
                stale.unlink()

    # ------------------------------------------------------------------
    # A task goes to someone who reads it
    # ------------------------------------------------------------------

    @api.model
    def _privacy_person(self, user):
        """This account when a person reads it: active, internal, not the system account."""
        if user and user.active and not user.share and user.id != SUPERUSER_ID:
            return user
        return self.env["res.users"]

    @api.model
    def _privacy_responsible_user(self, record=None, company=None, operation="read"):
        """Who receives a privacy task raised with nobody at the keyboard. May be nobody.

        The scheduled jobs run as the system account, and a task without an assignee went
        to it: nobody reads it. Same order as the 30-day expiry warning of a consent
        (`_expiry_warning_user`): the privacy officer designated on the company, then the
        members of the privacy officer group, then a privacy manager. Never the system
        account, never an archived or a portal account, and only someone who can do
        `operation` on `record` with the companies of their own account.

        ⚠ Every upgrade puts the administration account back in the officer
        group, and at a client that account is the integrator's. Inside a group it comes
        AFTER the other members; a designated officer comes before everyone.
        """
        Users = self.env["res.users"]
        target = record if record is not None else self
        if company is None and target and "company_id" in target._fields:
            company = target[:1].sudo().company_id
        candidates = Users
        if company:
            candidates |= company.sudo().partner_id.privacy_officer_partner_id.user_ids.sorted("id")
        admin = self.env.ref("base.user_admin", raise_if_not_found=False) or Users
        for xmlid in ("privacy_consent.group_privacy_officer",
                      "privacy_consent.group_privacy_manager"):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                members = group.sudo().users.sorted("id")
                candidates |= (members - admin) | (members & admin)
        for user in candidates:
            if not self._privacy_person(user):
                continue
            if target.with_user(user).with_context(allowed_company_ids=False).has_access(operation):
                return user
        return Users

    def action_approve(self):
        """Approve destruction request (Privacy Manager+ only).

        Every refusal of an approval lives in `write` (`_privacy_check_approval`): a direct
        write of the state meets the same ones as this button.
        """
        self._privacy_check_approver()
        for request in self:
            if request.state != "pending":
                raise UserError(self.env._('Only pending requests can be approved.'))
            request.write({"state": "approved"})
            # ⚠ This sentence is what the 18.0.6.5.0 migration reads to find who approved
            # a request approved before approvals were recorded. Do not reword it.
            request.message_post(
                body="Demande de destruction approuvée.",
                message_type="notification",
            )
        return True

    def action_execute(self):
        """Execute destruction according to policy or calendar rule (Privacy Officer+ only)."""
        if not self.env.su and not self.env.user.has_group(
            "privacy_consent.group_privacy_officer"
        ):
            raise UserError(
                self.env._('Only the privacy officer can execute a data destruction.')
            )
        # Le journal, le certificat et le registre s'écrivent dans la langue du registre,
        # pas dans celle de la personne qui exécute (pièces de preuve).
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue, privacy_caller_lang=self.env.lang or "en_US").action_execute()
        for request in self:
            if request.state != "approved":
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._('Only approved requests can be executed.'))

            # 🔴 Both refusals come BEFORE anything is touched: a refusal raised
            # at the register, once the destruction is done, would be caught by the
            # scheduled job as a failure to replay every day.
            hold = request._privacy_hold_reason()
            if hold:
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._(
                    "Request %(num)s cannot be executed: the consent it targets is "
                    "still the proof for %(what)s. Nothing was destroyed.",
                    num=request.certificate_number or request.id, what=hold))
            if not request.approved_by_id:
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._(
                    "Request %(num)s has no recorded approver: it was approved before "
                    "approvals were recorded. The register would have to name one, "
                    "and it cannot be corrected. Send this request back to pending and "
                    "have it approved again.",
                    num=request.certificate_number or request.id))

            # The method that was approved. A request approved
            # before the method was recorded reads it as it stands now.
            method = request.approved_method or request._privacy_resolve_method()

            # ⚠ Instantané AVANT l'exécution. Depuis que « Suppression »
            # supprime vraiment, `request.consent_id` rend un
            # recordset vide dès que le consentement a été détruit — et
            # l'entrée de registre, construite APRÈS, perdait en silence le
            # nom et l'identifiant de ce qu'elle certifiait.
            # ⚠ `purpose_id` est un `related` STOCKÉ sur `consent_id` : il
            # retombe à False dès que le lien passe à NULL. La finalité fait
            # donc partie de l'instantané, sinon `pi_categories` sortirait vide
            # de toute destruction réussie — le même piège que
            # `destroyed_classification_ids` a déjà corrigé côté documents.
            consent_snapshot = {
                "id": request.consent_id.id,
                "name": request.consent_id.display_name,
                "pi_categories": request.purpose_id.name or "",
                # Read by `_privacy_reason_without_erased_names` only.
                "subject_names": [name for name in {
                    request.partner_id.name,
                    request.consent_id.sudo().subject_partner_id.name,
                } if name],
            } if request.consent_id else None

            # 🔴 La garde ci-dessous lit TROIS
            # compteurs STOCKÉS (`applied_effects`, `skipped_count`,
            # `destroyed_count`), et leur `readonly` ne vaut qu'à l'écran : un
            # `destroyed_count` posé par RPC avant l'exécution ferait certifier
            # une demande qui n'a rien touché. On les remet à zéro ici, donc ce
            # que la garde lit ensuite a été écrit par CETTE exécution, et par
            # elle seule. Même raison pour les deux listes de résultat, que le
            # certificat imprime et que le registre lit : seules les CIBLES
            # (`classification_ids`) sont conservées.
            # ⚠ Durcissement, pas une brèche connue : exécuter demande l'état
            # « approuvée » et le groupe du responsable de la vie privée. Mais
            # c'est l'invariant porteur du lot, et un invariant qui repose sur
            # un champ inscriptible ne tient que par convention.
            request.write({
                "execution_log": False,
                "applied_effects": False,
                "anonymized_fields": False,
                "document_anonymized_fields": False,
                "consent_applied": False,
                "consent_refused_reason": False,
                "destroyed_count": 0,
                "skipped_count": 0,
                "held_back_count": 0,
                "destroyed_classification_ids": [(5, 0, 0)],
                "skipped_classification_ids": [(5, 0, 0)],
                # The certificate prints these three. They say what THIS
                # execution did to the project credentials and the Nextcloud folder,
                # which only a right-to-erasure request touches.
                "credentials_destroyed": 0,
                "nextcloud_activity_id": False,
                "nextcloud_folder_path": False,
            })

            request._execute_destruction(method)

            # 🔴 Rien détruit, et au moins un document resté pour une
            # raison qui se LÈVE (aucune évaluation d'anonymisation valide, ou un
            # consentement gardé comme preuve). La demande se fermait « exécutée » avec un
            # certificat de destruction à zéro document détruit : le droit à l'effacement
            # passait pour honoré, et la demande ne pouvait plus être rejouée. Elle lève,
            # tout est annulé, et elle reste « approuvée » jusqu'à ce que la raison tombe.
            # ⚠ Un document sauté pour une raison qui ne tombera pas (modèle qui ne sait
            # pas s'anonymiser, droits insuffisants) garde le traitement d'avant : la
            # demande se ferme, et son certificat le nomme sous « Documents NON détruits ».
            if (method not in ("manual", "archive")
                    and not request._privacy_removed_something()
                    and request.held_back_count):
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._(
                    "Request %(num)s destroyed nothing: %(count)s targeted document(s) "
                    "stayed in place for a reason that can be lifted (no valid "
                    "anonymization assessment, or a consent kept as proof). No "
                    "certificate is issued for a destruction that destroyed nothing; "
                    "the request stays approved.\n\nExecution log:\n%(journal)s",
                    num=request.certificate_number or request.id,
                    count=request.held_back_count,
                    journal=request.execution_log or _("(empty)"),
                ))

            # 🔴 Rien détruit, rien certifié. Le cas mesuré : un « droit
            # à l'oubli » sur une fiche sans classification et sans consentement
            # ne touchait aucun champ de la fiche, et rendait quand même un
            # certificat intitulé « CERTIFICAT DE DESTRUCTION » plus une entrée de
            # registre scellée. La levée annule aussi ce qui aurait été fait à
            # moitié : ou bien la demande a un effet ET une pièce, ou bien ni
            # l'un ni l'autre.
            # ⚠ « Manuelle » et « Archivage » sont exemptées : elles ne
            # prétendent rien détruire. La première programme une revue
            # humaine, la seconde met de côté en conservant tout. Elles
            # n'écrivent plus RIEN au registre (règle retenue du
            # 2026-11-15, voir `_privacy_removed_something`), donc leur
            # exécution ne peut plus rien attester de faux ; la refuser
            # bloquerait une mise de côté parfaitement légitime, jour après
            # jour, par le cron.
            # ⚠ Et un document SAUTÉ n'est pas « rien » : depuis la garde du socle le
            # certificat porte une section « Documents NON détruits » qui le dit,
            # et la demande garde son journal. Ce qu'on refuse, c'est la demande
            # qui n'a RIEN tenté : ni document ciblé, ni consentement, ni
            # identifiant. C'est le cas mesuré du « droit à l'oubli » sur une
            # fiche sans classification.
            # 🔴 `destroyed_count` fait partie du test depuis l'origine : un
            # document dont la CIBLE avait déjà disparu entre
            # dans les détruits (branche « DÉJÀ ABSENT ») sans entrer dans les
            # effets, et sans être sauté. La demande n'avait donc ni effet ni
            # saut, la garde levait, et le `rollback` de la levée annulait une
            # destruction qui venait de réussir, le cas d'un pont qui
            # supprime vraiment avant de relayer à `super()`, ou d'une cible
            # supprimée à la main avant l'exécution. Le droit n'était jamais
            # honoré et le cron rejouait l'échec chaque jour. Un document
            # ciblé dont la cible avait disparu EST une tentative.
            if (method not in ("manual", "archive")
                    and not request.applied_effects
                    and not request.skipped_count
                    and not request.destroyed_count):
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._(
                    "Request %(num)s destroyed nothing and attempted "
                    "nothing: no targeted document, no consent, no "
                    "credential. Nothing will be certified and nothing "
                    "will be entered in the register, because a "
                    "destruction certificate that destroys nothing is "
                    "false and cannot be corrected.\n\nExecution "
                    "log:\n%(journal)s",
                    num=request.certificate_number or request.id,
                    journal=request.execution_log or _("(empty)"),
                ))

            # ⚠ L'ORDRE COMPTE. Le certificat était scellé AVANT ce write, donc il
            # tombait sur `executed_at` vide et `destruction_method_used` vide, et
            # son empreinte portait sur une chaîne où figuraient des valeurs de
            # repli. On fige l'état d'abord, on certifie ensuite.
            request.write({
                "state": "executed",
                "executed_at": fields.Datetime.now(),
                "executed_by_id": self.env.user.id,
                "destruction_method_used": method,
            })

            # Generate certificate
            request._generate_certificate()

            # 🔴 Règle retenue du 2026-11-15 : une exécution qui
            # n'a RIEN retiré n'écrit RIEN au registre. Trois chemins
            # écrivaient encore une entrée sans avoir rien retiré :
            # « Archivage », « Manuelle », et la demande en « Anonymisation »
            # dont TOUS les documents ont été refusés (fiche porteuse d'une
            # pièce comptable ou d'un compte usager, donc les deux refus que ce
            # lot ajoute). La dernière passait la garde ci-dessus par son
            # `skipped_count`, n'avait touché à rien, et scellait une entrée en
            # portée « entière » : sur un
            # chemin que ce lot a créé.
            # Un registre dont certaines entrées n'attestent aucune destruction
            # perd la propriété qui le rend probant, « une entrée, une
            # destruction ». La trace reste au journal d'exécution, au fil de la
            # demande et à l'activité de revue, qui sont auditables ET
            # corrigeables, contrairement à la table scellée.
            # The sealed entry and the certificate read the reason; it must not
            # carry the name this very execution has just erased.
            request._privacy_reason_without_erased_names(consent_snapshot)
            if request._privacy_removed_something():
                self.env["privacy.destruction.register"].create_from_destruction_request(
                    request, consent_snapshot=consent_snapshot,
                )
            else:
                request._privacy_log(_(
                    "REGISTER: no entry. This execution removed nothing. "
                    "The trace remains here, in the request's thread and "
                    "in the review activity, which can be corrected; the "
                    "register itself cannot be corrected."))
                request.message_post(
                    body=_(
                        "No entry in the destruction register: this "
                        "execution removed NOTHING. The execution log "
                        "says what was done, and it can be corrected; a "
                        "register entry cannot."),
                    message_type="notification",
                )

            request.message_post(
                body=f"Destruction exécutée avec la méthode : {method}",
                message_type="notification",
            )
        return True

    def _execute_destruction(self, method):
        """Execute the actual destruction based on method.

        For consent-type requests:
        1. Consent record handling (anonymize/archive)
        2. Credential destruction (secure wipe)
        3. Nextcloud activity creation (for manual deletion)

        For document-type requests:
        Delegates to _execute_document_destruction().

        ⚠ ``erasure_right`` DOIT passer par la destruction documentaire. Jusqu'en
        18.0.4.9.0 ce type n'était pas dans la liste de routage ci-dessous, alors
        que le gabarit du certificat imprimait, lui, le tableau « Documents
        détruits » POUR ce type (report/privacy_destruction_certificate.xml). Une
        demande d'effacement laissait donc les pièces jointes intactes et
        certifiait par écrit leur destruction. Les deux listes doivent rester
        identiques : toute modification ici se reporte au gabarit.
        """
        self.ensure_one()

        # Destruction documentaire. Pour une demande d'effacement, elle ne suffit
        # pas : le droit à l'effacement porte sur la PERSONNE, donc on enchaîne
        # ensuite sur le volet consentement ci-dessous.
        if self.classification_ids and self.request_type in (
            "document", "campaign", "erasure_right",
        ):
            self._execute_document_destruction(method)
            if self.request_type != "erasure_right":
                return

        consent = self.consent_id
        partner = self.partner_id

        # 1. Handle consent record
        # 🔴 A consent that still justifies something is kept, whatever
        # the method: it is the proof that the document made under it was allowed. A
        # request that targets only the consent never comes here (`action_execute` has
        # refused it); a right-to-erasure request does, its documents destroyed above, and
        # its certificate says under "NOT DESTROYED" why the consent stayed.
        hold = consent.sudo()._privacy_justification_summary() if consent else ""
        if consent and hold:
            self.consent_refused_reason = self.env._(
                "Kept: this consent is still the proof for %s. It stays until what it "
                "justifies is destroyed.", hold)
            self._privacy_log(self.env._(
                "CONSENT %(nom)s NOT destroyed: still the proof for %(quoi)s",
                nom=consent.display_name, quoi=hold))
        elif consent:
            if method == "anonymize":
                # 🔴 Cette branche écrivait elle-même « [ANONYMISÉ] »
                # dans les notes et archivait le consentement. Or
                # `subject_partner_id` est OBLIGATOIRE : la personne restait
                # désignée par une clé étrangère vivante, et le registre scellait
                # pourtant une anonymisation. Mesuré sur une base réelle, plusieurs
                # attestations dans ce cas.
                #
                # Le consentement déclare maintenant son refus motivé
                # (`_privacy_anonymize`), et on CONSIGNE ce refus au lieu
                # d'abandonner la demande entière : les documents anonymisés plus
                # haut restent acquis, et la garde d'`action_execute` refusera de
                # certifier s'il ne s'est rien passé du tout.
                try:
                    with self.env.cr.savepoint():
                        applied = destruction_ops.destroy_record(
                            consent, "anonymize", company=self.company_id)
                except UserError as exc:
                    # ⚠ Le motif est AUSSI gardé dans un champ : le certificat
                    # n'imprime pas le journal, et sans ce champ il taisait un
                    # refus qu'il comptait pourtant parmi les catégories
                    # détruites.
                    self.consent_refused_reason = str(exc)
                    self._privacy_log(_("CONSENT NOT anonymized — %s", exc))
                else:
                    self.anonymized_fields = applied.fields
                    self.consent_applied = applied.label
                    self._privacy_log(
                        _("CONSENT %(nom)s: %(fait)s",
                          nom=consent.display_name, fait=applied.label),
                        effet=True,
                    )

            elif method in ("delete", "secure_wipe"):
                # 🔴 Troisième copie du même défaut, sur l'objet le plus
                # sensible du module : `privacy.consent` porte un champ `active`,
                # donc « Suppression » l'archivait — preuve, notes et pièces
                # comprises — pendant que le registre certifiait sa destruction.
                #
                # ⚠ Les preuves partent D'ABORD. Elles pointent le consentement
                # par un Many2one `ondelete="cascade"` : l'unlink du parent les
                # emporterait sans effacer les fichiers du filestore, qui
                # survivraient à la « destruction » sans que rien ne le dise.
                if hasattr(consent, "evidence_ids") and consent.evidence_ids:
                    for evidence in consent.evidence_ids:
                        destruction_ops.destroy_record(evidence, "delete")
                # ⚠ Le nom se lit AVANT l'unlink : après, le recordset est vide.
                nom_consentement = consent.display_name
                applied = destruction_ops.destroy_record(consent, method)
                self.consent_applied = applied.label
                self._privacy_log(
                    _("CONSENT %(nom)s: %(fait)s",
                      nom=nom_consentement, fait=applied.label),
                    effet=True,
                )

            elif method == "archive":
                # Par la primitive, comme les autres : elle archive et nomme ce
                # qu'elle a fait, sans prétendre détruire. ⚠ `consent_applied`
                # reste VIDE : l'archivage ne retire rien, donc le certificat
                # ne doit pas compter le consentement parmi les catégories
                # détruites. Il le dira sous « NON DÉTRUIT », avec le motif.
                # 🔴 Et le journal ne consigne PAS d'effet réel : cette branche était le TROISIÈME écrivain du
                # registre, et le seul qui ne lisait pas `removed`. Elle
                # remplissait `applied_effects`, donc la garde de
                # certification passait et une entrée immuable se scellait
                # pour une opération dont la primitive dit qu'elle n'a RIEN
                # retiré. Sans effet, `_privacy_removed_something()` est faux
                # et le registre ne reçoit rien ; la garde de certification
                # exempte « Archivage », qui ne prétend rien détruire.
                applied = destruction_ops.destroy_record(consent, "archive")
                self.consent_refused_reason = _(
                    "\"Archiving\" method: the consent is set aside, "
                    "nothing was removed.")
                self._privacy_log(
                    _("CONSENT %(nom)s: %(fait)s",
                      nom=consent.display_name, fait=applied.label),
                )

        # 🔴 The project credentials and the client folder
        # are the working material of a mandate. They have nothing to do with the purpose
        # of ONE consent: the end of a recording consent, approved by routine, emptied the
        # accesses of every project whose client is that person, and asked for the
        # deletion of the whole client folder. Section 23 has what has served its purpose
        # destroyed, not more. Both steps now belong to the request that is about the
        # PERSON, the right to erasure, and to no other.
        if self.request_type == "erasure_right":
            # 2. Destroy credentials (if project_knowledge_matrix is installed)
            credentials_count = self._destroy_partner_credentials(partner)
            self.credentials_destroyed = credentials_count
            if credentials_count:
                self._privacy_log(
                    _("CREDENTIALS erased: %s", credentials_count), effet=True)

            # 3. Create Nextcloud deletion activity
            self._create_nextcloud_deletion_activity(partner)

        # 4. Manual method - create additional review activity
        if method == "manual":
            # Under the scheduled job the current user is the system
            # account, which nobody reads.
            reviewer = self._privacy_person(self.env.user) or self._privacy_responsible_user(self)
            if reviewer:
                self.activity_schedule(
                    "mail.mail_activity_data_todo",
                    note=f"Révision manuelle de destruction requise pour {partner.name}",
                    user_id=reviewer.id,
                )
            else:
                self._privacy_log(self.env._(
                    "MANUAL REVIEW: nobody to assign it to. Name a privacy officer."))

    def _privacy_reason_without_erased_names(self, consent_snapshot):
        """Re-express `consent_refused_reason` once the execution is over.

        The reason is written when the consent's anonymizer refuses, BEFORE the same
        execution anonymizes the subject's record: it quotes the consent, hence the
        person, by the name that has just been erased. The sealed register entry and
        the certificate both read this field. Same reasoning as `res_name`:
        what survived is named as it stands NOW. Longest name first, so a consent name
        is replaced as a whole before the subject's name it contains.
        """
        self.ensure_one()
        reason = self.consent_refused_reason
        consent = self.consent_id.exists()
        if not (reason and consent_snapshot and consent):
            return
        subject = consent.sudo().subject_partner_id or self.partner_id
        pairs = [(consent_snapshot.get("name"), consent.display_name)]
        pairs += [(old, subject.name) for old in consent_snapshot.get("subject_names", [])]
        for old, new in sorted(pairs, key=lambda pair: -len(pair[0] or "")):
            if old and new and old != new and old in reason:
                reason = reason.replace(old, new)
        if reason != self.consent_refused_reason:
            self.consent_refused_reason = reason

    def _privacy_removed_something(self):
        """Cette exécution a-t-elle VRAIMENT retiré quelque chose ?

        🔴 **Règle retenue.** C'est la condition pour
        écrire au registre immuable. Deux sources, et deux seulement :

        * ``applied_effects``, que seuls les gestes qui ont retiré quelque
          chose alimentent (``_privacy_log(..., effet=True)``) : un document
          anonymisé ou supprimé, un consentement supprimé ou anonymisé, des
          identifiants effacés. « Archivage » et « Manuelle » n'y entrent pas,
          la primitive déclarant ``removed=False`` ;
        * ``destroyed_count``, pour le seul cas où la cible a disparu AVANT
          l'exécution (branche « DÉJÀ ABSENT »). L'enregistrement n'existe
          plus, l'obligation est honorée, et la raison dite plus haut dit pourquoi refuser cela annulerait une destruction
          réussie. L'entrée atteste alors une absence vraie.

        ⚠ Ce qui continue d'écrire : une demande qui a détruit ne serait-ce
        qu'un document, même si d'autres ont été sautés. Le certificat nomme
        l'échec dans sa section « Documents NON détruits » depuis la garde du socle, et
        une destruction partielle est une destruction.
        """
        self.ensure_one()
        return bool(self.applied_effects) or bool(self.destroyed_count)

    def _privacy_log(self, ligne, effet=False):
        """Ajoute une ligne au journal d'exécution, et au besoin aux effets réels.

        ⚠ Lecture, modification, écriture : le volet consentement s'exécute
        APRÈS le volet documentaire, qui a déjà écrit son journal. Un `write`
        sec effacerait ce qu'il vient d'y mettre.
        """
        self.ensure_one()
        vals = {"execution_log": "\n".join(
            p for p in (self.execution_log, ligne) if p)}
        if effet:
            vals["applied_effects"] = "\n".join(
                p for p in (self.applied_effects, ligne) if p)
        self.write(vals)

    def _execute_document_destruction(self, method):
        """Execute destruction for classified documents.

        Iterates over classification_ids and destroys/anonymizes each linked
        document record based on the chosen method.

        Validates that the target model allows write access before using sudo()
        to perform the actual destruction.

        ⚠ Chaque sortie de boucle est CONSIGNÉE, pas seulement journalisée côté
        serveur. Un document sauté (modèle absent, droits insuffisants) laissait
        auparavant sa classification active, et le certificat — qui lisait
        ``classification_ids`` — le présentait comme détruit. Le résultat réel est
        désormais figé dans ``destroyed_classification_ids`` /
        ``skipped_classification_ids``, seule source du certificat et du registre.
        """
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue, privacy_caller_lang=self.env.lang or "en_US")._execute_document_destruction(method)
        self.ensure_one()
        # Validate method
        valid_methods = {"anonymize", "delete", "secure_wipe", "archive", "manual"}
        if method not in valid_methods:
            raise UserError(self.env["privacy.destruction.register"]._env_appelant()._('Invalid destruction method: %(method)s', method=method))

        destroyed = self.env["privacy.document.classification"]
        skipped = self.env["privacy.document.classification"]
        log_lines = []
        # 🔴 Ce qui a VRAIMENT été détruit, pour la garde de
        # certification. Un document « déjà absent » n'y entre pas : il n'y a
        # rien à certifier d'une destruction que cette demande n'a pas faite.
        effets = []
        # 🔴 Les champs vidés, par modèle, pour que l'entrée de
        # registre déclare la portée partielle promise. Sans eux,
        # cinq pièces jointes anonymisées s'inscrivaient en portée
        # « entière », dont l'aide dit « affirme que l'enregistrement visé
        # n'existe plus ».
        champs_par_modele = {}
        # Les sautés dont la raison se LÈVE (voir `action_execute`).
        held_back = 0

        def _skip(classification, reason):
            nonlocal skipped
            skipped |= classification
            log_lines.append(
                f"SAUTÉ — {classification.display_name or classification.id} "
                f"({classification.res_model or 'modèle absent'},"
                f"{classification.res_id or '-'}) : {reason}"
            )

        for classification in self.classification_ids:
            if not classification.res_model or not classification.res_id:
                _skip(classification, "aucun enregistrement cible renseigné")
                continue
            try:
                record = self.env[classification.res_model].browse(classification.res_id)
            except KeyError:
                _logger.warning(
                    "Model %s not found during destruction", classification.res_model
                )
                _skip(classification, f"modèle {classification.res_model} absent du registre")
                continue
            if not record.exists():
                _logger.info(
                    "Record %s,%s already deleted", classification.res_model, classification.res_id
                )
                classification.write({"active": False})
                destroyed |= classification
                log_lines.append(
                    f"DÉJÀ ABSENT — {classification.display_name or classification.id} "
                    f"({classification.res_model},{classification.res_id}) : "
                    f"enregistrement déjà supprimé, classification archivée"
                )
                continue

            # Verify current user would have write access to the target model
            # before escalating to sudo. This prevents privilege escalation
            # through the destruction workflow.
            try:
                record.check_access_rights("write")
                record.check_access_rule("write")
            except Exception:
                _logger.warning(
                    "User %s lacks write access to %s,%s — skipping destruction",
                    self.env.user.login, classification.res_model, classification.res_id,
                )
                _skip(
                    classification,
                    f"droits d'écriture insuffisants pour {self.env.user.login}",
                )
                continue

            # 🔴 Ce bloc portait le même défaut, dans sa seconde
            # copie : `delete` et `secure_wipe` archivaient dès que le modèle
            # avait un champ `active`, et le certificat annonçait « détruit ».
            # La primitive partagée supprime vraiment et contrôle après coup.
            #
            # ⚠ Point de sauvegarde par document : un `unlink` retenu par une
            # clé étrangère lève une `IntegrityError` qui AVORTE la transaction.
            # Sans lui, la première pièce récalcitrante emportait la boucle
            # entière — y compris l'écriture du journal d'exécution, qui est
            # justement ce qui devait dire pourquoi.
            try:
                with self.env.cr.savepoint():
                    applied = destruction_ops.destroy_record(
                        record, method, company=self.company_id)
            except destruction_ops.ProofRetained as exc:
                # 🔴 Le document classé EST un consentement qui justifie
                # encore quelque chose, ou sa preuve. Ce n'est pas un échec : c'est un
                # refus motivé, et il se consigne comme tel.
                held_back += 1
                _skip(classification, f"non détruit, retenu : {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 — consigné, puis on continue
                _logger.warning(
                    "Destruction de %s,%s en échec : %s",
                    classification.res_model, classification.res_id, exc,
                )
                if isinstance(exc, destruction_ops.AssessmentRequired):
                    held_back += 1
                _skip(classification, f"destruction en échec : {exc}")
                continue

            # 🔴 Rien détruit, rien certifié ici aussi, et pas
            # seulement à la certification de la demande. `archive` et `manual`
            # ne retirent RIEN : les compter parmi les détruits archivait la
            # classification, qui devenait invisible aux campagnes suivantes,
            # et le journal écrivait « DÉTRUIT (aucune opération
            # automatique) ». Le document tombe donc parmi les NON détruits,
            # avec le motif, et sa classification reste active.
            if not applied.removed:
                _skip(classification, "%s : rien n'a été retiré, donc rien "
                                      "n'est certifié" % applied.label)
                continue

            # 🔴 Le nom se relit APRÈS l'anonymisation. La
            # classification fige `res_name` au classement, et le certificat
            # comme les vues le reprennent : sur une fiche anonymisée, le nom
            # d'avant survivait à son propre effacement.
            if applied.scope == "partial":
                destruction_ops.refresh_res_name(record, classification)
                champs_par_modele.setdefault(classification.res_model, set()).update(
                    c.strip() for c in (applied.fields or "").split(",") if c.strip()
                )

            # Deactivate classification
            classification.write({"active": False})
            destroyed |= classification
            ligne = (
                f"DÉTRUIT ({applied.label}) — "
                f"{classification.display_name or classification.id} "
                f"({classification.res_model},{classification.res_id})"
            )
            log_lines.append(ligne)
            effets.append(ligne)

        self.write({
            "destroyed_classification_ids": [(6, 0, destroyed.ids)],
            "skipped_classification_ids": [(6, 0, skipped.ids)],
            "destroyed_count": len(destroyed),
            "skipped_count": len(skipped),
            "held_back_count": held_back,
            "execution_log": "\n".join(log_lines) or "Aucun document ciblé.",
            "applied_effects": "\n".join(effets),
            "document_anonymized_fields": "; ".join(
                "%s : %s" % (modele, ", ".join(sorted(champs)))
                for modele, champs in sorted(champs_par_modele.items()) if champs
            ),
        })

        # Un échec partiel ne doit pas se lire seulement dans le journal du serveur :
        # il remonte au fil de la demande, où le responsable de la vie privée le voit.
        if skipped:
            self.message_post(
                body=(
                    f"⚠ Destruction partielle : {len(destroyed)} document(s) détruit(s), "
                    f"{len(skipped)} non détruit(s). Voir le journal d'exécution."
                ),
                message_type="notification",
            )

        # 🔴 Le volet « personne » (identifiants de projet,
        # dossier Nextcloud) ne se joue PLUS ici. Une demande documentaire ou de campagne
        # détruit les documents qu'elle vise, pas les accès des mandats de la personne ni
        # son dossier client. Seule la demande de droit à l'effacement porte sur la
        # personne, et `_execute_destruction` s'en charge après ce volet.

    def _privacy_partner_credentials(self, partner):
        """The project credentials a right-to-erasure request would erase for this person.

        One reading for two uses: the erasure itself, and the question
        "does this request target anything else than its consent?" (`_privacy_hold_reason`).
        Empty when the person is unknown or when `project_knowledge_matrix` is not installed.
        """
        if not partner or 'project.credential' not in self.env:
            # Empty, and falsy: nothing to erase.
            return self.browse()
        projects = self.env['project.project'].search([('partner_id', '=', partner.id)])
        if not projects:
            return self.env['project.credential']
        return self.env['project.credential'].search([('project_id', 'in', projects.ids)])

    def _destroy_partner_credentials(self, partner):
        """Securely destroy all credentials linked to partner's projects.

        This performs a cryptographic wipe of sensitive data:
        - Overwrites encrypted passwords with random data
        - Overwrites API keys with random data
        - Removes key files
        - Marks credentials as destroyed

        Returns the number of credentials destroyed.
        """
        credentials = self._privacy_partner_credentials(partner)
        if not credentials:
            _logger.info(
                "No credential to destroy for partner %s", partner.id if partner else None)
            return 0

        count = len(credentials)
        _logger.info(
            "Destroying %d credentials for partner %s", count, partner.name
        )

        # Secure destruction: overwrite with junk before deletion
        # This prevents forensic recovery of the encrypted data
        import secrets
        junk_data = secrets.token_hex(64)  # Random 128-char string

        for cred in credentials:
            # Log the destruction (without sensitive data)
            cred.message_post(
                body=(
                    f"Identifiant détruit selon la demande de destruction "
                    f"{self.certificate_number}. "
                    f"Raison : Demande d'effacement du sujet de données (Loi 25 / RGPD)."
                ),
                message_type="notification",
            )

            # Overwrite sensitive fields with junk data
            cred.sudo().write({
                'password_encrypted': junk_data,
                'api_key_encrypted': junk_data,
                'key_file': False,
                'key_filename': False,
                'url': '[DÉTRUIT]',
                'username': '[DÉTRUIT]',
                'domain': '[DÉTRUIT]',
                'notes': f'[DÉTRUIT le {fields.Date.today()} - Réf : {self.certificate_number}]',
                'state': 'revoked',
            })

        # Now delete the credentials entirely
        credentials.sudo().unlink()

        _logger.info(
            "Successfully destroyed %d credentials for partner %s",
            count, partner.name
        )
        return count

    def _create_nextcloud_deletion_activity(self, partner):
        """Create an activity for manual Nextcloud folder deletion.

        Nextcloud data must be deleted manually since it's an external system.
        This creates a tracked activity assigned to the responsible user.
        """
        if not partner:
            return

        # Determine the Nextcloud folder path (convention-based)
        folder_path = f"/Clients/{partner.name}"

        # The designated privacy officer, else a member of the privacy
        # groups, else the person executing. Never the system account, which is the current
        # user under the scheduled job and which nobody reads.
        responsible_user = self._get_dpo_user() or self._privacy_person(self.env.user)
        if not responsible_user:
            # Neither the path nor the activity is recorded: the certificate would print a
            # folder "pending manual deletion" that nobody has been asked to delete.
            self._privacy_log(self.env._(
                "NEXTCLOUD: the client folder was NOT scheduled for deletion, nobody could "
                "be assigned the task. Name a privacy officer, then delete the folder by "
                "hand."))
            _logger.warning(
                "privacy.destruction.request %s: nobody to assign the Nextcloud deletion to",
                self.id)
            return
        self.nextcloud_folder_path = folder_path

        # Create the activity
        activity_type = self.env.ref(
            'mail.mail_activity_data_todo',
            raise_if_not_found=False
        )
        if not activity_type:
            activity_type = self.env['mail.activity.type'].search(
                [('name', 'ilike', 'todo')], limit=1
            )

        activity_vals = {
            'activity_type_id': activity_type.id if activity_type else False,
            'summary': f"Supprimer le dossier Nextcloud / Delete Nextcloud folder",
            'note': f"""
<p><strong>Action requise / Action Required:</strong></p>
<p>Veuillez supprimer le dossier client dans Nextcloud suite à une demande de destruction de données.</p>
<p>Please delete the client folder in Nextcloud following a data destruction request.</p>

<ul>
    <li><strong>Client:</strong> {partner.name}</li>
    <li><strong>Chemin / Path:</strong> <code>{folder_path}</code></li>
    <li><strong>Certificat / Certificate:</strong> {self.certificate_number}</li>
</ul>

<p><strong>Étapes / Steps:</strong></p>
<ol>
    <li>Connectez-vous à Nextcloud / Log in to Nextcloud</li>
    <li>Naviguez vers / Navigate to: <code>{folder_path}</code></li>
    <li>Vérifiez le contenu / Verify contents</li>
    <li>Supprimez le dossier / Delete the folder</li>
    <li>Videz la corbeille / Empty the trash</li>
    <li>Marquez cette activité comme terminée / Mark this activity as done</li>
</ol>
""",
            'user_id': responsible_user.id,
            'res_model_id': self.env['ir.model']._get('privacy.destruction.request').id,
            'res_id': self.id,
            # The assignee's today, like the approval task. Under the
            # scheduled job the server date is the UTC one: already tomorrow in Auckland,
            # still yesterday evening in Montréal.
            'date_deadline': fields.Date.context_today(
                self.with_context(tz=responsible_user.tz or "UTC")),
        }

        activity = self.env['mail.activity'].create(activity_vals)
        self.nextcloud_activity_id = activity.id

        _logger.info(
            "Created Nextcloud deletion activity for partner %s, folder: %s",
            partner.name, folder_path
        )

    def _get_dpo_user(self):
        """The person who receives the tasks of this request, or an empty recordset.

        This used to be the first active member of the officer group,
        whatever the company and even a portal account. See `_privacy_responsible_user`.
        """
        return self._privacy_responsible_user(self if len(self) == 1 else None)

    def _generate_certificate(self):
        """Generate destruction certificate.

        ⚠ La chaîne certifiée est PERSISTÉE. Sans elle, l'empreinte SHA-256
        affichée au certificat n'était vérifiable par personne : le contenu
        embarquait ``fields.Datetime.now()``, donc deux appels sur le même
        enregistrement rendaient deux empreintes différentes. Le certificat
        promettait un contrôle d'intégrité impossible à jouer.
        """
        self.ensure_one()

        # Build certificate content
        cert_content = self._build_certificate_content()

        # Generate hash for integrity
        verification_hash = hashlib.sha256(cert_content.encode()).hexdigest()

        self.write({
            "certificate_content": cert_content,
            "verification_hash": verification_hash,
        })

    def verify_certificate_integrity(self):
        """Rejouer l'empreinte du certificat contre le contenu certifié.

        Rend True si l'empreinte stockée correspond au contenu stocké, False si
        elle a divergé, et None quand la demande est antérieure à la persistance
        du contenu (auquel cas il n'y a rien à rejouer — ne pas le lire comme un
        échec d'intégrité).
        """
        self.ensure_one()
        if not self.verification_hash or not self.certificate_content:
            return None
        recomputed = hashlib.sha256(self.certificate_content.encode()).hexdigest()
        return recomputed == self.verification_hash

    def _privacy_certificate_categories(self):
        """La liste des catégories atteintes, UNE seule fois pour deux sorties.

        🔴 Le correctif C2 n'atteignait pas le
        document livré : `certificate_content` n'est affiché par aucune vue et
        imprimé par aucun rapport, donc la catégorie corrigée et la section
        « NON DÉTRUIT » ne vivaient que dans la chaîne HACHÉE. Le PDF, lui,
        imprimait « Référence du consentement » puis « Méthode :
        Anonymisation », sans un mot du refus. La seule atténuation était
        `execution_log`, imprimé en bas de page.

        ⚠ La liste vit ICI, et non recopiée dans le gabarit QWeb : deux sources
        pour la même affirmation divergent à la première correction, et c'est
        exactement ce que ce constat décrit. Le texte haché et le PDF lisent donc la
        même méthode.
        """
        self.ensure_one()
        # ⚠ Cette liste était STATIQUE : elle certifiait la destruction
        # d'identifiants de projet et de fichiers Nextcloud même quand rien de tel
        # n'avait été touché — et sur cette instance `project.credential` n'existe
        # pas, donc la ligne était fausse à 100 %. On n'énumère plus que ce qui a
        # effectivement été atteint.
        categories = []
        # 🔴 La catégorie se lit sur l'EFFET, pas sur la cible. Un
        # consentement VISÉ dont l'anonymisation a été refusée reste actif,
        # notes intactes : le certificat ne peut pas le compter parmi les
        # données détruites. `consent_applied` n'est renseigné que par une
        # opération qui a vraiment retiré quelque chose, donc il vaut aussi pour
        # une suppression réussie, après laquelle `consent_id` est vide.
        if self.consent_applied:
            categories.append(
                "- Enregistrement de consentement / Consent record"
            )
        if self.destroyed_count:
            categories.append(
                f"- Documents classifiés ({self.destroyed_count}) / "
                f"Classified documents ({self.destroyed_count})"
            )
        if self.credentials_destroyed:
            categories.append(
                f"- Identifiants de projet ({self.credentials_destroyed}) : mots de passe, "
                f"clés API, fichiers de clés / Project credentials "
                f"({self.credentials_destroyed})"
            )
        if self.nextcloud_activity_id:
            categories.append(
                "- Fichiers Nextcloud : SUPPRESSION MANUELLE EN ATTENTE, non encore "
                "effectuée / Nextcloud files: MANUAL DELETION PENDING, not yet performed"
            )
        if not categories:
            categories.append(
                "- Aucune catégorie de données n'a été atteinte par cette exécution. / "
                "No data category was reached by this execution."
            )
        # Le stockage objet n'est relié à aucun chemin de destruction : `privacy_consent`
        # ne dépend pas de `bf_securetransfer` et n'appelle jamais `_purge_s3()`.
        # Tant que la portée de la purge n'est pas tranchée, le certificat le DIT
        # au lieu de laisser croire le contraire par omission.
        categories.append(
            "- Stockage objet (transferts sécurisés S3) : NON TOUCHÉ par cette "
            "destruction. / Object storage (secure transfers, S3): NOT AFFECTED."
        )
        return categories

    def _build_certificate_content(self):
        """Build certificate content for hash and PDF."""
        self.ensure_one()

        # Build consent section if applicable
        consent_section = ""
        if self.consent_id:
            consent_section = f"""
DÉTAILS DU CONSENTEMENT / CONSENT DETAILS
------------------------------------------
Référence du consentement / Consent Reference: {self.consent_id.display_name}
Statut original / Original Status: {self.consent_id.status}
Finalité / Purpose: {self.purpose_id.name or 'N/A'}
"""

        # Build policy section if applicable
        policy_section = ""
        if self.policy_id:
            policy_section = f"""
POLITIQUE DE RÉTENTION / RETENTION POLICY
------------------------------------------
Politique / Policy: {self.policy_id.display_name}
Jours de rétention / Retention Days: {self.policy_id.retention_days}
Déclencheur / Trigger: {self.policy_id.trigger_on}
"""

        # Build external data section
        external_data_section = f"""
DESTRUCTION DES DONNÉES EXTERNES / EXTERNAL DATA DESTRUCTION
--------------------------------------------------------------
Identifiants détruits / Credentials Destroyed: {self.credentials_destroyed}
Dossier Nextcloud / Nextcloud Folder: {self.nextcloud_folder_path or 'N/A'}
Activité Nextcloud créée / Nextcloud Activity Created: {'Oui / Yes' if self.nextcloud_activity_id else 'Non / No'}
"""

        # Résultat mesuré de l'exécution documentaire.
        outcome_section = ""
        if self.destroyed_count or self.skipped_count:
            outcome_section = f"""
RÉSULTAT DE L'EXÉCUTION / EXECUTION OUTCOME
---------------------------------------------
Documents détruits / Documents destroyed: {self.destroyed_count}
Documents NON détruits / Documents NOT destroyed: {self.skipped_count}
"""
            if self.skipped_count:
                outcome_section += (
                    "⚠ Destruction PARTIELLE — voir le journal d'exécution.\n"
                    "⚠ PARTIAL destruction — see execution log.\n"
                )

        # 🔴 Le certificat DIT ce qui a été refusé. Il n'imprime ni
        # le journal d'exécution ni les effets réels, donc la ligne
        # « CONSENTEMENT NON anonymisé » ne paraissait nulle part, et le
        # responsable lisait une attestation muette sur le seul enregistrement
        # qui n'avait pas bougé.
        if self.consent_id and not self.consent_applied:
            outcome_section += f"""
NON DÉTRUIT / NOT DESTROYED
-----------------------------
Enregistrement de consentement / Consent record: {self.consent_id.display_name}
État / State: intact, aucun élément retiré / intact, nothing removed
Motif / Reason: {self.consent_refused_reason or 'voir le journal, see execution log'}
"""

        categories_section = "\n".join(
            self._privacy_certificate_categories()) + "\n"

        # La base « droit à l'effacement » ne s'écrit que sur le certificat d'une
        # demande qui en est une. Elle figurait sur tous, y compris celui d'une échéance
        # de conservation que personne n'avait demandée.
        erasure_basis_fr = erasure_basis_en = ""
        if self.request_type == "erasure_right":
            erasure_basis_fr = "- Le droit à l'effacement / droit à l'oubli\n"
            erasure_basis_en = "- Right to erasure / Right to be forgotten\n"

        content = f"""
CERTIFICAT DE DESTRUCTION / DESTRUCTION CERTIFICATE
=====================================================
Numéro de certificat / Certificate Number: {self.certificate_number}
Date: {fields.Datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

SUJET / SUBJECT
----------------
Partenaire / Partner: {self.partner_id.name or 'N/A'}
{consent_section}
DÉTAILS DE LA DESTRUCTION / DESTRUCTION DETAILS
-------------------------------------------------
Méthode / Method: {self.destruction_method_used or (self.policy_id.destruction_method if self.policy_id else 'manual')}
Approuvé par / Approved By: {self.approved_by_id.name or 'N/A'}
Approuvé le / Approved At: {self.approved_at or 'N/A'}
Exécuté par / Executed By: {self.executed_by_id.name or self.env.user.name}
Exécuté le / Executed At: {self.executed_at or 'non exécuté / not executed'}
Date de déclenchement / Trigger Date: {self.trigger_date}
Date prévue / Scheduled Date: {self.scheduled_date}
{external_data_section}{outcome_section}
{policy_section}
CATÉGORIES DE DONNÉES DÉTRUITES / DATA CATEGORIES DESTROYED
-------------------------------------------------------------
{categories_section}
BASE LÉGALE / LEGAL BASIS
---------------------------
Cette destruction a été effectuée conformément à :
- La Loi 25 du Québec (Loi modernisant des dispositions législatives en
  matière de protection des renseignements personnels)
{erasure_basis_fr}- Les exigences de la politique de rétention des données

This destruction was performed in accordance with:
- Quebec Law 25
{erasure_basis_en}- Data retention policy requirements

Ce certificat confirme que les données personnelles ont été traitées
conformément aux lois et règlements applicables en matière de vie privée.

This certificate confirms that personal data has been processed
in accordance with applicable privacy laws and regulations.
"""
        return content

    def action_cancel(self):
        """Cancel destruction request."""
        for request in self:
            if request.state == "executed":
                raise UserError(self.env._('An executed request cannot be cancelled.'))
            request.write({"state": "cancelled"})
            request.message_post(
                body="Demande de destruction annulée.",
                message_type="notification",
            )
        return True

    def action_view_certificate(self):
        """View/Download destruction certificate via QWeb report."""
        self.ensure_one()
        if self.state != "executed":
            raise UserError(self.env._('The certificate is only available once the destruction has been executed.'))
        return self.env.ref(
            "privacy_consent.action_report_destruction_certificate"
        ).report_action(self)

    @api.model
    def create_partner_destruction_request(self, partner_id, reason=None):
        """Create a destruction request for all partner data.

        This is used when a partner exercises their right to erasure (right to be forgotten).
        It creates a single destruction request that will:
        - Destroy all credentials linked to their projects
        - Create activity for Nextcloud folder deletion
        - Archive/anonymize any consent records

        Args:
            partner_id: ID of the partner requesting data erasure
            reason: Optional reason for the request

        Returns:
            The created destruction request record
        """
        partner = self.env['res.partner'].browse(partner_id)
        if not partner.exists():
            raise UserError("Contact introuvable.")

        # Check if there's already a pending/approved request for this partner
        existing = self.search([
            ('partner_id', '=', partner_id),
            ('state', 'in', ['pending', 'approved']),
        ], limit=1)
        if existing:
            raise UserError(
                self.env._('A destruction request already exists for %(name)s: %(num)s', name=partner.name, num=existing.certificate_number)
            )

        # Find or create a generic retention policy
        policy = self.env['privacy.retention.policy'].search([
            ('destruction_method', '=', 'anonymize'),
        ], limit=1)

        vals = {
            'request_type': 'erasure_right',
            'partner_id': partner_id,
            'trigger_date': fields.Datetime.now(),
            'scheduled_date': fields.Date.today(),
            'notes': reason or f"Demande de droit à l'effacement de {partner.name}",
        }

        if policy:
            vals['policy_id'] = policy.id

        # Attach all classified documents for this partner (scoped to company)
        classifications = self.env['privacy.document.classification'].search([
            ('subject_partner_id', '=', partner_id),
            ('active', '=', True),
            ('company_id', 'in', [self.env.company.id, False]),
        ])
        if classifications:
            vals['classification_ids'] = [(6, 0, classifications.ids)]

        # Link to any consent if exists
        consent = self.env['privacy.consent'].search([
            ('subject_partner_id', '=', partner_id),
        ], limit=1)
        if consent:
            vals['consent_id'] = consent.id

        request = self.create(vals)
        default_reason = "Demande de droit à l'effacement"
        request.message_post(
            body=f"Demande de destruction créée pour le contact {partner.name}. "
                 f"Raison : {reason or default_reason}",
            message_type="notification",
        )

        _logger.info(
            "Created destruction request %s for partner %s",
            request.certificate_number, partner.name
        )
        return request

    @api.model
    def cron_process_scheduled_destructions(self):
        """Execute destruction requests already approved by a Privacy Officer.

        Auto-approval was removed in v18.0.3.1.0: Loi 25 accountability requires
        an explicit officer decision before any destruction. Pending requests
        past their scheduled_date now trigger an activity for manual review.
        """
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_process_scheduled_destructions()
        today = fields.Date.today()

        # Flag pending requests past their scheduled date (manual review required)
        pending = self.search([
            ("state", "=", "pending"),
            ("scheduled_date", "<=", today),
        ])
        for request in pending:
            # A request whose consent still justifies something is not
            # put before anyone for approval, since the approval would be refused. The
            # reason goes to its thread once; the task comes the day the hold lifts.
            block = request._privacy_job_block()
            request._privacy_note_job_block(block)
            if block:
                continue
            # Avoid duplicate activities
            existing = request.activity_ids.filtered(
                # Par identifiant, pas par nom : le nom se lit dans la langue du cron.
                lambda a: a.activity_type_id
                == self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
            ) - request.hold_activity_id
            if existing:
                continue
            # The job runs as the system account and the "To-Do" type
            # has no default user, so the task went to that account, which nobody reads.
            # It goes to someone who can approve: `write` on the request is the privacy
            # manager's right, the one `action_approve` asks for.
            user = self._privacy_responsible_user(request, operation="write")
            if not user:
                # Nobody to ask: nothing is created, so it comes at the first run after a
                # privacy officer is named or restored.
                _logger.warning(
                    "privacy.destruction.request %s awaits approval and nobody can be "
                    "asked: name a privacy officer", request.id)
                continue
            request.activity_schedule(
                "mail.mail_activity_data_todo",
                summary="Demande de destruction en attente d'approbation",
                note=(
                    f"La demande {request.certificate_number} a atteint sa date "
                    f"prévue et requiert une approbation manuelle (Loi 25)."
                ),
                user_id=user.id,
                # The assignee's today, not the server's: under the system account it is
                # the UTC date, already tomorrow or still yesterday for someone else.
                date_deadline=fields.Date.context_today(self.with_context(tz=user.tz or "UTC")),
            )

        # Execute already-approved requests (officer gate still applies inside)
        approved = self.search([
            ("state", "=", "approved"),
            ("scheduled_date", "<=", today),
        ])
        for request in approved:
            # A request that the execution would refuse for a reason that does not
            # change from one day to the next is left alone, its reason written ONCE to its
            # thread: its sole object is a consent that still justifies something (a
            # "consent" request, or a right-to-erasure request with nothing else to
            # destroy), or it has no recorded approver. Without this, the refusal came back
            # as a failure message every day.
            # ⚠ The memory of a FAILED execution is not cleared here: it is cleared by the
            # execution that succeeds (below), or replaced by another reason.
            block = request._privacy_job_block()
            if block:
                request._privacy_note_job_block(block)
                continue
            # ⚠ Point de sauvegarde PAR DEMANDE. Le cron n'a aucun commit : tout se
            # joue dans une seule transaction. Sans ce savepoint, une exécution qui
            # échoue à mi-chemin restait VALIDÉE en base (destruction à moitié
            # faite, demande toujours « approved », aucun certificat). Et un
            # `rollback()` nu aurait été pire : il aurait aussi annulé les
            # destructions déjà réussies aux itérations précédentes et les activités
            # de revue créées plus haut.
            try:
                with self.env.cr.savepoint():
                    request.action_execute()
            except Exception as e:
                _logger.exception(
                    "Cron failed to execute destruction %s: %s",
                    request.certificate_number, e,
                )
                # Le savepoint a défait l'exécution partielle ; ce message-ci
                # s'écrit donc dans une transaction saine et survit.
                # UNE fois par raison. Une demande que l'exécution
                # refuse pour la même raison chaque nuit (aucune évaluation
                # d'anonymisation, par exemple) recevait le même message chaque nuit.
                request._privacy_note_job_block((
                    "failed:%s" % hashlib.sha256(str(e).encode()).hexdigest()[:16],
                    f"Échec de l'exécution : {e}. La destruction a été "
                    f"entièrement annulée, la demande reste à exécuter.",
                ))
            else:
                request._privacy_note_job_block(None)

    @api.model
    def cron_create_destruction_requests(self):
        """Create destruction requests for consents that have exceeded retention."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_create_destruction_requests()
        Consent = self.env["privacy.consent"]
        Policy = self.env["privacy.retention.policy"]

        policies = Policy.search([("active", "=", True)])
        held = 0

        for policy in policies:
            # Determine trigger condition
            if policy.trigger_on == "expiration":
                domain = [
                    ("status", "=", "expired"),
                    ("purpose_id", "=", policy.purpose_id.id),
                ]
            elif policy.trigger_on == "withdrawal":
                domain = [
                    ("status", "=", "withdrawn"),
                    ("purpose_id", "=", policy.purpose_id.id),
                ]
            else:  # both
                domain = [
                    ("status", "in", ["expired", "withdrawn"]),
                    ("purpose_id", "=", policy.purpose_id.id),
                ]

            consents = Consent.search(domain)

            for consent in consents:
                # Check if destruction request already exists
                existing = self.search([
                    ("consent_id", "=", consent.id),
                    ("state", "!=", "cancelled"),
                ], limit=1)

                if existing:
                    continue

                # 🔴 The proof does not leave before what it justifies.
                # A recording consent was proposed for destruction 30 days after its end,
                # while the meeting record made under it stays on file for years. Such a
                # consent is skipped, and the job says so; it is proposed at the first run
                # after what it justifies is gone.
                hold = consent.sudo()._privacy_justification_summary()
                if hold:
                    held += 1
                    _logger.info(
                        "privacy.consent %s is not proposed for destruction: it is still "
                        "the proof for %s", consent.id, hold)
                    continue

                # Determine trigger date
                if consent.status == "expired":
                    trigger_date = consent.expires_at or consent.write_date
                else:
                    trigger_date = consent.withdrawn_at or consent.write_date

                # Calculate scheduled date
                scheduled_date = (trigger_date + timedelta(days=policy.retention_days)).date()

                # Create destruction request
                self.create({
                    "consent_id": consent.id,
                    "policy_id": policy.id,
                    "trigger_date": trigger_date,
                    "scheduled_date": scheduled_date,
                })
        if held:
            _logger.info(
                "privacy_consent: %s consent(s) kept out of the destruction requests, "
                "still the proof for something", held)
        return held
