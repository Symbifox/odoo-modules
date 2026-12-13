import base64

from odoo.tests import HttpCase, tagged

from odoo.addons.bf_process.tests.test_aller_retour import CARTE

from .common import BROKEN_PDF, is_encrypted, opens_with, plain_pdf


@tagged("post_install", "-at_install")
class TestWorkshopRoute(HttpCase):
    """The QR pages of the workshop print (no account, the step's token)."""

    def setUp(self):
        super().setUp()
        self.protected = self.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        self.open_project = self.env["project.project"].create({"name": "Mandate Open"})
        self.process_type = self.env.ref(
            "bf_document_protection_process.document_type_process_map"
        )

    def _step(self, project):
        process = self.env["bf.process"].create(
            {
                "name": f"Workshop {project.name}",
                "code": "ws",
                "pool_name": "Essai inc.",
                "project_id": project.id,
            }
        )
        process._charger_niveaux(CARTE)
        node = process.diagram_ids.node_ids.filtered(lambda n: n.code == "t1")
        node._portal_ensure_token()
        return node

    def _get(self, node, name, raw):
        piece = self.env["ir.attachment"].create(
            {"name": name, "datas": base64.b64encode(raw)}
        )
        resource = self.env["bf.process.node.resource"].create(
            {
                "node_id": node.id,
                "name": name,
                "kind": "procedure",
                "attachment_id": piece.id,
            }
        )
        return self.url_open(
            f"/carte/etape/{node.id}/ressource/{resource.id}"
            f"?access_token={node.access_token}"
        )

    def test_a_pdf_of_a_protected_mandate_leaves_locked(self):
        response = self._get(self._step(self.protected), "proc.pdf", plain_pdf())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(int(response.headers["Content-Length"]), len(response.content))
        self.assertTrue(
            opens_with(
                response.content, self.protected._bf_doc_password_for(self.process_type)
            )
        )

    def test_an_unreadable_pdf_of_a_protected_mandate_is_not_served(self):
        response = self._get(self._step(self.protected), "broken.pdf", BROKEN_PDF)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b"garbage", response.content)

    def test_an_open_mandate_serves_its_files_as_before(self):
        raw = plain_pdf()
        response = self._get(self._step(self.open_project), "proc.pdf", raw)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, raw)
        self.assertFalse(is_encrypted(response.content))

    def test_a_text_file_leaves_as_it_is(self):
        step = self._step(self.protected)
        response = self._get(step, "notes.txt", b"plain words")
        self.assertEqual(response.content, b"plain words")
        # The name decides, not the header a text may quote.
        quoted = b"%PDF-1.7 quoted in a text file"
        response = self._get(step, "quote.txt", quoted)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, quoted)

    def test_a_wrong_token_still_gets_nothing(self):
        node = self._step(self.protected)
        piece = self.env["ir.attachment"].create(
            {"name": "p.pdf", "datas": base64.b64encode(plain_pdf())}
        )
        resource = self.env["bf.process.node.resource"].create(
            {
                "node_id": node.id,
                "name": "p",
                "kind": "procedure",
                "attachment_id": piece.id,
            }
        )
        response = self.url_open(
            f"/carte/etape/{node.id}/ressource/{resource.id}?access_token={'0' * 32}"
        )
        self.assertEqual(response.status_code, 404)
