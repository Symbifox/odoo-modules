from odoo import models

from odoo.addons.bf_document_protection.models.pdf_tools import rendering_open

from .bf_document_protection import preparing_reports


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        """A report rendered as a document to sign comes out in clear (the
        signers sign it in clear) and is recorded: the signed document is
        locked at sealing, under the type that lists it."""
        seen = preparing_reports()
        if seen is None:
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        seen.append(self._get_report(report_ref))
        with rendering_open():
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
