from odoo import models

from .pdf_lock import lock_pdf, rendering_is_open


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        """Lock every PDF of a response whose survey sets a PDF password.

        Any report on responses is covered, this module's or another's, so
        that no print button hands out the same answers in clear.

        ⚠️ Only this entry point is locked. ``_pre_render_qweb_pdf`` and
        ``_render_qweb_pdf_prepare_streams`` still hand back clear streams to
        whoever calls them directly (today: accounting only, nothing on
        surveys); a module that prints responses through them must lock the
        result itself."""
        if isinstance(res_ids, int):
            res_ids = [res_ids]
        password = ""
        if (
            res_ids
            and not rendering_is_open()
            and self._get_report(report_ref).model == "survey.user_input"
        ):
            password = self.env["survey.user_input"]._bf_pdf_password(res_ids)
        if not password:
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        # A report that keeps a copy of what it prints would keep it in clear.
        content, kind = super(
            IrActionsReport, self.with_context(report_pdf_no_attachment=True)
        )._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        if kind != "pdf" or not isinstance(content, bytes):
            return content, kind
        return lock_pdf(self.env, content, password), kind
