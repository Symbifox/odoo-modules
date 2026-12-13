import logging

import psycopg2

from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.bf_document_protection.models.bf_document_protection_type import (
    MANDATE_MODELS,
)
from odoo.addons.bf_document_protection.models.pdf_tools import (
    _is_pdf_candidate,
    pdf_state,
    rewritten,
)

_logger = logging.getLogger(__name__)

def _header_says_pdf(content):
    """A PDF header in the first kilobyte, outside an archive: what a reader
    opens whatever the file's name says (same rule as the Nextcloud
    deposits)."""
    return (
        bool(content)
        and content[:4] != b"PK\x03\x04"
        and content[257:262] != b"ustar"
        and b"%PDF-" in content[:1024]
    )


# Enough bytes to tell a PDF by its header (readers accept it anywhere in the
# first kilobyte) and an archive by its signature.
HEAD_SIZE = 1024


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    @api.model
    def _bf_portal_record(self, record):
        """The project or task of a protected mandate whose file ``record``
        is, as superuser, or ``None``: an attachment of the project or the
        task, or of a message of their chatter; or the project or the task
        itself (a binary field). Same list as the e-mails (
        2026-12-08 and 2026-12-10): files of quotes, purchase orders… are not
        touched (a supplier must never receive a client's password)."""
        record = record.sudo()
        if record._name == "ir.attachment":
            if len(record) != 1 or record.type != "binary":
                return None
            owners = self._bf_portal_owners(record)
        elif record._name in MANDATE_MODELS and len(record) == 1:
            owners = [record]
        else:
            return None
        protected = [owner for owner in owners if self._mandate_of(owner).bf_doc_protected]
        if not protected:
            return None
        mandates = {self._mandate_of(owner).id for owner in owners}
        if len(mandates) > 1:
            # A file of a protected mandate also carried by another
            # mandate's record or message: no single password to use, and
            # nobody should receive a client's document under another
            # client's name. Not served (fail closed, as ``_plan``).
            raise self._bf_portal_error(record.name or "")
        return protected[0]

    @api.model
    def _bf_portal_owners(self, attachment):
        """The projects and tasks ``attachment`` belongs to, as superuser:
        the record it is attached to, and the record of every message that
        carries it. A file a message carries need not be attached to that
        message's record: an e-mail imported into a task leaves its files
        with no owner, and a merged task leaves them on the other task; the
        portal still serves them from the task's chatter."""
        Message = self.env["mail.message"].sudo()
        pairs = []
        model, res_id = attachment.res_model, attachment.res_id
        if model == "mail.message" and res_id:
            message = Message.browse(res_id).exists()
            model, res_id = message.model, message.res_id
        pairs.append((model, res_id))
        for message in Message.search([("attachment_ids", "in", attachment.ids)]):
            pairs.append((message.model, message.res_id))
        owners = []
        for model, res_id in pairs:
            if model in MANDATE_MODELS and res_id:
                owner = self.env[model].sudo().browse(res_id).exists()
                if owner and owner not in owners:
                    owners.append(owner)
        return owners

    @api.model
    def _bf_portal_error(self, name):
        return UserError(
            self.env._(
                "The PDF “%(file)s” belongs to a protected mandate but could not be "
                "protected. It was not served.",
                file=name,
            )
        )

    @api.model
    def _bf_portal_protect(self, records, read, name="", mimetype="", head=None):
        """``(state, bytes)`` for a file of ``records`` (the fiches of a
        protected mandate) served on the portal, ``read`` giving its bytes:

        - ``"protected"``: a PDF, locked under the e-mail attachments' type;
        - ``"encrypted"``: a PDF already locked, served as it is;
        - ``"not_pdf"``, ``"signed"``: served as they are, for the caller to
          name in a note;
        - ``"open"``: the type protects nothing (``bytes`` is ``None`` when
          the file was not read).

        Files the name or type says are not PDFs are not read in full.
        Raises, naming the file, when a PDF cannot be read or locked: it is
        not served."""
        if (
            head is not None
            and not _is_pdf_candidate(head, name, mimetype)
            and not _header_says_pdf(head)
        ):
            return "not_pdf", None
        content = read()
        state, clear = pdf_state(content, name, mimetype)
        if state == "not_pdf" and _header_says_pdf(content):
            # A PDF under another name or type (« scan », « notes.txt ») still
            # opens in a reader: protected like any PDF. Bytes that only quote
            # a header and do not read as a PDF stay what their name says.
            second, second_clear = pdf_state(content, "", "application/pdf")
            if second != "unreadable":
                state, clear = second, second_clear
        if state == "unreadable":
            raise self._bf_portal_error(name)
        if state in ("not_pdf", "signed", "encrypted"):
            return state, content
        doc_type = (
            self.env["bf.document.protection.type"].sudo()._for_mail_attachments()
        )
        plan = self._plan(records, doc_type, required=True)
        if not plan:
            return "open", content
        try:
            return "protected", self._protect(clear, plan)
        except UserError as error:
            # A PDF pyHanko reads but cannot rewrite: a lenient rewrite first.
            second = rewritten(clear)
            if second is None:
                raise self._bf_portal_error(name) from error
            try:
                return "protected", self._protect(second, plan)
            except UserError as again:
                raise self._bf_portal_error(name) from again

    @api.model
    def _bf_portal_note(self, record, attachment, state, name):
        """Once per file: a note on ``record`` naming ``attachment``, served on
        the portal without protection. It notifies nobody and needs no sender
        address. In its own savepoint: a note that cannot be written never
        stops the download (a read-only cursor excepted: see below)."""
        if not attachment or attachment.sudo().bf_doc_portal_noted:
            return
        project = self._mandate_of(record)
        lang = project.user_id.lang or self.env.company.partner_id.lang or self.env.lang
        env = self.with_context(lang=lang).env
        label = (
            env._("%(file)s (signed PDF)", file=name)
            if state == "signed"
            else env._("%(file)s (not a PDF)", file=name)
        )
        try:
            with self.env.cr.savepoint():
                attachment.sudo().bf_doc_portal_noted = True
                record.sudo().with_context(lang=lang)._message_log(
                    body=env._(
                        "Served on the portal without protection: %(files)s.",
                        files=label,
                    ),
                )
        except psycopg2.errors.ReadOnlySqlTransaction:
            # /web/content runs on a read-only cursor first: Odoo replays the
            # request on a read/write one, where the note is written.
            raise
        except Exception:  # noqa: BLE001
            _logger.warning(
                "Portal note on %s not written (file %s)", record, name, exc_info=True
            )
            return
