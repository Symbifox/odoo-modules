from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.bf_document_protection.models.pdf_tools import pdf_state, rewritten


def _header_says_pdf(content):
    """A PDF header in the first kilobyte, outside an archive: what a reader
    opens whatever the file's name says. Same rule as the client portal of
    documents (bf_document_protection_portal)."""
    return (
        bool(content)
        and content[:4] != b"PK\x03\x04"
        and content[257:262] != b"ustar"
        and b"%PDF-" in content[:1024]
    )


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    @api.model
    def _bf_process_plan(self, records):
        """How the PDFs of ``records`` (a process map, and what is drawn in
        it) are protected, or ``None`` when no protected mandate is involved.
        Raises when they mix mandates or when no document type is left
        (``_plan`` with ``required``): nothing is handed out then."""
        doc_type = self.env["bf.document.protection.type"].sudo()._for_process_maps()
        return self._plan(records, doc_type, required=True)

    @api.model
    def _bf_process_served(self, records, content, name="", mimetype=""):
        """The bytes to serve for a file of a process map's step (a file
        someone attached, not one we drew): ``content`` itself when no
        protected mandate is involved, or when it is not a PDF, already needs
        a password or a key, or carries a signature over the whole file;
        locked otherwise. Raises when it is a PDF that cannot be read or
        locked."""
        plan = self._bf_process_plan(records)
        if not plan:
            return content
        state, clear = pdf_state(content, name, mimetype)
        if state == "not_pdf" and _header_says_pdf(content):
            # A PDF under another name or type (« notes.txt », « procedure.docx »)
            # still opens in a reader: locked like any PDF. Bytes that only
            # quote a header and do not read as a PDF stay what their name says.
            second, second_clear = pdf_state(content, "", "application/pdf")
            if second != "unreadable":
                state, clear = second, second_clear
        if state in ("not_pdf", "encrypted", "signed"):
            return content
        if state != "pdf":
            raise UserError(
                self.env._(
                    "“%(file)s” belongs to a protected mandate but cannot be read "
                    "as a PDF. It was not served.",
                    file=name,
                )
            )
        try:
            return self._protect(clear, plan)
        except UserError:
            # A PDF pyHanko reads but cannot rewrite: a lenient rewrite first.
            second = rewritten(clear)
            if second is None:
                raise
            return self._protect(second, plan)
