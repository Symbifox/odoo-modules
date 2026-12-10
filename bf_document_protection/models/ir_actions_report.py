from odoo import models

from .bf_document_protection_type import MANDATE_MODELS
from .pdf_tools import rendering_is_open


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _bf_doc_plan(self, report, res_ids):
        if not res_ids or report.report_type != "qweb-pdf" or not report.model:
            return None
        if rendering_is_open():
            return None
        records = self.env[report.model].sudo().browse(res_ids).exists()
        if not records:
            return None
        doc_type = self.env["bf.document.protection.type"].sudo()._for_report(report)
        return self.env["bf.document.protection"]._plan(
            records, doc_type, required=report.model in MANDATE_MODELS
        )

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        """Protect every PDF report of a protected mandate that a document
        type covers: the reports of projects and tasks (default type), and
        any other report a type lists.

        Every caller of this entry point is covered: the print buttons, the
        portal, and the attachments an e-mail template generates.

        ⚠️ ``_pre_render_qweb_pdf`` and ``_render_qweb_pdf_prepare_streams``
        still hand back clear streams to whoever calls them directly. Today
        only accounting does (invoice e-mails), and invoices carry no mandate.
        PDFs drawn outside the report engine (processes, Gantt export,
        document versions, attachments already in the chatter) are not
        covered yet."""
        if isinstance(res_ids, int):
            res_ids = [res_ids]
        plan = self._bf_doc_plan(self._get_report(report_ref), res_ids)
        if not plan:
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        # A report that keeps a copy of what it prints would keep it in clear,
        # and would hand back that clear copy at the next print.
        content, kind = super(
            IrActionsReport, self.with_context(report_pdf_no_attachment=True)
        )._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        if kind != "pdf" or not isinstance(content, bytes):
            # Only in test mode without force_report_rendering: HTML instead
            # of a PDF, nothing to lock.
            return content, kind
        return self.env["bf.document.protection"]._protect(content, plan), kind
