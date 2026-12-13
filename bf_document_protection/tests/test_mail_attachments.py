import datetime
import io
import re
import tarfile
import time
import zipfile
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from ..models import pdf_tools
from .test_protection import _content, _opens_with


def _plain_pdf(text="Body"):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def _restricted_pdf(content, owner="owner-secret"):
    """``content`` restricted by an owner password only: anyone opens it."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.writer import copy_into_new_writer

    writer = copy_into_new_writer(PdfFileReader(io.BytesIO(content)))
    writer.encrypt(owner, "")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _signature_holds(pdf, password=""):
    """pyHanko's verdict on the first signature of ``pdf``: intact, valid,
    over the whole file."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.status import SignatureCoverageLevel
    from pyhanko_certvalidator import ValidationContext

    reader = PdfFileReader(io.BytesIO(pdf))
    if reader.encrypted:
        reader.decrypt(password)
    signature = reader.embedded_signatures[0]
    status = validate_pdf_signature(
        signature,
        signer_validation_context=ValidationContext(
            trust_roots=[signature.signer_cert], allow_fetching=False
        ),
    )
    coverage = signature.evaluate_signature_coverage()
    return (
        status.intact
        and status.valid
        and coverage == SignatureCoverageLevel.ENTIRE_FILE
    )


def _signed_pdf(base=None, owner=None):
    """A PDF carrying one signature, by a throwaway self-signed certificate:
    ``base`` signed, authenticated with ``owner`` when it is restricted."""
    from asn1crypto import keys as akeys
    from asn1crypto import x509 as ax509
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import signers

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    signer = signers.SimpleSigner(
        signing_cert=ax509.Certificate.load(cert.public_bytes(serialization.Encoding.DER)),
        signing_key=akeys.PrivateKeyInfo.load(
            key.private_bytes(
                serialization.Encoding.DER,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        ),
        cert_registry=None,
    )
    incremental = IncrementalPdfFileWriter(io.BytesIO(base or _plain_pdf("Signed")))
    if owner:
        incremental.encrypt(owner)
    out = signers.sign_pdf(
        incremental,
        signers.PdfSignatureMetadata(field_name="Sig1"),
        signer=signer,
        # An encrypted signature dictionary needs more room than pyHanko's
        # estimate.
        bytes_reserved=8192,
    )
    return out.getvalue()


@tagged("post_install", "-at_install")
class MailAttachmentCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Type = cls.env["bf.document.protection.type"]
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.mail_type = cls.env.ref("bf_document_protection.document_type_mail_attachment")
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        cls.task = cls.env["project.task"].create(
            {"name": "Report", "project_id": cls.protected.id}
        )
        cls.open_task = cls.env["project.task"].create(
            {"name": "Loose", "project_id": cls.open_project.id}
        )
        cls.client = cls.env["res.partner"].create(
            {"name": "Client", "email": "client@example.com"}
        )
        cls.pdf = _plain_pdf()

    def _file(self, record, name, raw, mimetype="application/pdf"):
        return self.env["ir.attachment"].create(
            {
                "name": name,
                "raw": raw,
                "mimetype": mimetype,
                "res_model": record._name,
                "res_id": record.id,
            }
        )

    def _mail(self, record, attachments, body="<p>Here it is.</p>"):
        return self.env["mail.mail"].create(
            {
                "model": record._name,
                "res_id": record.id,
                "subject": "Your report",
                "body_html": body,
                "email_to": "client@example.com",
                "attachment_ids": [(6, 0, attachments.ids)],
            }
        )

    def _sent_files(self, mail):
        results = mail._prepare_outgoing_list()
        files = results[0]["attachments"]
        for values in results:
            self.assertEqual(values["attachments"], files)
        return {name: raw for name, raw, _mimetype in files}

    def _send(self, mail):
        message = mail.mail_message_id
        mail._send()
        self.assertEqual(mail.exists().state if mail.exists() else "sent", "sent")
        return message

    def _notes(self, record):
        # In the author's language: a test OdooBot may write in French.
        return record.message_ids.filtered(
            lambda m: "Sent without protection" in (m.body or "")
            or "Envoyés sans protection" in (m.body or "")
        )

    # -- what is protected ----------------------------------------------------

    def test_attached_pdf_locked_with_the_mandate_password(self):
        attachment = self._file(self.task, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.task, attachment))["report.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(sent, "wrong-password"))
        # The shipped type puts no watermark: the PDF is not rebuilt.
        self.assertNotIn("Confidential", _content(sent, self.protected.bf_doc_password))
        # The chatter keeps its copy in clear: only what leaves is locked.
        self.assertEqual(attachment.raw, self.pdf)
        self.assertFalse(self._notes(self.task))

    def test_the_project_itself(self):
        attachment = self._file(self.protected, "plan.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.protected, attachment))["plan.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_password_of_the_attachment_type(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.mail_type.id,
                "password": "Mail-Only-Pass",
            }
        )
        attachment = self._file(self.task, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.task, attachment))["report.pdf"]
        self.assertTrue(_opens_with(sent, "Mail-Only-Pass"))
        self.assertFalse(_opens_with(sent, self.protected.bf_doc_password))

    def test_pdf_already_in_the_chatter_sent_again_by_the_composer(self):
        attachment = self._file(self.task, "minutes.pdf", self.pdf)
        composer = (
            self.env["mail.compose.message"]
            .with_context(
                default_model="project.task",
                default_res_ids=self.task.ids,
                default_composition_mode="comment",
                mail_notify_force_send=False,
            )
            .create(
                {
                    "body": "<p>The minutes again.</p>",
                    "partner_ids": [(6, 0, self.client.ids)],
                    "attachment_ids": [(6, 0, attachment.ids)],
                }
            )
        )
        composer.action_send_mail()
        message = self.task.message_ids.filtered(
            lambda m: "The minutes again" in (m.body or "")
        )
        mail = self.env["mail.mail"].sudo().search([("mail_message_id", "in", message.ids)])
        self.assertEqual(len(mail), 1)
        sent = self._sent_files(mail)
        self.assertEqual(len(sent), 1)
        self.assertTrue(_opens_with(next(iter(sent.values())), self.protected.bf_doc_password))

    def test_heavy_attachment_link_serves_a_protected_copy(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "base.default_max_email_size", "0.000001"
        )
        attachment = self._file(self.task, "big.pdf", self.pdf)
        mail = self._mail(self.task, attachment)
        results = mail._prepare_outgoing_list()
        self.assertEqual(results[0]["attachments"], [])
        body = str(results[0]["body"])
        ids = {int(i) for i in re.findall(r"/web/content/(\d+)\?", body)}
        self.assertEqual(len(ids), 1)
        self.assertNotIn(attachment.id, ids)
        copy = self.env["ir.attachment"].sudo().browse(ids.pop())
        self.assertIn(f"access_token={copy.access_token}", body)
        # A retry, or the e-mail of another recipient, reuses the copy.
        mail._prepare_outgoing_list()
        self.assertEqual(
            self.env["ir.attachment"].sudo().search_count(
                [("res_model", "=", "mail.message"), ("res_id", "=", mail.mail_message_id.id)]
            ),
            1,
        )
        self.assertEqual(copy.name, "big.pdf")
        self.assertEqual((copy.res_model, copy.res_id), ("mail.message", mail.mail_message_id.id))
        self.assertTrue(_opens_with(copy.raw, self.protected.bf_doc_password))
        self.assertIn(str(copy.id), results[0]["body_alternative"])
        self.assertEqual(attachment.raw, self.pdf)

    def test_pasted_link_to_an_attachment_serves_a_protected_copy(self):
        attachment = self._file(self.task, "pasted.pdf", self.pdf)
        attachment.generate_access_token()
        body = (
            f'<p><a href="/web/content/{attachment.id}?access_token='
            f'{attachment.access_token}">pasted.pdf</a></p>'
        )
        results = self._mail(self.task, attachment, body=body)._prepare_outgoing_list()
        out = str(results[0]["body"])
        self.assertNotIn(f"/web/content/{attachment.id}?", out)
        copy_id = int(re.search(r"/web/content/(\d+)\?", out).group(1))
        copy = self.env["ir.attachment"].sudo().browse(copy_id)
        self.assertTrue(_opens_with(copy.raw, self.protected.bf_doc_password))

    # -- what leaves as it is -------------------------------------------------

    def test_already_protected_report_left_as_it_is(self):
        locked = pdf_tools.lock_pdf(self.env, self.pdf, "Other-Pass-123")
        attachment = self._file(self.task, "report.pdf", locked)
        sent = self._sent_files(self._mail(self.task, attachment))["report.pdf"]
        self.assertEqual(sent, locked)
        self.assertFalse(self._notes(self.task))

    def test_not_a_pdf_leaves_with_a_note(self):
        attachment = self._file(
            self.task,
            "budget.xlsx",
            b"PK\x03\x04 not a pdf",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        pdf = self._file(self.task, "report.pdf", self.pdf)
        mail = self._mail(self.task, attachment | pdf)
        sent = self._sent_files(mail)
        self.assertEqual(sent["budget.xlsx"], b"PK\x03\x04 not a pdf")
        self.assertTrue(_opens_with(sent["report.pdf"], self.protected.bf_doc_password))
        # Nothing is noted before the e-mail has left.
        self.assertFalse(self._notes(self.task))
        self._send(mail)
        note = self._notes(self.task)
        self.assertEqual(len(note), 1)
        self.assertRegex(note.body, r"budget\.xlsx \((not a PDF|pas un PDF)\)")
        self.assertIn("Your report", note.body)
        self.assertNotIn("report.pdf", note.body)
        # A note, not a message: nobody is notified.
        self.assertFalse(note.notification_ids)
        self.assertEqual(note.message_type, "notification")

    def test_pdf_named_otherwise_is_still_a_pdf(self):
        attachment = self._file(self.task, "scan.bin", self.pdf, "application/octet-stream")
        sent = self._sent_files(self._mail(self.task, attachment))["scan.bin"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_signed_pdf_leaves_in_clear_with_a_note(self):
        signed = _signed_pdf()
        attachment = self._file(self.task, "contract.pdf", signed)
        mail = self._mail(self.task, attachment)
        sent = self._sent_files(mail)["contract.pdf"]
        self.assertEqual(sent, signed)
        self._send(mail)
        self.assertRegex(self._notes(self.task).body, r"contract\.pdf \((signed PDF|PDF signé)\)")

    def test_unprotected_mandate_untouched(self):
        attachment = self._file(self.open_task, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.open_task, attachment))["report.pdf"]
        self.assertEqual(sent, self.pdf)
        self.assertFalse(self._notes(self.open_task))

    def test_records_other_than_projects_and_tasks_untouched(self):
        # A milestone, like a purchase order, carries a project: its e-mails
        # are not the mandate's (explicit list).
        milestone = self.env["project.milestone"].create(
            {"name": "Delivery", "project_id": self.protected.id}
        )
        attachment = self._file(milestone, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(milestone, attachment))["report.pdf"]
        self.assertEqual(sent, self.pdf)

    def test_type_without_protection_sends_in_clear(self):
        self.mail_type.encrypt = False
        attachment = self._file(self.task, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.task, attachment))["report.pdf"]
        self.assertEqual(sent, self.pdf)

    # -- never in clear by mistake ----------------------------------------------

    def test_without_the_attachment_type_the_default_type_protects(self):
        self.mail_type.active = False
        attachment = self._file(self.task, "report.pdf", self.pdf)
        sent = self._sent_files(self._mail(self.task, attachment))["report.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))
        self.assertIn("Confidential", _content(sent, self.protected.bf_doc_password))

    def test_no_type_left_fails_the_email(self):
        (self.mail_type | self.default_type).active = False
        attachment = self._file(self.task, "report.pdf", self.pdf)
        mail = self._mail(self.task, attachment)
        with self.assertRaises(UserError):
            mail._prepare_outgoing_list()
        with mute_logger("odoo.addons.mail.models.mail_mail"):
            mail._send()
        self.assertEqual(mail.state, "exception")
        self.assertIn("no document type", mail.failure_reason)

    @mute_logger("odoo.addons.bf_document_protection.models.pdf_tools")
    def test_unreadable_pdf_fails_instead_of_clear(self):
        attachment = self._file(self.task, "broken.pdf", b"%PDF-1.7\nnot really")
        with self.assertRaises(UserError):
            self._mail(self.task, attachment)._prepare_outgoing_list()

    def test_rendering_open_is_not_a_way_out_for_the_browser(self):
        # The door is a ContextVar: a context key changes nothing.
        attachment = self._file(self.task, "report.pdf", self.pdf)
        mail = self._mail(self.task, attachment).with_context(
            bf_document_protection_rendering_open=True
        )
        sent = self._sent_files(mail)["report.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_one_attachment_type_only(self):
        with self.assertRaises(ValidationError):
            self.Type.create({"name": "Another", "mail_attachments": True})
        other = self.Type.create({"name": "Another"})
        self.mail_type.active = False
        other.mail_attachments = True
        with self.assertRaises(ValidationError):
            self.mail_type.active = True

    # -- links, hosts and signatures -------------------------------------------

    def test_pdf_with_an_owner_password_only_is_locked(self):
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.pdf_utils.writer import copy_into_new_writer

        writer = copy_into_new_writer(PdfFileReader(io.BytesIO(self.pdf)))
        writer.encrypt("owner-secret", "")
        out = io.BytesIO()
        writer.write(out)
        attachment = self._file(self.task, "statement.pdf", out.getvalue())
        sent = self._sent_files(self._mail(self.task, attachment))["statement.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(sent, ""))

    def test_altered_signature_is_not_a_signature(self):
        signed = bytearray(_signed_pdf())
        signed[signed.index(b"\n", 10) - 1] ^= 1  # inside the signed bytes
        attachment = self._file(self.task, "contract.pdf", bytes(signed))
        sent = self._sent_files(self._mail(self.task, attachment))["contract.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_byterange_text_is_not_a_signature(self):
        # After the trailer, before startxref: no offset moves.
        fake = self.pdf.replace(b"startxref", b"% /ByteRange [0 0 0 0] /Type /Sig\nstartxref")
        attachment = self._file(self.task, "fake.pdf", fake)
        sent = self._sent_files(self._mail(self.task, attachment))["fake.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_bytes_before_the_header_still_protected(self):
        for prefix in (b"\xef\xbb\xbf", b"x" * 300):
            attachment = self._file(self.task, "scan.pdf", prefix + self.pdf)
            sent = self._sent_files(self._mail(self.task, attachment))["scan.pdf"]
            self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    @mute_logger("odoo.addons.bf_document_protection.models.pdf_tools")
    def test_header_far_in_the_file_never_leaves_in_clear(self):
        raw = b"x" * 1100 + self.pdf
        attachment = self._file(self.task, "scan.pdf", raw, "application/pdf")
        try:
            sent = self._sent_files(self._mail(self.task, attachment))["scan.pdf"]
        except UserError:
            return
        self.assertNotEqual(sent, raw)
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_unreadable_pdf_is_named_in_the_error(self):
        attachment = self._file(self.task, "broken.pdf", b"%PDF-1.7\nnot really")
        mail = self._mail(self.task, attachment)
        with mute_logger("odoo.addons.mail.models.mail_mail"):
            mail._send()
        self.assertEqual(mail.state, "exception")
        self.assertIn("broken.pdf", mail.failure_reason)
        self.assertFalse(self._notes(self.task))

    def _link_forms(self, attachment):
        token = attachment.generate_access_token()[0]
        return [
            f"/web/content/{attachment.id}/{attachment.name}?access_token={token}",
            f"/web/content/ir.attachment/{attachment.id}/datas?access_token={token}",
            f"/web/content?id={attachment.id}&amp;access_token={token}",
            f"/web/content/{attachment.id}?download=1&amp;%61ccess_token={token}",
            f"/web/image/{attachment.id}?access_token={token}",
        ]

    def test_every_link_form_serves_a_protected_copy(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        for link in self._link_forms(attachment):
            with self.subTest(link=link):
                # The PDF is linked, not attached: the hook still runs.
                mail = self._mail(
                    self.task, self.env["ir.attachment"], body=f'<p><a href="{link}">x</a></p>'
                )
                out = str(mail._prepare_outgoing_list()[0]["body"])
                ids = {int(i) for i in re.findall(r"/web/(?:content|image)/(\d+)", out)}
                ids |= {int(i) for i in re.findall(r"[?&;]id=(\d+)", out)}
                self.assertNotIn(attachment.id, ids)
                self.assertNotIn(f"ir.attachment/{attachment.id}/", out)
                copy = self.env["ir.attachment"].sudo().browse(
                    int(re.search(r"/web/content/(\d+)\?", out).group(1))
                )
                self.assertTrue(_opens_with(copy.raw, self.protected.bf_doc_password))

    def test_public_file_link_left_alone(self):
        brochure = self._file(self.task, "brochure.pdf", self.pdf)
        brochure.public = True
        body = f'<p><a href="/web/content/{brochure.id}">brochure</a></p>'
        out = str(self._mail(self.task, self.env["ir.attachment"], body=body)._prepare_outgoing_list()[0]["body"])
        self.assertIn(f"/web/content/{brochure.id}", out)

    def test_pathological_body_stays_linear(self):
        attachment = self._file(self.task, "report.pdf", self.pdf)
        body = "<p>" + "/web/content/1?&amp;" * 20000 + "</p>"
        mail = self._mail(self.task, attachment, body=body)
        start = time.process_time()
        mail._prepare_outgoing_list()
        self.assertLess(time.process_time() - start, 5)

    def test_one_note_per_message_whatever_the_recipients_and_retries(self):
        attachment = self._file(self.task, "budget.docx", b"PK\x03\x04 docx", "application/msword")
        first = self._mail(self.task, attachment)
        second = first.copy({"mail_message_id": first.mail_message_id.id, "email_to": "other@example.com"})
        (first | second).write({"auto_delete": False})
        first._send()
        second._send()
        first.write({"state": "outgoing"})
        first._send()  # a retry
        self.assertEqual(len(self._notes(self.task)), 1)

    def test_no_type_left_still_sends_files_that_are_not_pdfs(self):
        (self.mail_type | self.default_type).active = False
        attachment = self._file(self.task, "budget.docx", b"PK\x03\x04 docx", "application/msword")
        mail = self._mail(self.task, attachment)
        self.assertEqual(self._sent_files(mail)["budget.docx"], b"PK\x03\x04 docx")

    def test_watermark_of_the_fallback_names_the_author(self):
        self.mail_type.active = False
        author = self.env["res.users"].create(
            {"name": "Author Person", "login": "author_28532", "email": "author@example.com"}
        )
        attachment = self._file(self.task, "report.pdf", self.pdf)
        mail = self._mail(self.task, attachment)
        mail.author_id = author.partner_id
        sent = self._sent_files(mail)["report.pdf"]
        self.assertIn("Author Person", _content(sent, self.protected.bf_doc_password))

    def test_link_to_a_cloud_file_not_noted(self):
        cloud = self.env["ir.attachment"].create(
            {"name": "Shared folder", "type": "url", "url": "https://cloud.example.com/s/abc",
             "res_model": "project.task", "res_id": self.task.id}
        )
        self._send(self._mail(self.task, cloud))
        self.assertFalse(self._notes(self.task))

    def test_header_after_a_few_bytes_is_still_a_pdf(self):
        # Neither its name, nor its type, nor its end says PDF: only the
        # header, three bytes in.
        raw = b"\xef\xbb\xbf" + self.pdf + b"\n" + b"z" * 4096
        state, _clear = pdf_tools.pdf_state(raw, "scan", "application/octet-stream")
        self.assertEqual(state, "pdf")
        attachment = self._file(self.task, "scan.dat", raw, "application/octet-stream")
        sent = self._sent_files(self._mail(self.task, attachment))["scan.dat"]
        self.assertNotEqual(sent, raw)
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_failed_email_writes_no_note(self):
        docx = self._file(self.task, "budget.docx", b"PK\x03\x04 docx", "application/msword")
        broken = self._file(self.task, "broken.pdf", b"%PDF-1.7\nnot really")
        mail = self._mail(self.task, docx | broken)
        with mute_logger("odoo.addons.mail.models.mail_mail"):
            mail._send()
        self.assertEqual(mail.state, "exception")
        self.assertFalse(self._notes(self.task))

    # -- tokens, archives and rewriting ----------------------------------------

    def _out(self, body, attachments=None):
        mail = self._mail(self.task, attachments or self.env["ir.attachment"], body=body)
        return str(mail._prepare_outgoing_list()[0]["body"])

    def _copies(self):
        return self.env["ir.attachment"].sudo().search(
            [("description", "=like", "bf_document_protection:%")]
        )

    def test_link_to_a_file_the_email_may_not_hand_out_is_left_alone(self):
        # A PDF of another mandate's task: an author, or an outsider writing
        # to the task by e-mail, links it without its token, or with a wrong
        # one. Nothing is copied: the link serves nothing to the recipient.
        other_task = self.env["project.task"].create(
            {"name": "Other", "project_id": self.open_project.id}
        )
        secret = self._file(other_task, "B-secret.pdf", self.pdf)
        secret.generate_access_token()
        for link in (
            f"/web/content/{secret.id}",
            f"https://x/web/content/{secret.id}",
            f"/web/content/{secret.id}?access_token=wrong-token",
        ):
            with self.subTest(link=link):
                out = self._out(f'<p><a href="{link}">x</a></p>')
                self.assertIn(link.replace("https://x", "") if link.startswith("/") else link, out)
                self.assertFalse(self._copies())

    def test_link_to_another_server_is_left_alone(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        link = f"https://client-odoo.example.net/web/content/{attachment.id}?access_token={token}"
        out = self._out(f'<p><a href="{link}">x</a></p>', attachment)
        self.assertIn(f"client-odoo.example.net/web/content/{attachment.id}?", out)

    def test_link_to_our_own_address_is_protected(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        base = self.env["mail.mail"].get_base_url()
        out = self._out(f'<p><a href="{base}/web/content/{attachment.id}?access_token={token}">x</a></p>')
        self.assertNotIn(f"/web/content/{attachment.id}?", out)
        self.assertEqual(len(self._copies()), 1)

    def test_at_most_fifty_links_are_looked_at(self):
        links = []
        for i in range(51):
            attachment = self._file(self.task, f"f{i}.pdf", self.pdf)
            links.append(f'<a href="/web/content/{attachment.id}?access_token={attachment.generate_access_token()[0]}">x</a>')
        self._out("<p>" + "".join(links) + "</p>")
        self.assertEqual(len(self._copies()), 50)

    def test_files_are_read_once_and_not_again_after_the_send(self):
        attachment = self._file(self.task, "budget.docx", b"PK\x03\x04 docx", "application/msword")
        pdf = self._file(self.task, "report.pdf", self.pdf)
        mail = self._mail(self.task, attachment | pdf)
        with patch(
            "odoo.addons.bf_document_protection.models.mail_mail.pdf_state",
            wraps=pdf_tools.pdf_state,
        ) as reading:
            self._send(mail)
        self.assertEqual(reading.call_count, 2)
        self.assertEqual(len(self._notes(self.task)), 1)

    def test_one_signature_pointed_at_by_many_fields_is_read_once(self):
        class Signature:
            # pyHanko's accessors (2.3.0): readable on a decrypted PDF too.
            byte_range = [0, 1, 2, 3]
            pkcs7_content = b"same"
            signer_cert = None

            def evaluate_signature_coverage(self):
                from pyhanko.sign.validation.status import SignatureCoverageLevel

                return SignatureCoverageLevel.ENTIRE_FILE

        class Reader:
            embedded_signatures = [Signature() for _ in range(1000)]

        with patch("pyhanko_certvalidator.ValidationContext"), patch(
            "pyhanko.sign.validation.validate_pdf_signature"
        ) as validate:
            validate.return_value.intact = False
            self.assertFalse(pdf_tools._has_intact_signature(Reader()))
        self.assertEqual(validate.call_count, 1)

    def test_signed_then_changed_is_protected(self):
        from pyhanko.pdf_utils import generic
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

        writer = IncrementalPdfFileWriter(io.BytesIO(_signed_pdf()))
        writer.set_info(
            generic.DictionaryObject(
                {generic.NameObject("/Title"): generic.TextStringObject("changed after signing")}
            )
        )
        out = io.BytesIO()
        writer.write(out)
        attachment = self._file(self.task, "contract.pdf", out.getvalue())
        sent = self._sent_files(self._mail(self.task, attachment))["contract.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_archives_and_text_are_never_rewritten(self):
        stored = io.BytesIO()
        with zipfile.ZipFile(stored, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("a.pdf", self.pdf)
        tarred = io.BytesIO()
        with tarfile.open(fileobj=tarred, mode="w") as archive:
            info = tarfile.TarInfo("a.pdf")
            info.size = len(self.pdf)
            archive.addfile(info, io.BytesIO(self.pdf))
        files = {
            "dossier.zip": stored.getvalue(),
            "archive.tar": tarred.getvalue(),
            "notes.txt": b"see %PDF-1.7 header below\n" + self.pdf,
        }
        attachments = self.env["ir.attachment"]
        for name, raw in files.items():
            attachments |= self._file(self.task, name, raw, "application/octet-stream")
        mail = self._mail(self.task, attachments)
        sent = self._sent_files(mail)
        for name, raw in files.items():
            self.assertEqual(sent[name], raw, name)
        self._send(mail)
        for name in files:
            self.assertIn(name, self._notes(self.task).body)

    def test_pdf_encrypted_for_a_certificate_leaves_as_it_is(self):
        from asn1crypto import x509 as ax509
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.pdf_utils.writer import copy_into_new_writer

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Recipient")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(9)
            .not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True, content_commitment=False, key_encipherment=True,
                    data_encipherment=False, key_agreement=False, key_cert_sign=False,
                    crl_sign=False, encipher_only=False, decipher_only=False,
                ),
                critical=True,
            )
            .sign(key, hashes.SHA256())
        )
        writer = copy_into_new_writer(PdfFileReader(io.BytesIO(self.pdf)))
        writer.encrypt_pubkey([ax509.Certificate.load(cert.public_bytes(serialization.Encoding.DER))])
        out = io.BytesIO()
        writer.write(out)
        attachment = self._file(self.task, "sealed.pdf", out.getvalue())
        sent = self._sent_files(self._mail(self.task, attachment))["sealed.pdf"]
        self.assertEqual(sent, out.getvalue())

    def test_rewrite_keeps_bookmarks_and_embedded_files(self):
        from PyPDF2 import PdfReader, PdfWriter

        writer = PdfWriter()
        for page in PdfReader(io.BytesIO(self.pdf)).pages:
            writer.add_page(page)
        writer.add_attachment("factur-x.xml", b"<xml>invoice</xml>")
        writer.add_outline_item("Chapter 1", 0)
        out = io.BytesIO()
        writer.write(out)
        attachment = self._file(self.task, "invoice.pdf", b"JUNK" * 30 + out.getvalue())
        sent = self._sent_files(self._mail(self.task, attachment))["invoice.pdf"]
        from pyhanko.pdf_utils.reader import PdfFileReader

        reader = PdfFileReader(io.BytesIO(sent))
        self.assertNotEqual(reader.decrypt(self.protected.bf_doc_password).status.name, "FAILED")
        self.assertIn("/Names", reader.root)
        self.assertIn("/Outlines", reader.root)

    @mute_logger("odoo.addons.bf_document_protection.models.pdf_tools")
    def test_pdf_pyhanko_reads_but_cannot_copy_is_rewritten(self):
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        for i in range(3):
            pdf.drawString(72, 720, f"Page {i}")
            pdf.showPage()
        pdf.save()
        base = buf.getvalue()
        # One page object's offset off by 7 in the xref table: readers
        # repair it, pyHanko reads the catalogue but fails to copy the page.
        number = [
            int(m.group(1)) for m in re.finditer(rb"(\d+) 0 obj\s*<<\s*/Contents", base)
        ][-1]
        start = base.rindex(b"\nxref") + 1
        lines = base[start:].split(b"\n")
        line = lines[2 + number]
        lines[2 + number] = b"%010d" % (int(line[:10]) + 7) + line[10:]
        broken = base[:start] + b"\n".join(lines)
        attachment = self._file(self.task, "shifted.pdf", broken)
        sent = self._sent_files(self._mail(self.task, attachment))["shifted.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))

    def test_copy_follows_the_type_settings(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        mail = self._mail(self.task, self.env["ir.attachment"], body=f'<a href="/web/content/{attachment.id}?access_token={token}">x</a>')
        first = str(mail._prepare_outgoing_list()[0]["body"])
        self.mail_type.allow_print = not self.mail_type.allow_print
        second = str(mail._prepare_outgoing_list()[0]["body"])
        self.assertNotEqual(
            re.findall(r"/web/content/(\d+)\?", first), re.findall(r"/web/content/(\d+)\?", second)
        )
        self.assertEqual(len(self._copies()), 2)

    def test_link_to_another_server_beside_our_own_stays(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        foreign = f"https://client-odoo.example.net/web/content/{attachment.id}?access_token={token}"
        out = self._out(
            f'<p><a href="/web/content/{attachment.id}?access_token={token}">ours</a>'
            f'<a href="{foreign}">theirs</a></p>'
        )
        self.assertIn(foreign, out.replace("&amp;", "&"))
        self.assertEqual(len(self._copies()), 1)

    def test_link_to_a_website_domain_is_protected(self):
        if "website" not in self.env:
            self.skipTest("website not installed")
        self.env["website"].sudo().create({"name": "Client site", "domain": "https://site.example.org"})
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        out = self._out(
            f'<p><a href="https://www.site.example.org/web/content/{attachment.id}?access_token={token}">x</a></p>'
        )
        self.assertNotIn(f"/web/content/{attachment.id}?", out)
        self.assertEqual(len(self._copies()), 1)

    def test_relative_link_becomes_absolute(self):
        attachment = self._file(self.task, "linked.pdf", self.pdf)
        token = attachment.generate_access_token()[0]
        base = self.env["mail.mail"].get_base_url().rstrip("/")
        # Odoo makes the links of a body absolute; a path written as text
        # stays what it is, and its copy must still open from a mail client.
        out = self._out(f"<p>See /web/content/{attachment.id}?access_token={token} here.</p>")
        copy = self._copies()
        self.assertEqual(len(copy), 1)
        self.assertIn(f"See {base}/web/content/{copy.id}?download=1", out)
        out = self._out(f'<p><a href="/web/content/{attachment.id}?access_token={token}">x</a></p>')
        copy = self._copies().sorted("id")[-1]
        self.assertIn(f'href="{base}/web/content/{copy.id}?download=1', out)
        # A link that carries its host keeps it, once.
        out = self._out(f'<p><a href="{base}/web/content/{attachment.id}?access_token={token}">x</a></p>')
        copy = self._copies().sorted("id")[-1]
        self.assertIn(f'href="{base}/web/content/{copy.id}?download=1', out)
        self.assertNotIn(f"{base}{base}", out)

    # -- a signed PDF behind an owner password only ----------------------------

    def test_signed_pdf_behind_an_owner_password_leaves_as_it_is(self):
        signed = _signed_pdf(_restricted_pdf(self.pdf), owner="owner-secret")
        self.assertTrue(_signature_holds(signed))
        self.assertEqual(
            pdf_tools.pdf_state(signed, "contract.pdf"), ("signed", signed)
        )
        attachment = self._file(self.task, "contract.pdf", signed)
        mail = self._mail(self.task, attachment)
        sent = self._sent_files(mail)["contract.pdf"]
        # Byte for byte: the signature still verifies on what leaves.
        self.assertEqual(sent, signed)
        self.assertTrue(_signature_holds(sent))
        self._send(mail)
        self.assertRegex(
            self._notes(self.task).body, r"contract\.pdf \((signed PDF|PDF signé)\)"
        )

    def test_signature_of_a_decrypted_pdf_is_read(self):
        from pyhanko.pdf_utils.reader import PdfFileReader

        signed = _signed_pdf(_restricted_pdf(self.pdf), owner="owner-secret")
        reader = PdfFileReader(io.BytesIO(signed), strict=False)
        # pyHanko lists no signature of an encrypted PDF before decryption.
        self.assertFalse(pdf_tools._has_intact_signature(reader))
        reader.decrypt("")
        self.assertTrue(pdf_tools._has_intact_signature(reader))

    def test_restricted_pdf_signed_then_changed_is_locked(self):
        from pyhanko.pdf_utils import generic
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

        writer = IncrementalPdfFileWriter(
            io.BytesIO(_signed_pdf(_restricted_pdf(self.pdf), owner="owner-secret"))
        )
        writer.encrypt("owner-secret")
        writer.set_info(
            generic.DictionaryObject(
                {
                    generic.NameObject("/Title"): generic.TextStringObject(
                        "changed after signing"
                    )
                }
            )
        )
        out = io.BytesIO()
        writer.write(out)
        attachment = self._file(self.task, "contract.pdf", out.getvalue())
        sent = self._sent_files(self._mail(self.task, attachment))["contract.pdf"]
        self.assertTrue(_opens_with(sent, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(sent, ""))

    def test_restricted_pdf_changed_behind_its_integrity_code_is_refused(self):
        signed = bytearray(
            _signed_pdf(_restricted_pdf(self.pdf), owner="owner-secret")
        )
        # A byte of the first revision: covered by the signature and by the
        # PDF 2.0 integrity code (MAC) pyHanko writes with AES-256. Readers
        # that ignore the code open it without a password.
        signed[signed.index(b"\n", 10) - 1] ^= 1
        self.assertEqual(
            pdf_tools.pdf_state(bytes(signed), "contract.pdf"), ("unreadable", None)
        )
        attachment = self._file(self.task, "contract.pdf", bytes(signed))
        with self.assertRaises(UserError):
            self._mail(self.task, attachment)._prepare_outgoing_list()
