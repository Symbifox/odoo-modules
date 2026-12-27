import base64

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_process.tests.test_aller_retour import CARTE

from .common import (
    BROKEN_PDF,
    content,
    is_encrypted,
    locked_pdf,
    opens_with,
    page_count,
    perms,
    plain_pdf,
)

WRONG = "wrong-password-1"
MIX = "same protected mandate|même mandat protégé"


@tagged("post_install", "-at_install")
class ProcessCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.process_type = cls.env.ref(
            "bf_document_protection_process.document_type_process_map"
        )
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        cls.other_protected = cls.env["project.project"].create(
            {"name": "Mandate Beta", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        cls.client = cls.env["res.partner"].create(
            {"name": "Client Alpha", "lang": "en_US"}
        )
        cls.map = cls._map("Alpha map", cls.protected)
        cls.open_map = cls._map("Open map", cls.open_project)
        cls.loose_map = cls._map("Loose map", None)

    @classmethod
    def _map(cls, name, project):
        process = cls.env["bf.process"].create(
            {
                "name": name,
                "code": name.split()[0].lower(),
                "pool_name": "Essai inc.",
                "partner_id": cls.client.id,
                "project_id": project.id if project else False,
            }
        )
        process._charger_niveaux(CARTE)
        return process

    @property
    def password(self):
        return self.protected._bf_doc_password_for(self.process_type)

    def _downloaded(self, process, action):
        """The bytes of the attachment a download button wrote."""
        url = action["url"]
        attachment = self.env["ir.attachment"].browse(
            int(url.split("/")[3].split("?")[0])
        )
        self.assertEqual(attachment.res_model, "bf.process")
        self.assertEqual(attachment.res_id, process.id)
        return attachment.raw

    def _resource(self, process, code="t1", **vals):
        node = process.diagram_ids.node_ids.filtered(lambda n: n.code == code)
        values = {"node_id": node.id, "name": "Procedure", "kind": "procedure"}
        values.update(vals)
        return self.env["bf.process.node.resource"].create(values)

    def _file(self, name, raw, mimetype=None):
        values = {"name": name, "datas": base64.b64encode(raw)}
        if mimetype:
            values["mimetype"] = mimetype
        return self.env["ir.attachment"].create(values)


class TestDownloads(ProcessCase):
    def test_the_map_of_a_protected_mandate_is_locked(self):
        pdf = self._downloaded(self.map, self.map.action_telecharger_pdf())
        self.assertTrue(is_encrypted(pdf))
        self.assertTrue(opens_with(pdf, self.password))
        self.assertFalse(opens_with(pdf, WRONG))
        text = content(pdf, self.password)
        self.assertIn("Confidential", text)
        self.assertIn("Mandate Alpha", text)
        # The type's profile: printing and copying allowed, no modifying.
        flags = perms(pdf)
        self.assertTrue(flags & 4)
        self.assertTrue(flags & 16)
        self.assertFalse(flags & 8)
        self.assertEqual(page_count(pdf, self.password), len(self.map.diagram_ids))

    def test_an_open_mandate_and_a_map_without_project_stay_in_clear(self):
        for process in (self.open_map, self.loose_map):
            pdf = self._downloaded(process, process.action_telecharger_pdf())
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertFalse(is_encrypted(pdf), process.name)
            self.assertNotIn("Confidential", content(pdf))

    def test_every_pdf_button_locks(self):
        self._resource(self.map, url="https://example.com/sds")
        level = self.map.diagram_ids[:1]
        actions = {
            "level": level.action_telecharger_pdf(),
            "workshop": self.map.action_telecharger_pdf_atelier(),
            "deliverable": self.map.action_telecharger_document(),
        }
        for label, action in actions.items():
            pdf = self._downloaded(self.map, action)
            self.assertTrue(opens_with(pdf, self.password), label)

    def test_bpmn_and_drawio_are_not_pdfs_and_leave_as_before(self):
        bpmn = self._downloaded(self.map, self.map.action_telecharger_bpmn())
        self.assertEqual(bpmn, self.map.exporter_bpmn().encode())
        drawio = self._downloaded(self.map, self.map.action_telecharger_mxgraph())
        self.assertEqual(drawio, self.map.exporter_mxgraph().encode())

    def test_rpc_exports_are_locked(self):
        for exported in (self.map.exporter_pdf(), self.map.exporter_document_pdf()):
            pdf = base64.b64decode(exported)
            self.assertTrue(opens_with(pdf, self.password))
        self.assertFalse(is_encrypted(base64.b64decode(self.open_map.exporter_pdf())))
        self.assertFalse(
            is_encrypted(base64.b64decode(self.open_map.exporter_document_pdf()))
        )

    def test_another_maps_levels_are_refused_while_a_mandate_is_protected(self):
        levels = self.map.to_dicts()
        for process in (self.open_map, self.loose_map, self.map):
            with self.assertRaises(UserError, msg=process.name):
                process.exporter_pdf(diagrammes=levels)
        # Every protected mandate archived: they still count.
        protected = (
            self.env["project.project"].sudo().search([("bf_doc_protected", "=", True)])
        )
        self.assertTrue(protected)
        protected.write({"active": False})
        with self.assertRaises(UserError):
            self.loose_map.exporter_pdf(diagrammes=levels)
        protected.write({"active": True})
        # No protected mandate at all: the levels a caller gives are drawn.
        self.env["project.project"].sudo().search(
            [("bf_doc_protected", "=", True)]
        ).write({"bf_doc_protected": False})
        pdf = base64.b64decode(self.loose_map.exporter_pdf(diagrammes=levels))
        self.assertFalse(is_encrypted(pdf))

    def test_the_superuser_outside_a_request_signs_the_watermark(self):
        pdf = base64.b64decode(self.map.with_user(SUPERUSER_ID).exporter_pdf())
        text = content(pdf, self.password)
        self.assertIn(self.env.ref("base.user_root").name, text)

    def test_a_project_user_gets_the_locked_map(self):
        user = new_test_user(
            self.env,
            login="protection_project_user",
            groups="base.group_user,project.group_project_user,"
            "bf_process.group_bf_process_manager",
        )
        # Not a project manager: the mandate's password is hidden from them.
        self.assertFalse(user.has_group("project.group_project_manager"))
        process = self.map.with_user(user)
        pdf = base64.b64decode(process.exporter_pdf())
        self.assertTrue(opens_with(pdf, self.password))
        pdf = self._downloaded(self.map, process.action_telecharger_pdf())
        self.assertTrue(opens_with(pdf, self.password))


class TestTargets(ProcessCase):
    def _target(self, current):
        return self.env["bf.process"].browse(current.action_dessiner_cible()["res_id"])

    def test_the_delta_of_a_protected_target_is_locked(self):
        target = self._target(self.map)
        self.assertEqual(target.project_id, self.protected)
        pdf = self._downloaded(target, target.action_telecharger_pdf_delta())
        self.assertTrue(opens_with(pdf, self.password))

    def test_a_target_drawn_from_another_protected_mandate_is_refused(self):
        target = self._target(self.map)
        target.project_id = self.other_protected
        before = self.env["ir.attachment"].search_count(
            [("res_model", "=", "bf.process")]
        )
        for method in (
            "action_telecharger_pdf_delta",
            "action_telecharger_pdf",
            "exporter_pdf",
        ):
            with self.assertRaisesRegex(UserError, MIX, msg=method):
                getattr(target, method)()
        self.assertEqual(
            self.env["ir.attachment"].search_count([("res_model", "=", "bf.process")]),
            before,
        )

    def test_an_open_target_drawn_from_a_protected_map_is_refused(self):
        # The current state is drawn in the delta: it never leaves in clear
        # through a target filed under an open mandate.
        target = self._target(self.map)
        target.project_id = self.open_project
        with self.assertRaisesRegex(UserError, MIX):
            target.action_telecharger_pdf_delta()

    def test_a_target_of_an_open_map_stays_in_clear(self):
        target = self._target(self.open_map)
        pdf = self._downloaded(target, target.action_telecharger_pdf_delta())
        self.assertFalse(is_encrypted(pdf))


class TestTypes(ProcessCase):
    def test_the_process_map_type_decides_and_its_password_applies(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.process_type.id,
                "password": "process-only-pass",
            }
        )
        pdf = base64.b64decode(self.map.exporter_pdf())
        self.assertTrue(opens_with(pdf, "process-only-pass"))
        self.assertFalse(opens_with(pdf, self.protected.sudo().bf_doc_password))

    def test_without_a_process_map_type_the_default_type_applies(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.default_type.id,
                "password": "default-only-pass",
            }
        )
        self.process_type.active = False
        # The context of the caller never brings an archived type back.
        process = self.map.with_context(active_test=False)
        pdf = base64.b64decode(process.exporter_pdf())
        self.assertTrue(opens_with(pdf, "default-only-pass"))

    def test_no_type_left_refuses_and_writes_nothing(self):
        (self.process_type | self.default_type).write({"active": False})
        before = self.env["ir.attachment"].search_count(
            [("res_model", "=", "bf.process")]
        )
        with self.assertRaises(UserError):
            self.map.action_telecharger_pdf()
        with self.assertRaises(UserError):
            self.map.exporter_document_pdf()
        self.assertEqual(
            self.env["ir.attachment"].search_count([("res_model", "=", "bf.process")]),
            before,
        )
        # An open mandate still prints.
        self.assertFalse(is_encrypted(base64.b64decode(self.open_map.exporter_pdf())))

    def test_a_type_that_protects_nothing_leaves_the_map_in_clear(self):
        self.process_type.write(
            {"encrypt": False, "watermark": False, "allow_modify": True}
        )
        pdf = base64.b64decode(self.map.exporter_pdf())
        self.assertFalse(is_encrypted(pdf))
        self.assertNotIn("Confidential", content(pdf))

    def test_a_watermark_only_type_stamps_without_a_password(self):
        self.process_type.write({"encrypt": False, "allow_modify": True})
        pdf = base64.b64decode(self.map.exporter_pdf())
        self.assertFalse(is_encrypted(pdf))
        self.assertIn("Confidential", content(pdf))

    def test_only_one_active_type_protects_process_maps(self):
        with self.assertRaises(ValidationError):
            self.env["bf.document.protection.type"].create(
                {"name": "Second", "process_maps": True}
            )
        second = self.env["bf.document.protection.type"].create(
            {"name": "Second", "process_maps": True, "active": False}
        )
        with self.assertRaises(ValidationError):
            second.active = True

    def test_the_type_is_delivered_with_the_default_profile(self):
        self.assertTrue(self.process_type.process_maps)
        self.assertTrue(self.process_type.encrypt)
        self.assertTrue(self.process_type.watermark)
        self.assertFalse(self.process_type.allow_modify)
        self.assertEqual(
            self.env["bf.document.protection.type"]._for_process_maps(),
            self.process_type,
        )


