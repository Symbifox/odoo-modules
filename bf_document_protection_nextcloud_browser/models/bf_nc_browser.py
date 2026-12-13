import posixpath
from contextvars import ContextVar

from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.bf_document_protection_nextcloud.models.nc_tools import guarding_puts

# 🔴 Not a context key: a context travels with RPC calls. Set only by
# root_file_attachments below, for the pieces it copies.
_COPY = ContextVar("bf_document_protection_nextcloud_browser_copy", default=None)

LEFT_AS_IS = ("not_pdf", "signed")


class BfNcBrowser(models.TransientModel):
    _inherit = "bf.nc.browser"

    # -- which protection a file sent to Nextcloud follows -------------------

    def _bf_nc_target(self, record, path):
        """What protects a file sent to ``path``: the protected record it is
        sent from, else the protected mandate whose folder holds ``path``
        (bf_document_protection_nextcloud). The folder decides as much as the
        record: a file dropped from the top-bar panel or the standalone
        browser (no record), or from a contact, lands in the mandate's folder
        all the same."""
        return record or self.env["bf.document.protection"]._bf_nc_folder_mandate(path)

    def _bf_nc_guard(self, record):
        """A guard for ``guarding_puts`` (see bf_document_protection_nextcloud)
        and the list it fills with the files left as they are."""
        Protection = self.env["bf.document.protection"]
        left = []

        def guard(path, content, content_type):
            target = self._bf_nc_target(record, path)
            if not target:
                return content
            name = posixpath.basename(path)
            state, out = Protection._bf_nc_protect_file(
                name, content, content_type, Protection._bf_nc_plan(target)
            )
            if state in LEFT_AS_IS:
                left.append((target, name, state))
            return out

        return guard, left

    def _bf_nc_notes(self, left):
        Protection = self.env["bf.document.protection"]
        by_record = {}
        for target, name, state in left:
            by_record.setdefault(target, []).append((name, state))
        for target, files in by_record.items():
            Protection._bf_nc_note(target, files)

    # -- a file dropped in a folder ------------------------------------------

    @api.model
    def upload_file(self, model, res_id, rel_path, filename, data_b64):
        """A file dropped in a Nextcloud folder from a record: a PDF of a
        protected mandate (the record's, or the one whose folder receives
        it) lands locked with the mandate's password; a file that is not a
        PDF, or a signed PDF, lands as it is and a note names it. A PDF that
        cannot be protected is refused."""
        # The caller's rights first (the group, then the record): nothing is
        # said about a mandate one may not see, nor any work done for them.
        self._bf_nc_check_access()
        record = self.env["bf.document.protection"]._bf_nc_protected_record(
            self._resolve_record(model, res_id)
        )
        guard, left = self._bf_nc_guard(record)
        with guarding_puts(guard):
            result = super().upload_file(model, res_id, rel_path, filename, data_b64)
        self._bf_nc_notes(left)
        return result

    @api.model
    def root_upload_file(self, rel_path, filename, data_b64):
        """The same, from the top-bar panel or the standalone browser: no
        record, the folder decides."""
        self._bf_nc_check_access()
        guard, left = self._bf_nc_guard(None)
        with guarding_puts(guard):
            result = super().root_upload_file(rel_path, filename, data_b64)
        self._bf_nc_notes(left)
        return result

    # -- chatter attachments copied into a folder ----------------------------

    @api.model
    def root_file_attachments(self, model, res_id, attachment_ids, rel_path=""):
        """Attachments of a chatter copied into a Nextcloud folder: each PDF
        of a protected mandate (the record's, or the one whose folder receives
        it) is copied locked with the mandate's password. A piece that cannot
        be protected is reported among the pieces that failed, not copied;
        the pieces copied as they are (not a PDF, signed PDF) are named in a
        note."""
        self._bf_nc_check_access()
        Protection = self.env["bf.document.protection"]
        record = None
        if isinstance(model, str) and model in self.env:
            record = Protection._bf_nc_protected_record(self._chatter_record(model, res_id))
        left = []
        token = _COPY.set((record, left))
        try:
            result = super().root_file_attachments(model, res_id, attachment_ids, rel_path)
        finally:
            _COPY.reset(token)
        done = set(result.get("done") or [])
        self._bf_nc_notes([item for item in left if item[1] in done])
        return result

    def _put_free(self, config, abs_dir, root, name, raw, mimetype, taken):
        current = _COPY.get()
        if current is None:
            return super()._put_free(config, abs_dir, root, name, raw, mimetype, taken)
        record, left = current
        Protection = self.env["bf.document.protection"]
        try:
            target = self._bf_nc_target(record, posixpath.join(abs_dir, name))
            state = None
            if target:
                state, raw = Protection._bf_nc_protect_file(
                    name, raw, mimetype, Protection._bf_nc_plan(target)
                )
        except UserError:
            raise
        except Exception as error:
            # The parent reports a UserError as a failed piece and goes on;
            # anything else would sink the whole copy.
            raise Protection._bf_nc_error(name) from error
        put = super()._put_free(config, abs_dir, root, name, raw, mimetype, taken)
        if state in LEFT_AS_IS:
            left.append((target, put, state))
        return put
