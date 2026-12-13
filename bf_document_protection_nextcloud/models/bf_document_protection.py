import hashlib
import hmac
import posixpath
import unicodedata

from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.bf_document_protection.models.bf_document_protection_type import (
    MANDATE_MODELS,
)
from odoo.addons.bf_document_protection.models.pdf_tools import (
    _MAX_SIGNATURES,
    _open,
    pdf_state,
    rewritten,
)

# Kept for the callers that name the mandate's own records. A deposit on
# Nextcloud protects more: any record that carries a project (a task, a
# project document, one of its versions, a meeting record, a project update),
# and a project document whose matrix belongs to a project. Unlike an e-mail,
# a deposit sends nothing to a supplier: the rule that kept quotes out
# of the e-mail protection does not hold here.
NC_MANDATE_MODELS = MANDATE_MODELS + ("project.document",)


def _norm_folder(path):
    """A Nextcloud folder as one comparable form: one leading slash (a folder
    typed without it is the same folder), no trailing one, NFC."""
    path = posixpath.normpath("/" + (path or "").strip().lstrip("/"))
    return unicodedata.normalize("NFC", path).rstrip("/") or "/"


def _signed_behind_owner_password(content):
    """A PDF restricted by an owner password only (anyone opens it) whose
    signature covers it whole: encrypting it again would break the
    signature.

    🔴 Not pdf_tools._has_intact_signature: on an encrypted PDF the values
    of a signature dictionary are proxies that ``bytes()`` refuses, so it
    answers False for every such PDF."""
    try:
        from pyhanko.sign.validation import validate_pdf_signature
        from pyhanko.sign.validation.status import SignatureCoverageLevel
        from pyhanko_certvalidator import ValidationContext

        reader = _open(content)
        if reader is None or not reader.encrypted:
            return False
        if reader.decrypt("").status.name == "FAILED":
            return False
        for signature in reader.embedded_signatures[:_MAX_SIGNATURES]:
            try:
                if signature.evaluate_signature_coverage() != SignatureCoverageLevel.ENTIRE_FILE:
                    continue
                context = ValidationContext(trust_roots=[signature.signer_cert], allow_fetching=False)
                status = validate_pdf_signature(
                    signature, signer_validation_context=context, skip_diff=True
                )
                if status.intact and status.valid:
                    return True
            except Exception:
                continue
    except Exception:
        return False
    return False