class TestStepFiles(ProcessCase):
    def _served(self, resource):
        piece = resource._piece_publique()
        return resource._bf_doc_served(
            piece.raw, name=piece.name, mimetype=piece.mimetype
        )

    def test_a_pdf_of_a_protected_map_is_served_locked(self):
        resource = self._resource(
            self.map, attachment_id=self._file("proc.pdf", plain_pdf()).id
        )
        served = self._served(resource)
        self.assertTrue(opens_with(served, self.password))

    def test_other_files_leave_as_they_are(self):
        cases = {
            "notes.txt": b"%PDF- quoted in a text file",
            "sheet.xlsx": b"PK\x03\x04 not a pdf",
            "theirs.pdf": locked_pdf(),
        }
        for name, raw in cases.items():
            resource = self._resource(
                self.map, name=name, attachment_id=self._file(name, raw).id
            )
            self.assertEqual(self._served(resource), raw, name)

    def test_a_pdf_under_another_name_is_served_locked(self):
        """A PDF named or typed as something else still opens in a reader."""
        cases = {
            "notes.txt": "text/plain",
            "procedure.docx": "application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document",
        }
        # (An ``application/octet-stream`` upload is retyped from its content by
        # Odoo: it already arrives as a PDF.)
        for name, mimetype in cases.items():
            raw = plain_pdf()
            piece = self._file(name, raw, mimetype=mimetype)
            self.assertNotEqual(piece.mimetype, "application/pdf", name)
            resource = self._resource(self.map, name=name, attachment_id=piece.id)
            served = self._served(resource)
            self.assertNotEqual(served, raw, name)
            self.assertTrue(opens_with(served, self.password), name)

    def test_an_unreadable_pdf_is_refused(self):
        resource = self._resource(
            self.map, attachment_id=self._file("broken.pdf", BROKEN_PDF).id
        )
        with self.assertRaises(UserError):
            self._served(resource)

    def test_an_open_map_serves_its_files_as_before(self):
        raw = plain_pdf()
        resource = self._resource(
            self.open_map, attachment_id=self._file("proc.pdf", raw).id
        )
        self.assertEqual(self._served(resource), raw)
        broken = self._resource(
            self.open_map, attachment_id=self._file("b.pdf", BROKEN_PDF).id
        )
        self.assertEqual(self._served(broken), BROKEN_PDF)

    def _document(self, project=None):
        doc_type = self.env["project.document.type"].search(
            [("code", "=", "PRO-L5")], limit=1
        )
        doc_type = doc_type or self.env["project.document.type"].create(
            {"name": "Procedure", "code": "PRO-L5"}
        )
        values = {
            "name": "Procedure",
            "type_id": doc_type.id,
            "code": f"PRO-L5-{self.env['project.document'].search_count([])}",
        }
        if project and "project_id" in self.env["project.document"]._fields:
            values["project_id"] = project.id
        document = self.env["project.document"].create(values)
        self.env["project.document.version"].create(
            {
                "document_id": document.id,
                "version_number": "1.0",
                "state": "released",
                "release_date": fields.Datetime.now(),
                "attachment_id": self._file("procedure.pdf", plain_pdf()).id,
            }
        )
        return document

    def test_a_procedure_of_the_knowledge_base_follows_the_map(self):
        resource = self._resource(self.map, document_id=self._document().id)
        self.assertTrue(opens_with(self._served(resource), self.password))

    def test_a_procedure_of_an_open_project_follows_the_protected_map(self):
        document = self._document(self.open_project)
        resource = self._resource(self.map, document_id=document.id)
        self.assertTrue(opens_with(self._served(resource), self.password))

    def test_a_procedure_of_another_protected_mandate_is_refused(self):
        document = self._document(self.other_protected)
        self.assertEqual(document.project_id, self.other_protected)
        for process in (self.map, self.open_map):
            resource = self._resource(process, document_id=document.id)
            with self.assertRaisesRegex(UserError, MIX):
                self._served(resource)


