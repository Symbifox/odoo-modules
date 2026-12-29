import io
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

REPORT = "bf_agreement.report_agreement"


def stamp_draft(pdf_bytes, text):
    """Lay a light diagonal mark on every page of a PDF. Returns the stamped
    bytes, or the original ones when the libraries are missing: an unmarked
    draft is better than no draft."""
    try:
        from reportlab.lib.colors import Color
        from reportlab.pdfgen import canvas

        from odoo.tools.pdf import PdfFileReader, PdfFileWriter
    except ImportError:  # pragma: no cover - both ship with Odoo
        _logger.warning("bf_agreement: reportlab or pypdf missing, draft not marked")
        return pdf_bytes
    reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
    writer = PdfFileWriter()
    marks = {}
    for page in reader.pages:
        box = page.mediabox
        width, height = float(box.width), float(box.height)
        key = (round(width), round(height))
        if key not in marks:
            buffer = io.BytesIO()
            sheet = canvas.Canvas(buffer, pagesize=(width, height))
            sheet.setFillColor(Color(0.55, 0.6, 0.65, alpha=0.16))
            sheet.setFont("Helvetica", 34)
            sheet.translate(width / 2, height / 2)
            sheet.rotate(-38)
            sheet.drawCentredString(0, -12, text)
            sheet.save()
            buffer.seek(0)
            marks[key] = PdfFileReader(buffer).pages[0]
        page.merge_page(marks[key])
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    @api.model
    def _render_qweb_pdf_prepare_streams(self, report_ref, data, res_ids=None):
        streams = super()._render_qweb_pdf_prepare_streams(
            report_ref, data, res_ids=res_ids
        )
        report = self._get_report(report_ref)
        if report.report_name != REPORT or not res_ids:
            return streams
        agreements = self.env["bf.agreement"].browse(res_ids).exists()
        for res_id, entry in streams.items():
            stream = entry.get("stream")
            if not stream:
                continue
            # One stream per agreement; a stream that could not be split
            # (res_id False) is marked only when every agreement in it is a draft.
            targets = (
                agreements.filtered(lambda a, rid=res_id: a.id == rid)
                if res_id
                else agreements
            )
            if not targets or any(a.state != "draft" for a in targets):
                continue
            agreement = targets[0]
            text = agreement.with_context(lang=agreement.lang).env._(
                "DRAFT: not valid for signature"
            )
            try:
                stamped = stamp_draft(stream.getvalue(), text)
            except Exception:  # an unmarked draft beats no draft
                _logger.exception(
                    "bf_agreement: could not mark %s as a draft", agreement.name
                )
                continue
            stream.close()
            entry["stream"] = io.BytesIO(stamped)
        return streams
