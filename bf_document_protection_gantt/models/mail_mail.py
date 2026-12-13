from odoo import models

from odoo.addons.bf_document_protection.models.pdf_tools import rendering_is_open


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _bf_doc_mandate_record(self):
        """An e-mail sent from a standalone timeline whose referenced project
        is a protected mandate protects its PDFs like one of a project or a
        task (the timeline of a project is the project's: already covered)."""
        record = super()._bf_doc_mandate_record()
        if record is not None or self.model != "bf.gantt.plan" or not self.res_id:
            return record
        if rendering_is_open():
            return None
        plan = self.env["bf.gantt.plan"].sudo().browse(self.res_id).exists()
        if not plan:
            return None
        mandate = self.env["bf.document.protection"]._mandate_of(plan)
        return plan if mandate.bf_doc_protected else None
