from odoo import models


class BfProcessNodeResource(models.Model):
    _inherit = "bf.process.node.resource"

    def _bf_doc_records(self):
        """Whose mandate a file of this resource leaves under: its map's, and
        that of the document it cites when that project is protected (a
        procedure of another protected mandate is never served under this
        map's password nor in clear: ``_plan`` refuses the mix). A document
        without project, or of an open project, adds nothing: it leaves under
        the map's mandate."""
        self.ensure_one()
        resource = self.sudo()
        records = [resource.process_id]
        document = resource.document_id
        if (
            document
            and self.env["bf.document.protection"]
            ._mandate_of(document)
            .bf_doc_protected
        ):
            records.append(document)
        return records

    def _bf_doc_served(self, content, name="", mimetype=""):
        """The bytes a QR page or the client portal serves for this resource."""
        self.ensure_one()
        return self.env["bf.document.protection"]._bf_process_served(
            self._bf_doc_records(), content, name=name, mimetype=mimetype
        )
