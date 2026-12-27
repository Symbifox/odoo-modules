import base64

from odoo.tests import HttpCase, tagged

from odoo.addons.bf_process.tests.test_aller_retour import CARTE

from .common import BROKEN_PDF, content, is_encrypted, opens_with, plain_pdf


@tagged("post_install", "-at_install")
class TestProcessPortal(HttpCase):
    """The client portal of process maps (bf_process_portal): the map's PDF
    and the files of its steps, through the map's token."""

    def setUp(self):
        super().setUp()
        self.process_type = self.env.ref(
            "bf_document_protection_process.document_type_process_map"
        )
        self.protected = self.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        self.open_project = self.env["project.project"].create({"name": "Mandate Open"})

    @property
    def password(self):
        return self.protected._bf_doc_password_for(self.process_type)

    def _map(self, project):
        process = self.env["bf.process"].create(
            {
                "name": f"Portal {project.name}",
                "code": "pt",
                "pool_name": "Essai inc.",
                "project_id": project.id,
                "portail_publie": True,
            }
        )
        process._charger_niveaux(CARTE)
        return process, process._portal_ensure_token()

    def _resource(self, process, name, raw):
        node = process.diagram_ids.node_ids.filtered(lambda n: n.code == "t1")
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
        return node, resource

    def _get_resource(self, process, token, name, raw):
        node, resource = self._resource(process, name, raw)
        return self.url_open(
            f"/my/cartographies/{process.id}/etape/{node.id}/ressource/{resource.id}"
            f"?access_token={token}",
            allow_redirects=False,
        )

    def test_the_map_pdf_of_a_protected_mandate_is_locked(self):
        process, token = self._map(self.protected)
        response = self.url_open(
            f"/my/cartographies/{process.id}/fichier/pdf?access_token={token}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(opens_with(response.content, self.password))
        # The visitor printed it, not OdooBot (the portal reads as superuser).
        text = content(response.content, self.password)
        self.assertIn(self.env.ref("base.public_user").name, text)
        self.assertNotIn(self.env.ref("base.user_root").name, text)

    def test_no_type_left_the_portal_serves_no_map_pdf(self):
        process, token = self._map(self.protected)
        self.env.ref("bf_document_protection.document_type_default").active = False
        self.process_type.active = False
        response = self.url_open(
            f"/my/cartographies/{process.id}/fichier/pdf?access_token={token}"
        )
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(response.content.startswith(b"%PDF"))

    def test_the_map_pdf_of_an_open_mandate_is_in_clear(self):
        process, token = self._map(self.open_project)
        response = self.url_open(
            f"/my/cartographies/{process.id}/fichier/pdf?access_token={token}"
        )
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertFalse(is_encrypted(response.content))

    def test_a_step_pdf_of_a_protected_mandate_is_locked(self):
        process, token = self._map(self.protected)
        response = self._get_resource(process, token, "proc.pdf", plain_pdf())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(opens_with(response.content, self.password))

    def test_an_unreadable_step_pdf_of_a_protected_mandate_is_not_served(self):
        process, token = self._map(self.protected)
        response = self._get_resource(process, token, "broken.pdf", BROKEN_PDF)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b"garbage", response.content)

    def test_step_files_of_an_open_mandate_and_text_files_leave_as_before(self):
        raw = plain_pdf()
        process, token = self._map(self.open_project)
        self.assertEqual(
            self._get_resource(process, token, "proc.pdf", raw).content, raw
        )
        process, token = self._map(self.protected)
        self.assertEqual(
            self._get_resource(process, token, "notes.txt", b"plain words").content,
            b"plain words",
        )
