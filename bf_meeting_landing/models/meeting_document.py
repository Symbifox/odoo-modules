"""No shared documents in a PDF the landing page serves (18.0.1.2.0).

bf_meeting's agenda and report PDFs list the documents of their tab, each
behind a token link (`/web/content/<id>?access_token=...`). Those links are
read at RENDERING time: a file added to the tab after the email left would
reach whoever holds the page's token, forwarded invitation included, and
the public request would even create its token. The report has no snapshot
of what left to compare with.

The page's PDFs are rendered with `bf_landing_pdf` in the context, and the
list is then empty: the documents stay with the email that carried them.
"""

from odoo import models


class MeetingDocumentMixin(models.AbstractModel):
    _inherit = "bf.meeting.document.mixin"

    def _bf_shared_document_links(self):
        if self.env.context.get("bf_landing_pdf"):
            return []
        return super()._bf_shared_document_links()