class TestMail(ProcessCase):
    def _sent(self, record, attachment):
        mail = self.env["mail.mail"].create(
            {
                "model": record._name,
                "res_id": record.id,
                "subject": "Your map",
                "body_html": "<p>Here it is.</p>",
                "email_to": "client@example.com",
                "attachment_ids": [(6, 0, attachment.ids)],
            }
        )
        return {
            name: raw
            for name, raw, _mime in mail._prepare_outgoing_list()[0]["attachments"]
        }

    def test_a_pdf_sent_from_a_protected_map_is_locked(self):
        raw = plain_pdf()
        sent = self._sent(self.map, self._file("old-map.pdf", raw))
        mail_type = self.env["bf.document.protection.type"]._for_mail_attachments()
        self.assertTrue(
            opens_with(
                sent["old-map.pdf"], self.protected._bf_doc_password_for(mail_type)
            )
        )

    def test_a_pdf_sent_from_a_step_of_a_protected_map_is_locked(self):
        step = self.map.diagram_ids.node_ids[:1]
        sent = self._sent(step, self._file("photo.pdf", plain_pdf()))
        mail_type = self.env["bf.document.protection.type"]._for_mail_attachments()
        self.assertTrue(
            opens_with(
                sent["photo.pdf"], self.protected._bf_doc_password_for(mail_type)
            )
        )
        raw = plain_pdf()
        open_step = self.open_map.diagram_ids.node_ids[:1]
        self.assertEqual(self._sent(open_step, self._file("p.pdf", raw))["p.pdf"], raw)

    def test_a_pdf_sent_from_an_open_map_leaves_as_it_is(self):
        raw = plain_pdf()
        self.assertEqual(
            self._sent(self.open_map, self._file("map.pdf", raw))["map.pdf"], raw
        )
        self.assertEqual(
            self._sent(self.loose_map, self._file("map.pdf", raw))["map.pdf"], raw
        )
