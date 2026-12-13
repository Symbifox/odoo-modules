import io

from odoo import http
from odoo.tests import HttpCase, new_test_user, tagged


def _pdf(text="Report"):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def _png():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def _encrypted(pdf):
    from pyhanko.pdf_utils.reader import PdfFileReader

    return bool(PdfFileReader(io.BytesIO(pdf)).encrypted)


def _opens_with(pdf, password):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    return bool(reader.encrypted) and reader.decrypt(password).status.name != "FAILED"


def _locked(password="someone-else-1"):
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.writer import copy_into_new_writer

    writer = copy_into_new_writer(PdfFileReader(io.BytesIO(_pdf("Locked"))))
    writer.encrypt("owner-x", password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _signed():
    from odoo.addons.bf_document_protection.tests.test_mail_attachments import (
        _signed_pdf,
    )

    return _signed_pdf()


# The note, in English or in French (a test OdooBot may write French).
NOTE = ("Served on the portal without protection", "Servis au portail sans protection")


@tagged("post_install", "-at_install")
class PortalFilesCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mail_type = cls.env.ref(
            "bf_document_protection.document_type_mail_attachment"
        )
        cls.client_partner = cls.env["res.partner"].create(
            {"name": "Client Essai", "email": "client-essai@example.com"}
        )
        cls.portal_user = new_test_user(
            cls.env,
            login="portal_essai",
            password="portal_essai_pass",
            groups="base.group_portal",
            partner_id=cls.client_partner.id,
        )
        cls.internal_user = new_test_user(
            cls.env,
            login="internal_essai",
            password="internal_essai_pass",
            groups="base.group_user,project.group_project_user",
        )
        cls.protected = cls.env["project.project"].create(
            {
                "name": "Mandate Portal",
                "bf_doc_protected": True,
                "privacy_visibility": "portal",
                "partner_id": cls.client_partner.id,
            }
        )
        cls.open_project = cls.env["project.project"].create(
            {"name": "Mandate Open", "privacy_visibility": "portal"}
        )
        cls.task = cls.env["project.task"].create(
            {"name": "Deliverable", "project_id": cls.protected.id}
        )
        cls.open_task = cls.env["project.task"].create(
            {"name": "Loose", "project_id": cls.open_project.id}
        )
        for record in (cls.protected, cls.task, cls.open_project, cls.open_task):
            record.message_subscribe(partner_ids=cls.client_partner.ids)

    def _file(self, record, name, raw, mimetype="application/pdf"):
        attachment = self.env["ir.attachment"].create(
            {
                "name": name,
                "raw": raw,
                "mimetype": mimetype,
                "res_model": record._name,
                "res_id": record.id,
            }
        )
        attachment.generate_access_token()
        return attachment

    def _get(self, attachment, token=True, path="/web/content"):
        url = f"{path}/{attachment.id}"
        if token:
            url += f"?access_token={attachment.access_token}"
        return self.url_open(url)

    def _notes(self, record):
        # Written by the request, on its own cursor: not in this cache yet.
        self.env.invalidate_all()
        return record.message_ids.filtered(
            lambda m: any(n in (m.body or "") for n in NOTE)
        )

    # -- an anonymous holder of a link ------------------------------------------

    def test_a_pdf_in_the_object_storage_leaves_locked(self):
        # Files often live in fs_attachment's object storage, served as
        # an « fs » stream.
        if "fs.storage" not in self.env or "fs_filename" not in self.env["ir.attachment"]._fields:
            self.skipTest("fs_attachment is not installed")
        storage = self.env["fs.storage"].create(
            {
                "name": "Essai storage",
                "code": "essai_portal",
                "protocol": "memory",
                "directory_path": "/essai_portal",
            }
        )
        attachment = (
            self.env["ir.attachment"]
            .with_context(storage_location=storage.code)
            .create(
                {
                    "name": "report.pdf",
                    "raw": _pdf("In the object storage"),
                    "mimetype": "application/pdf",
                    "res_model": "project.task",
                    "res_id": self.task.id,
                }
            )
        )
        self.assertTrue(attachment.fs_filename)
        attachment.generate_access_token()
        response = self._get(attachment)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(response.content, ""))
        self.assertNotIn("ETag", response.headers)

    def _carried_by_a_message(self, record, attachment):
        self.env["mail.message"].create(
            {
                "model": record._name,
                "res_id": record.id,
                "body": "<p>Courriel du client</p>",
                "message_type": "email",
                "attachment_ids": [(4, attachment.id)],
            }
        )

    def test_a_file_a_message_of_the_task_carries_leaves_locked(self):
        # An e-mail imported into a task leaves its files with no owner: the
        # portal serves them from the task's chatter.
        attachment = self.env["ir.attachment"].create(
            {"name": "facture.pdf", "raw": _pdf("Unowned"), "mimetype": "application/pdf"}
        )
        attachment.generate_access_token()
        self._carried_by_a_message(self.task, attachment)
        response = self._get(attachment)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(response.content, ""))

    def test_a_file_of_two_mandates_is_not_served(self):
        # An open task's file carried by a message of a protected task (a
        # merge): no single password, nothing served.
        attachment = self._file(self.open_task, "moved.pdf", _pdf("Moved"))
        self._carried_by_a_message(self.task, attachment)
        self.assertEqual(self._get(attachment).status_code, 404)

    def test_an_employee_in_an_editor_is_not_outside(self):
        # Collabora's WOPI route is public: the document server calls it for
        # an employee, whose record it hands over.
        if "collabora_odoo" not in self.env.registry._init_modules:
            self.skipTest("collabora_odoo is not installed")
        import time

        import jwt

        secret = "essai-wopi-secret"
        self.env["ir.config_parameter"].sudo().set_param("cool_jwt_secret", secret)
        pdf = _pdf("Opened by an employee")
        attachment = self._file(self.task, "report.pdf", pdf)
        sheet = self._file(self.task, "notes.docx", b"PK\x03\x04 docx", "application/octet-stream")
        self.task.message_subscribe(partner_ids=self.internal_user.partner_id.ids)
        for record, raw in ((attachment, pdf), (sheet, b"PK\x03\x04 docx")):
            with self.subTest(name=record.name):
                token = jwt.encode(
                    {
                        "fid": record.id,
                        "uid": self.internal_user.id,
                        "exp": int(time.time()) + 600,
                        "wri": False,
                    },
                    secret,
                    algorithm="HS256",
                )
                response = self.url_open(
                    f"/collabora_odoo/wopi/files/{record.id}/contents?access_token={token}"
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, raw)
        self.assertFalse(self._notes(self.task))

    def test_the_name_or_type_asked_in_the_address_changes_nothing(self):
        # /web/content/<id>/<name>, ?filename=, ?mimetype= and /web/image only
        # rename what is served: the PDF still leaves locked (finding 2).
        attachment = self._file(self.task, "contract.pdf", _pdf("Contract"))
        token = f"access_token={attachment.access_token}"
        for url in (
            f"/web/content/{attachment.id}/x.txt?{token}",
            f"/web/content/{attachment.id}?{token}&filename=a.png",
            f"/web/content/{attachment.id}?{token}&mimetype=text/plain",
            f"/web/image/{attachment.id}/x.png?{token}",
        ):
            with self.subTest(url=url):
                response = self.url_open(url)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(
                    _opens_with(response.content, self.protected.bf_doc_password)
                )
        self.assertFalse(self._notes(self.task))

    def test_a_pdf_stored_under_another_name_or_type_leaves_locked(self):
        for name, mimetype in (("scan", "text/plain"), ("notes.txt", "text/plain")):
            with self.subTest(name=name):
                attachment = self._file(self.task, name, _pdf("Disguised"), mimetype)
                response = self._get(attachment)
                self.assertTrue(
                    _opens_with(response.content, self.protected.bf_doc_password)
                )

    def test_pdf_of_a_protected_task_leaves_locked(self):
        attachment = self._file(self.task, "report.pdf", _pdf())
        response = self._get(attachment)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(response.content, ""))
        # Kept in clear in Odoo: only what leaves is locked.
        self.assertFalse(_encrypted(attachment.raw))
        # Never « not modified » from a copy a browser kept.
        self.assertNotIn("ETag", response.headers)
        again = self.url_open(
            f"/web/content/{attachment.id}?access_token={attachment.access_token}",
            headers={"If-None-Match": f'"{attachment.checksum}"'},
        )
        self.assertEqual(again.status_code, 200)
        self.assertTrue(_encrypted(again.content))

    def test_pdf_of_a_protected_project_leaves_locked(self):
        attachment = self._file(self.protected, "plan.pdf", _pdf())
        self.assertTrue(
            _opens_with(self._get(attachment).content, self.protected.bf_doc_password)
        )

    def test_pdf_of_a_message_of_the_chatter_leaves_locked(self):
        message = self.task.message_post(body="Here it is", message_type="comment")
        attachment = self._file(self.task, "minutes.pdf", _pdf())
        message.attachment_ids = attachment
        self.assertTrue(
            _opens_with(self._get(attachment).content, self.protected.bf_doc_password)
        )
        copy = self.env["ir.attachment"].create(
            {
                "name": "copy.pdf",
                "raw": _pdf(),
                "res_model": "mail.message",
                "res_id": message.id,
            }
        )
        copy.generate_access_token()
        self.assertTrue(
            _opens_with(self._get(copy).content, self.protected.bf_doc_password)
        )

    def test_open_mandate_is_untouched(self):
        pdf = _pdf()
        attachment = self._file(self.open_task, "report.pdf", pdf)
        self.assertEqual(self._get(attachment).content, pdf)
        self.assertFalse(self._notes(self.open_task))

    def test_other_records_are_untouched(self):
        pdf = _pdf()
        partner = self.env["res.partner"].create({"name": "Somebody"})
        attachment = self._file(partner, "card.pdf", pdf)
        self.assertEqual(self._get(attachment).content, pdf)

    def test_password_of_the_mail_attachment_type(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.mail_type.id,
                "password": "Portal-Mail-Pass",
            }
        )
        attachment = self._file(self.task, "report.pdf", _pdf())
        content = self._get(attachment).content
        self.assertTrue(_opens_with(content, "Portal-Mail-Pass"))
        self.assertFalse(_opens_with(content, self.protected.bf_doc_password))

    # -- what leaves as it is -----------------------------------------------------

    def test_not_a_pdf_leaves_as_it_is_with_one_note(self):
        attachment = self._file(
            self.task, "budget.xlsx", b"PK\x03\x04 xlsx", "application/vnd.ms-excel"
        )
        self.assertEqual(self._get(attachment).content, b"PK\x03\x04 xlsx")
        self._get(attachment)
        notes = self._notes(self.task)
        self.assertEqual(len(notes), 1)
        self.assertIn("budget.xlsx", notes.body)

    def test_image_of_the_chatter_leaves_as_it_is(self):
        png = _png()
        attachment = self._file(self.task, "photo.png", png, "image/png")
        self.assertEqual(self._get(attachment).content, png)
        self.assertEqual(len(self._notes(self.task)), 1)

    def test_signed_pdf_leaves_as_it_is_with_a_note(self):
        signed = _signed()
        attachment = self._file(self.task, "contract.pdf", signed)
        self.assertEqual(self._get(attachment).content, signed)
        self.assertRegex(
            self._notes(self.task).body, r"contract\.pdf \((signed PDF|PDF signé)\)"
        )

    def test_pdf_already_locked_leaves_as_it_is(self):
        locked = _locked()
        attachment = self._file(self.task, "theirs.pdf", locked)
        self.assertEqual(self._get(attachment).content, locked)
        self.assertFalse(self._notes(self.task))

    def test_unreadable_pdf_is_not_served(self):
        attachment = self._file(
            self.task, "broken.pdf", b"%PDF-1.7\n" + b"\x00garbage" * 50
        )
        response = self._get(attachment)
        # Refused: /web/content answers « not found » to every UserError.
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"garbage", response.content)

    def test_no_type_left_serves_nothing(self):
        self.mail_type.active = False
        self.env.ref("bf_document_protection.document_type_default").active = False
        attachment = self._file(self.task, "report.pdf", _pdf())
        response = self._get(attachment)
        # Refused: /web/content answers « not found » to every UserError.
        self.assertEqual(response.status_code, 404)

    # -- who asks -------------------------------------------------------------------

    def test_internal_user_gets_the_file_as_stored(self):
        pdf = _pdf()
        attachment = self._file(self.task, "report.pdf", pdf)
        self.authenticate("internal_essai", "internal_essai_pass")
        self.assertEqual(self._get(attachment, token=False).content, pdf)
        self.assertEqual(self._get(attachment).content, pdf)

    def test_portal_user_gets_it_locked(self):
        attachment = self._file(self.task, "report.pdf", _pdf())
        self.authenticate("portal_essai", "portal_essai_pass")
        page = self.url_open(f"/my/tasks/{self.task.id}")
        self.assertEqual(page.status_code, 200)
        content = self._get(attachment).content
        self.assertTrue(_opens_with(content, self.protected.bf_doc_password))

    def test_download_all_of_the_chatter_is_not_for_portal_users(self):
        # « Download all » (/mail/attachment/zip) asks for an internal user on
        # files that are not public: measured, it serves nothing to the
        # portal, and internal users get the files as stored.
        first = self._file(self.task, "a.pdf", _pdf())
        self.authenticate("portal_essai", "portal_essai_pass")
        response = self.url_open(
            "/mail/attachment/zip",
            data={
                "file_ids": str(first.id),
                "zip_name": "files.zip",
                "csrf_token": http.Request.csrf_token(self),
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b"%PDF", response.content)
