from odoo import SUPERUSER_ID, models
from odoo.http import request

from .bf_document_protection import HEAD_SIZE


class IrBinary(models.AbstractModel):
    _inherit = "ir.binary"

    def _bf_doc_from_outside(self, record):
        """True for a request of someone who is not an internal user: a
        portal user, or an anonymous holder of a link (public user).

        An editor's route (Collabora's WOPI, OnlyOffice) is public: the
        document server calls it, as the public user, for an employee who
        opens the file, and hands over the record as that employee
        (``with_user``). Such a record says who reads. A record as superuser (/web/content with a
        token reads it so) says nothing: the request's user decides."""
        if not request:
            return False
        if self.env.user._is_internal():
            return False
        env = record.env
        return env.su or env.uid == SUPERUSER_ID or not env.user._is_internal()

    def _bf_doc_head(self, stream):
        """The first bytes of ``stream`` without reading it all, or ``None``
        when only a full read can tell."""
        if stream.type == "data":
            return stream.data[:HEAD_SIZE]
        if stream.type == "path":
            with open(stream.path, "rb") as file:
                return file.read(HEAD_SIZE)
        fs_attachment = getattr(stream, "fs_attachment", None)
        if stream.type == "fs" and fs_attachment:
            with fs_attachment.open("rb") as file:
                return file.read(HEAD_SIZE)
        return None

    def _get_stream_from(
        self,
        record,
        field_name="raw",
        filename=None,
        filename_field="name",
        mimetype=None,
        default_mimetype="application/octet-stream",
    ):
        """Every file route of Odoo (/web/content, /web/image, « download
        all » of the chatter, project sharing) streams through here. A file
        of a protected mandate's project or task, served outside: a PDF is
        locked; anything else leaves as it is and is noted once."""
        stream = super()._get_stream_from(
            record,
            field_name=field_name,
            filename=filename,
            filename_field=filename_field,
            mimetype=mimetype,
            default_mimetype=default_mimetype,
        )
        # A link (type « url ») holds no bytes of ours. Every other stream is
        # read, whatever it is: « data », « path », and « fs » (fs_attachment,
        # the object storage that often holds most files).
        if stream.type == "url" or not self._bf_doc_from_outside(record):
            return stream
        Protection = self.env["bf.document.protection"].sudo()
        owner = Protection._bf_portal_record(record)
        if not owner:
            return stream
        attachment = record.sudo() if record._name == "ir.attachment" else None
        # What is STORED decides, never the name or the type the address asks
        # for (/web/content/<id>/x.txt, ?filename=, ?mimetype=: finding 2). A
        # binary field has neither: its header decides.
        name = (attachment.name if attachment else "") or ""
        mimetype = (attachment.mimetype if attachment else "") or ""
        state, content = Protection._bf_portal_protect(
            owner, stream.read, name, mimetype, head=self._bf_doc_head(stream)
        )
        if state in ("not_pdf", "signed"):
            Protection._bf_portal_note(owner, attachment, state, name)
            return stream
        if state != "protected":
            return stream
        stream.type = "data"
        stream.data = content
        stream.path = None
        stream.size = len(content)
        stream.mimetype = "application/pdf"
        # Never answered « not modified » from what a browser kept: its copy
        # may be the clear one.
        stream.etag = False
        stream.conditional = False
        stream.last_modified = None
        return stream