def _header_says_pdf(content):
    """A PDF header in the first kilobyte, outside an archive: what a reader
    opens whatever the file's name says."""
    return bool(content) and content[:4] != b"PK\x03\x04" and content[257:262] != b"ustar" and (
        b"%PDF-" in content[:1024]
    )


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    @api.model
    def _bf_nc_mandate(self, record):
        """The project whose protection a deposit of ``record``'s files
        follows (as superuser, possibly empty): the project itself, the
        record's ``project_id``, or for a project document without one, the
        project of its matrix."""
        Project = self.env["project.project"].sudo()
        if not record or len(record) != 1:
            return Project
        record = record.sudo()
        if record._name == "project.document.version":
            # Its project is its document's; a document of a matrix only
            # has none.
            record = record.document_id
        mandate = self._mandate_of(record)
        if record._name == "project.document" and "matrix_id" in record._fields:
            # The text of a matrix is its project's, whatever project the
            # document is filed under (finding 6b).
            matrix = record.matrix_id.project_id
            if matrix and matrix != mandate:
                if matrix.bf_doc_protected and mandate.bf_doc_protected:
                    raise UserError(
                        self.env._(
                            "This document belongs to two protected mandates (its project "
                            "and its matrix's). Nothing was deposited on Nextcloud."
                        )
                    )
                if matrix.bf_doc_protected or not mandate:
                    mandate = matrix
        if (
            record._name == "project.knowledge.matrix"
            and not mandate.bf_doc_protected
            and "project.document" in self.env
            and "matrix_id" in self.env["project.document"]._fields
        ):
            # A matrix is the text of the documents that point to it: one of
            # a protected mandate protects it, whatever the matrix's own
            # project.
            documents = self.env["project.document"].sudo().with_context(
                active_test=False
            ).search([("matrix_id", "=", record.id)])
            protected = Project.union(
                *(self._mandate_of(document) for document in documents)
            ).filtered("bf_doc_protected")
            if len(protected) > 1:
                raise UserError(
                    self.env._(
                        "This matrix is the text of documents of several protected "
                        "mandates. Nothing was deposited on Nextcloud."
                    )
                )
            if protected:
                mandate = protected
        return mandate or Project

    @api.model
    def _bf_nc_folder_mandate(self, path):
        """The protected mandate whose Nextcloud folder holds ``path``, as
        superuser, or ``None``: the file lands there, whoever sends it.

        The deepest project folder holding ``path`` decides, among ALL the
        active projects, protected or not: an open project with its own
        subfolder deposits in clear, even under a protected mandate's folder. When projects share the deepest
        folder (by default, every project of a client opens the client's
        folder) and one of them is protected, its password applies; two
        protected ones with different passwords: refused. An archived
        project counts only when it is protected: archiving a mandate does
        not lift the guard of its folder, unless an
        active protected mandate shares the folder: that one decides."""
        Project = self.env["project.project"].sudo().with_context(active_test=False)
        if not Project.search_count([("bf_doc_protected", "=", True)], limit=1):
            return None
        field = "nc_browser_folder" if "nc_browser_folder" in Project._fields else "nc_documents_folder"
        target = _norm_folder(path)
        best, depth = Project, -1
        candidates = Project.search(
            ["|", ("active", "=", True), ("bf_doc_protected", "=", True)]
        )
        for project in candidates:
            folder = project[field]
            if not folder:
                continue
            folder = _norm_folder(folder)
            if target != folder and not target.startswith(folder.rstrip("/") + "/"):
                continue
            if len(folder) > depth:
                best, depth = project, len(folder)
            elif len(folder) == depth:
                best |= project
        protected = best.filtered("bf_doc_protected")
        if not protected:
            return None
        if protected.filtered("active"):
            # An active protected mandate takes the folder from archived ones
            # a client's new mandate is
            # not closed by an old one sharing its folder.
            protected = protected.filtered("active")
        if len(protected) > 1:
            plans = {
                (plan[1].id, plan[2]) if plan else None
                for plan in (self._bf_nc_plan(p) for p in protected)
            }
            if len(plans) > 1:
                raise UserError(
                    self.env._(
                        "This Nextcloud folder belongs to several protected mandates with "
                        "different passwords. Nothing was sent: deposit the file from the "
                        "project itself, or give each mandate its own subfolder."
                    )
                )
        return protected[:1]

    @api.model
    def _bf_nc_protected_record(self, record):
        """``record`` as superuser when its files belong to a protected
        mandate (see ``_bf_nc_mandate``); else ``None``. The caller has
        checked that its user may read it."""
        if not record:
            return None
        record = record.sudo().exists()
        if len(record) != 1:
            return None
        return record if self._bf_nc_mandate(record).bf_doc_protected else None

    @api.model
    def _bf_nc_plan(self, record):
        """The protection of the PDFs of ``record`` deposited on Nextcloud, or
        ``None`` when its type protects nothing. Raises when no document type
        is left: nothing is deposited then."""
        doc_type = self.env["bf.document.protection.type"].sudo()._for_nextcloud_deposits()
        mandate = self._bf_nc_mandate(record)
        return self._plan(mandate or record, doc_type, required=True)

    @api.model
    def _bf_nc_seal(self, plan):
        """What a deposited copy depends on, sealed with the database secret:
        the mandate, the type, its settings and the password. It changes when
        any of them does (a renewed password, a type changed), so that a
        deposit compared by fingerprint is written again. Empty without
        protection."""
        if not plan:
            return ""
        projects, doc_type, password = plan
        settings = ",".join(
            str(doc_type[field])
            for field in ("encrypt", "watermark", "allow_print", "allow_copy", "allow_modify")
        )
        secret = self.env["ir.config_parameter"].sudo().get_param("database.secret", "")
        if not secret:
            # A seal under an empty key would let a stored fingerprint be
            # checked offline against guessed passwords.
            raise UserError(self.env._("The database has no secret: nothing is deposited on Nextcloud."))
        return hmac.new(
            secret.encode(),
            f"{projects.id}:{doc_type.id}:{settings}:{password}".encode(),
            hashlib.sha256,
        ).hexdigest()

    def _bf_nc_error(self, name):
        return UserError(
            self.env._(
                "The PDF “%(file)s” could not be protected. It was not deposited "
                "on Nextcloud.",
                file=name,
            )
        )

    @api.model
    def _bf_nc_protect_file(self, name, content, mimetype, plan):
        """``(state, bytes to deposit)`` for a file of a protected mandate.

        - ``"protected"``: a PDF, locked according to ``plan``;
        - ``"encrypted"``: a PDF that already needs a password or a key,
          deposited as it is;
        - ``"not_pdf"``, ``"signed"``: deposited as they are, for the caller
          to name in a note;
        - ``"pdf"``: a PDF the type leaves as it is (``plan`` is ``None``).

        Raises, naming the file, when a PDF cannot be read or protected: the
        caller deposits nothing."""
        state, clear = pdf_state(content, name, mimetype)
        if state == "not_pdf" and _header_says_pdf(content):
            # A PDF under another name (« facture.html ») still opens in a
            # reader: protected like any PDF. Bytes that only quote a header
            # and do not read as a PDF stay what their name says.
            second, second_clear = pdf_state(content, "", "application/pdf")
            if second != "unreadable":
                state, clear = second, second_clear
        if state == "unreadable":
            raise self._bf_nc_error(name)
        if state == "pdf" and clear is not content and _signed_behind_owner_password(content):
            return "signed", content
        if state != "pdf" or not plan:
            return state, content
        try:
            return "protected", self._protect(clear, plan)
        except UserError as error:
            # A PDF pyHanko reads but cannot rewrite (a shifted object
            # offset): a lenient rewrite first, then give up.
            second = rewritten(clear)
            if second is None:
                raise self._bf_nc_error(name) from error
            try:
                return "protected", self._protect(second, plan)
            except UserError as again:
                raise self._bf_nc_error(name) from again

    @api.model
    def _bf_nc_note(self, record, files, lang=None):
        """An internal note on ``record`` naming the files deposited on
        Nextcloud without protection, ``files`` being ``(name, state)``. It
        notifies nobody and needs no sender address."""
        if not files:
            return
        env = self.with_context(lang=lang or self.env.user.lang or self.env.lang).env
        names = [
            env._("%(file)s (signed PDF)", file=name)
            if state == "signed"
            else env._("%(file)s (not a PDF)", file=name)
            for name, state in files
        ]
        record.sudo().with_context(lang=env.lang)._message_log(
            body=env._(
                "Deposited on Nextcloud without protection: %(files)s.",
                files=", ".join(names),
            ),
        )
