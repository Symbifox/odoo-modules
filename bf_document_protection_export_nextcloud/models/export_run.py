import hashlib
import io
import logging
import posixpath
import zipfile

from odoo import models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# The text renderings Odoo makes of a document (bf_document_export: sections
# in HTML, record in JSON, a body rendered in HTML when no PDF is made).
GENERATED_TEXT = (".html", ".htm", ".xhtml", ".mhtml", ".mht", ".json")


class BfDocumentExportRun(models.Model):
    _inherit = "bf.document.export.run"

    def _deliver(self, content, manifest):
        """The copy deposited on Nextcloud carries the documents of a
        protected mandate locked (see ``_bf_nc_protect_archive``). The ZIP
        kept in Odoo is left as it was built."""
        template = self.template_id
        if not template.nc_config_id or self.user_id != template.user_id or self.document_ids:
            # The parent deposits nothing then (see bf_document_export_nextcloud).
            return super()._deliver(content, manifest)
        content, manifest, report = self._bf_nc_protect_archive(content, manifest)
        result = super()._deliver(content, manifest)
        if report and self.delivery_state in ("done", "partial"):
            try:
                # Its own savepoint: a failure here must not roll back the
                # deposit's file states, or the locked copies would never be
                # recognised again.
                with self.env.cr.savepoint():
                    self._bf_nc_after_deposit(report)
            except Exception:
                _logger.exception("Export %s: the protection report could not be written", self.id)
        return result

    def _bf_nc_protect_archive(self, content, manifest):
        """``(content, manifest, report)`` to deposit: the files of each
        document of a protected mandate protected for Nextcloud, their
        fingerprints sealed with the protection.

        A document whose PDF cannot be protected, or left without a document
        type, is withheld: its files leave the archive and its code joins the
        documents not read this time, so that the deposit keeps what
        Nextcloud holds of it instead of moving it to the archives.

        ``report`` is ``None`` when no document of a protected mandate is in
        the export: the archive goes as it is."""
        self.ensure_one()
        Protection = self.env["bf.document.protection"]
        owners = manifest.get("owners")
        if owners is None:
            # A registry export that does not name the document behind each
            # file (bf_document_export older than 18.0.1.1.5): a protected
            # mandate's files cannot be told apart, nothing is deposited.
            if any(Protection._bf_nc_protected_record(d) for d in self._documents()):
                raise UserError(
                    self.env._(
                        "Documents of a protected mandate are in this export, but the "
                        "registry export does not say which files are theirs (update "
                        "bf_document_export). Nothing was deposited on Nextcloud."
                    )
                )
            return content, manifest, None
        by_document = {}
        for path, document_id in owners.items():
            by_document.setdefault(document_id, []).append(path)
        documents = self.env["project.document"].sudo().browse(list(by_document)).exists()
        protected = []
        for document in documents:
            try:
                record = Protection._bf_nc_protected_record(document)
            except UserError as error:
                # Two protected mandates claim it: withheld below.
                record = error
            if record:
                protected.append((document, record))
        if not protected:
            return content, manifest, None

        archive = zipfile.ZipFile(io.BytesIO(content))
        files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
        fingerprints = dict(manifest.get("fingerprints") or {})
        unread = list(manifest.get("unread_documents") or [])
        report = {"protected": [], "withheld": [], "left": {}, "kept_back": []}
        for document, record in protected:
            code = document.code or document.name
            paths = sorted(p for p in by_document[document.id] if p in files)
            locked, sealed, left, kept_back = {}, {}, [], []
            locks = False
            plan = None
            try:
                if isinstance(record, UserError):
                    raise record
                plan = Protection._bf_nc_plan(record)
                seal = Protection._bf_nc_seal(plan)
                for path in paths:
                    state, data = Protection._bf_nc_protect_file(
                        posixpath.basename(path), files[path], "", plan
                    )
                    if state == "not_pdf" and path.rstrip(". ").lower().endswith(GENERATED_TEXT):
                        # Odoo's own text of the document (its sections in
                        # HTML, its record in JSON, a body rendered in HTML):
                        # the whole content in clear, next to the locked PDF.
                        # Not deposited.
                        kept_back.append(path)
                        continue
                    locks = locks or (state == "protected" and plan[1].encrypt)
                    locked[path] = data
                    # Stable while the document and its protection are: the
                    # locked bytes differ at every export, the fingerprint
                    # does not.
                    base = fingerprints.get(path) or hashlib.sha256(files[path]).hexdigest()
                    sealed[path] = hashlib.sha256(
                        f"bf_document_protection:{base}:{seal}".encode()
                    ).hexdigest()
                    if state in ("not_pdf", "signed"):
                        left.append((path, state))
            except Exception as error:  # never in clear: the document is withheld
                # No password in the local variables a trace may carry
                #.
                plan = seal = locked = None
                if not isinstance(error, UserError):
                    _logger.exception("Protection of document %s for Nextcloud failed", document.id)
                for path in paths:
                    del files[path]
                    fingerprints.pop(path, None)
                unread.append(code)
                report["withheld"].append((code, str(error)))
                continue
            files.update(locked)
            fingerprints.update(sealed)
            for path in kept_back:
                del files[path]
                fingerprints.pop(path, None)
            report["kept_back"] += kept_back
            if locks:
                report["protected"].append(code)
            if left:
                report["left"][document.id] = left

        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as out:
            for path in sorted(files):
                out.writestr(path, files[path])
        manifest = dict(manifest, fingerprints=fingerprints, unread_documents=unread)
        return stream.getvalue(), manifest, report

    def _bf_nc_after_deposit(self, report):
        """Say on the export what the protection did, and note on each
        document the files of a protected mandate written in clear by this
        deposit (once per deposit that writes them, not at every export)."""
        self.ensure_one()
        lang = self.user_id.lang or self.env.lang
        env = self.with_context(lang=lang).env
        lines = []
        if report["protected"]:
            lines.append(
                env._(
                    "Protected mandates: %(count)s documents deposited with their PDFs "
                    "locked by their mandate's password (%(codes)s).",
                    count=len(report["protected"]),
                    codes=", ".join(report["protected"][:10])
                    + (" …" if len(report["protected"]) > 10 else ""),
                )
            )
        if report["kept_back"]:
            lines.append(
                env._(
                    "Protected mandates: %(count)s files of their documents' text (sections, "
                    "record) not deposited on Nextcloud.",
                    count=len(report["kept_back"]),
                )
            )
        for code, reason in report["withheld"]:
            lines.append(
                env._(
                    "%(code)s: not deposited, its files on Nextcloud are kept as they "
                    "were (%(reason)s)",
                    code=code,
                    reason=reason,
                )
            )
        State = self.env["bf.document.export.nc.file"].sudo()
        Protection = self.env["bf.document.protection"]
        for document_id, left in report["left"].items():
            written = set(
                State.search(
                    [
                        ("template_id", "=", self.template_id.id),
                        ("run_id", "=", self.id),
                        ("state", "=", "present"),
                        ("path", "in", [path for path, _state in left]),
                    ]
                ).mapped("path")
            )
            files = [(posixpath.basename(p), s) for p, s in left if p in written]
            if files:
                document = self.env["project.document"].browse(document_id)
                Protection._bf_nc_note(document, files, lang=lang)
        vals = {"delivery_log": "\n".join(filter(None, [self.delivery_log] + lines))}
        if report["withheld"]:
            vals["delivery_state"] = "partial"
        self.write(vals)
