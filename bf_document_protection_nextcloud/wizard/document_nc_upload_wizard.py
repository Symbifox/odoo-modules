import posixpath

from odoo import models
from odoo.exceptions import UserError

from odoo.addons.bf_document_nextcloud_sync.models.nextcloud_document_config import (
    _sanitize_nc_path,
)

from ..models.nc_tools import guarding_puts


class DocumentNcUploadWizard(models.TransientModel):
    _inherit = "document.nc.upload.wizard"

    def action_upload(self):
        """A new version of a protected mandate's document, or one written in
        a protected mandate's folder: the PDF lands on Nextcloud locked with
        the mandate's password. The version kept in
        Odoo stays in clear. A file that is not a PDF, or a signed PDF, is
        uploaded as it is and named in a note on the document. When the PDF
        cannot be protected, nothing is uploaded."""
        self.ensure_one()
        Protection = self.env["bf.document.protection"]
        record = Protection._bf_nc_protected_record(self.document_id)
        left = []
        # The path the parent writes (see its action_upload): the guard
        # protects that file and nothing else.
        expected = _sanitize_nc_path(self.nc_file_path or "")
        if expected.endswith("/") and self.file_name:
            expected += self.file_name

        def guard(path, content, content_type):
            if path != expected:
                raise UserError(
                    self.env._("Unexpected deposit on Nextcloud (%(path)s): nothing was sent.", path=path)
                )
            # The document's mandate, else the protected mandate whose
            # folder receives the file: the path is typed in the wizard, and
            # the parent writes it before checking it.
            target = record or Protection._bf_nc_folder_mandate(path)
            if not target:
                return content
            # Judged by the name the file takes on Nextcloud, not the local
            # one: « facture.html » sent as « Plan.pdf » is a PDF there
            #. The header decides as well.
            name = posixpath.basename(path)
            state, out = Protection._bf_nc_protect_file(
                name, content, content_type, Protection._bf_nc_plan(target)
            )
            if state in ("not_pdf", "signed"):
                left.append((target, name, state))
            return out

        with guarding_puts(guard):
            result = super().action_upload()
        for target in {item[0] for item in left}:
            Protection._bf_nc_note(target, [(n, s) for t, n, s in left if t == target])
        return result
