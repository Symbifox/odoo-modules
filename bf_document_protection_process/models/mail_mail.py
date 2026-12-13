from odoo import models

from odoo.addons.bf_document_protection.models.pdf_tools import rendering_is_open

# The process records an e-mail can leave from: the map, and one of its steps.
PROCESS_MODELS = ("bf.process", "bf.process.node")


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _bf_doc_mandate_record(self):
        """An e-mail sent from a process map of a protected mandate protects
        its PDFs like one of a project or a task. A process map is the
        client's own: no supplier receives it, the reason that kept quotes
        and purchase orders out does not hold."""
        record = super()._bf_doc_mandate_record()
        if record is not None or self.model not in PROCESS_MODELS or not self.res_id:
            return record
        if rendering_is_open():
            return None
        thread = self.env[self.model].sudo().browse(self.res_id).exists()
        if not thread:
            return None
        # A step has no project: its map's mandate decides (its chatter's
        # files are those its QR code serves).
        process = thread.process_id if thread._name == "bf.process.node" else thread
        if not process:
            return None
        mandate = self.env["bf.document.protection"]._mandate_of(process)
        # The map, not the step: the socle reads its mandate from the record
        # it gets (``_plan``), and writes its notes there.
        return process if mandate.bf_doc_protected else None
