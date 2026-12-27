import io
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools.pdf import PdfFileWriter

from .test_document_portal import DocumentPortalCase, _opens_with


def _pdf_vierge():
    writer = PdfFileWriter()
    writer.add_blank_page(200, 200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestCorpsProtege(DocumentPortalCase):
    """Le corps rédigé dans Odoo d'un document de mandat protégé : masqué sur
    la PAGE, il se sert au lecteur externe en PDF verrouillé, jamais remplacé
    par le fichier joint de la version."""

    def test_le_corps_d_un_mandat_protege_reste_le_pdf_verrouille(self):
        Document = type(self.env["project.document"])
        Report = type(self.env["ir.actions.report"])

        def sections(document, *args, **kwargs):
            return [{"title": "Clause", "html": "<p>CORPS</p>"}]

        def rendu(report, report_ref, res_ids=None, data=None):
            # En mode essai, Odoo rend les rapports en HTML : un vrai PDF
            # vierge fait passer le corps par le verrouillage.
            return _pdf_vierge(), "pdf"

        with patch.object(Document, "_report_sections", sections), \
                patch.object(Report, "_render_qweb_pdf", rendu):
            distribution = self._distribution(b"PK\x03\x04 docx", "p.docx",
                                              "application/msword", project=self.protected)
            distribution.document_id.body_source = "internal"
            self.authenticate("portal_doc_essai", "portal_doc_essai_pass")
            response = self._get(distribution)
            self.assertEqual(response.status_code, 200)
            self.assertNotEqual(response.content, b"PK\x03\x04 docx",
                                "le DOCX joint part en clair à la place du corps")
            self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
            distribution.version_id.attachment_id = False
            response = self._get(distribution)
            self.assertEqual(response.status_code, 200,
                             "le corps d'un mandat protégé n'est plus servi (%s)" % response.status_code)
            self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
