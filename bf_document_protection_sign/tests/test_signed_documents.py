import base64
import hashlib
import io
import os
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_sign.tests.common import BaseNeuve


def _pdf(text="Document to sign"):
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
    Image.new("RGBA", (200, 80), (0, 0, 0, 0)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _reader(pdf, password=None):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if password is not None and reader.encrypted:
        assert reader.decrypt(password).status.name != "FAILED", (
            "the password does not open it"
        )
    return reader


def _opens_with(pdf, password):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    return bool(reader.encrypted) and reader.decrypt(password).status.name != "FAILED"


def _is_encrypted(pdf):
    return bool(_reader(pdf).encrypted)


# The refusals, in English or in French (a test OdooBot may write French).
NO_TYPE = "no document type|aucun type de document"
NOT_LOCKED = "could not be locked|n'a pas pu être verrouillé"
NOT_EDITED = "is not edited|ne se modifie pas"


@tagged("post_install", "-at_install")
class SignedDocumentCase(BaseNeuve, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from cryptography.fernet import Fernet

        os.environ.setdefault("BF_SIGN_FERNET_KEY", Fernet.generate_key().decode())
        # wkhtmltopdf would fetch its stylesheets from the test server, which
        # waits for the lock this test holds: a closed address fails at once.
        cls.env["ir.config_parameter"].sudo().set_param(
            "report.url", "http://127.0.0.1:9"
        )
        cls.Request = cls.env["bf.sign.request"]
        cls.signed_type = cls.env.ref(
            "bf_document_protection_sign.document_type_signed"
        )
        cls.client = cls.env["res.partner"].create(
            {"name": "Client Sigma inc.", "is_company": True}
        )
        cls.client_contact = cls.env["res.partner"].create(
            {"name": "Client", "email": "client@example.com", "parent_id": cls.client.id}
        )
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Sigma", "bf_doc_protected": True, "partner_id": cls.client.id}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        cls.task = cls.env["project.task"].create(
            {"name": "Engagement letter", "project_id": cls.protected.id}
        )
        cls.open_task = cls.env["project.task"].create(
            {"name": "Loose letter", "project_id": cls.open_project.id}
        )

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("bf_sign.seal_cert", "")
        icp.set_param("bf_sign.seal_key", "")
        self.env["bf.sign.seal"].action_generate_cert()

    # -- builders -------------------------------------------------------------

    def _raises(self, exception, pattern, function, *args, **kwargs):
        """``function`` raises ``exception`` matching ``pattern``, its
        writes kept: what a route that commits after the error leaves."""
        try:
            function(*args, **kwargs)
        except exception as error:
            self.assertRegex(str(error), pattern)
            return error
        self.fail(f"{exception.__name__} not raised")

    def _request(self, source=None, pdf=None):
        vals = {
            "document_file": base64.b64encode(pdf or _pdf()),
            "document_filename": "letter.pdf",
            "require_signer_otp": False,
        }
        if source is not None:
            vals.update(res_model=source._name, res_id=source.id)
        request = self.Request.create(vals)
        signer = self.env["bf.sign.signer"].create(
            {
                "request_id": request.id,
                "name": "Client",
                "email": "client@example.com",
                "partner_id": self.client_contact.id,
                "sequence": 10,
            }
        )
        self.env["bf.sign.field"].create(
            {
                "request_id": request.id,
                "signer_id": signer.id,
                "field_type": "signature",
                "page": 1,
                "pos_x": 0.5,
                "pos_y": 0.8,
                "width": 0.25,
                "height": 0.08,
            }
        )
        return request

    def _certificate(self):
        """The completion certificate rendered without wkhtmltopdf. Patched at
        the very bottom of the report chain: every override above still runs."""
        return patch(
            "odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf",
            return_value=(_pdf("Certificate"), "pdf"),
        )

    def _sign(self, request):
        request.action_send()
        with self._certificate():
            request.register_signer_signature(
                request.signer_ids[0],
                _png(),
                None,
                True,
                ip="1.2.3.4",
                user_agent="test",
            )
        return base64.b64decode(request.signed_attachment_id.datas)

    def _seal_verdict(self, pdf, password):
        from pyhanko.sign.validation import validate_pdf_signature
        from pyhanko.sign.validation.status import SignatureCoverageLevel
        from pyhanko_certvalidator import ValidationContext

        signature = _reader(pdf, password).embedded_signatures[0]
        status = validate_pdf_signature(
            signature,
            signer_validation_context=ValidationContext(
                trust_roots=[signature.signer_cert], allow_fetching=False
            ),
        )
        return (
            status.intact,
            status.valid,
            signature.evaluate_signature_coverage()
            == SignatureCoverageLevel.ENTIRE_FILE,
        )

    # -- the signed document --------------------------------------------------

    def test_signed_document_is_locked_and_its_seal_verifies(self):
        request = self._request(self.task)
        signed = self._sign(request)
        password = self.protected.bf_doc_password
        self.assertEqual(request.state, "signed")
        self.assertTrue(_opens_with(signed, password))
        self.assertFalse(_opens_with(signed, ""))
        self.assertFalse(_opens_with(signed, "wrong-password"))
        # pyHanko, once the mandate's password is typed: the seal holds.
        self.assertEqual(self._seal_verdict(signed, password), (True, True, True))
        self.assertTrue(request.sealed)
        self.assertEqual(request.hash_signed, hashlib.sha256(signed).hexdigest())
        checks = request._verify_integrity()
        self.assertTrue(checks["chain_ok"])
        self.assertTrue(checks["content_ok"])
        self.assertTrue(checks["seal_ok"])
        # What the signers signed is still the clear document.
        self.assertFalse(_is_encrypted(base64.b64decode(request.document_file)))

    def test_owner_password_is_derived_never_the_mandate_password(self):
        request = self._request(self.task)
        signed = self._sign(request)
        seal = self.env["bf.sign.seal"]
        owner = seal._bf_doc_owner_of(signed)
        self.assertTrue(owner)
        self.assertNotEqual(owner, self.protected.bf_doc_password)
        self.assertEqual(_reader(signed).decrypt(owner).status.name, "OWNER")

    def test_every_copy_that_leaves_is_locked(self):
        request = self._request(self.task)
        self._sign(request)
        certificate = base64.b64decode(request.certificate_attachment_id.datas)
        self.assertTrue(_opens_with(certificate, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(certificate, ""))
        # The completion e-mail and the note of the request carry the files.
        files = request.message_ids.attachment_ids.filtered(
            lambda a: a.mimetype == "application/pdf"
        )
        self.assertTrue(files)
        for attachment in files:
            self.assertTrue(_is_encrypted(attachment.raw), attachment.name)
        # The copies posted back to the task.
        posted = self.task.message_ids.attachment_ids
        self.assertEqual(len(posted), 2)
        for attachment in posted:
            self.assertTrue(_opens_with(attachment.raw, self.protected.bf_doc_password))

    def test_seal_turned_off_still_locks(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_sign.pdf_seal_enabled", "0"
        )
        request = self._request(self.task)
        signed = self._sign(request)
        self.assertTrue(_opens_with(signed, self.protected.bf_doc_password))
        self.assertFalse(request.sealed)
        self.assertFalse(
            _reader(signed, self.protected.bf_doc_password).embedded_signatures
        )
        checks = request._verify_integrity()
        self.assertTrue(checks["content_ok"])
        self.assertIsNone(checks["seal_ok"])

    def test_renewed_password_keeps_the_seal_verifiable(self):
        request = self._request(self.task)
        signed = self._sign(request)
        old = self.protected.bf_doc_password
        self.protected.action_bf_doc_renew_password()
        self.assertNotEqual(self.protected.bf_doc_password, old)
        self.assertTrue(request._verify_integrity()["seal_ok"])
        self.assertTrue(_opens_with(signed, old))

    def test_a_new_database_secret_keeps_the_seal_verifiable(self):
        # Odoo draws database.secret again when a database is duplicated or
        # restored as a copy.
        Param = self.env["ir.config_parameter"].sudo()
        Param.set_param("bf_document_protection_sign.owner_secret", "")
        request = self._request(self.task)
        signed = self._sign(request)
        self.assertTrue(Param.get_param("bf_document_protection_sign.owner_secret"))
        Param.set_param("database.secret", "a-secret-drawn-again")
        self.assertTrue(self.env["bf.sign.seal"].verify_pdf(signed))
        self.assertTrue(request._verify_integrity()["seal_ok"])

    def test_altered_locked_document_fails_the_check(self):
        request = self._request(self.task)
        signed = bytearray(self._sign(request))
        signed[200] ^= 0xFF
        self.assertFalse(self.env["bf.sign.seal"].verify_pdf(bytes(signed)))

    def test_signer_rereads_the_locked_document_once_signed(self):
        request = self._request(self.task)
        signer = request.signer_ids[0]
        request.action_send()
        # Signing happens in clear.
        self.assertFalse(_is_encrypted(request._signing_preview(signer)))
        with self._certificate():
            request.register_signer_signature(signer, _png(), None, True, ip="1.2.3.4")
        preview = request._signing_preview(signer)
        self.assertTrue(_opens_with(preview, self.protected.bf_doc_password))

    def test_password_of_the_signed_type(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.signed_type.id,
                "password": "Signed-Only-Pass",
            }
        )
        signed = self._sign(self._request(self.task))
        self.assertTrue(_opens_with(signed, "Signed-Only-Pass"))
        self.assertFalse(_opens_with(signed, self.protected.bf_doc_password))

    def test_restrictions_of_the_type(self):
        signed = self._sign(self._request(self.task))
        flags = int(_reader(signed).trailer["/Encrypt"]["/P"]) & 0xFFFFFFFF
        self.assertTrue(flags & (1 << 2))  # printing
        self.assertTrue(flags & (1 << 4))  # copying
        self.assertFalse(flags & (1 << 3))  # modifying

    # -- what is not touched --------------------------------------------------

    def test_only_employees_and_the_clients_contacts_sign_a_protected_document(self):
        # A third
        # party would need the client's password.
        employee = self.env["res.users"].create(
            {"name": "Employee Sigma", "login": "employee_sigma_essai"}
        ).partner_id
        counterparty = self.env["res.partner"].create(
            {"name": "Counterparty inc.", "email": "other@example.com"}
        )
        cases = (
            ("client", self.client_contact, None),
            ("employee", employee, None),
            ("counterparty", counterparty, "Counterparty inc."),
            ("no contact", None, "Nobody known"),
        )
        for label, partner, refused in cases:
            with self.subTest(case=label):
                request = self._request(self.task)
                request.signer_ids[0].write(
                    {
                        "name": partner.name if partner else "Nobody known",
                        "email": (partner.email if partner else "") or "x@example.com",
                        "partner_id": partner.id if partner else False,
                    }
                )
                if refused:
                    error = self._raises(UserError, "Only employees", request.action_send)
                    self.assertIn(refused, str(error))
                    self.assertFalse(request.bf_doc_protected_sent)
                else:
                    request.action_send()
                    self.assertTrue(request.bf_doc_protected_sent)
        # An open mandate: anyone signs, as before.
        request = self._request(self.open_task)
        request.signer_ids[0].write(
            {"name": "Counterparty inc.", "email": "other@example.com", "partner_id": counterparty.id}
        )
        request.action_send()

    def test_a_source_deleted_while_signing_seals_nothing_in_clear(self):
        task = self.env["project.task"].create(
            {"name": "Lettre à supprimer", "project_id": self.protected.id}
        )
        request = self._request(task)
        request.action_send()
        self.assertTrue(request.bf_doc_protected_sent)
        task.unlink()
        with self._certificate(), self.assertRaises(UserError):
            request.register_signer_signature(
                request.signer_ids[0], _png(), None, True, ip="1.2.3.4", user_agent="test"
            )
        self.assertFalse(request.signed_attachment_id)
        self.assertNotEqual(request.state, "signed")

    def test_open_mandate_is_untouched(self):
        request = self._request(self.open_task)
        signed = self._sign(request)
        self.assertFalse(_is_encrypted(signed))
        self.assertTrue(request.sealed)
        self.assertTrue(request._verify_integrity()["seal_ok"])

    def test_request_without_source_is_untouched(self):
        signed = self._sign(self._request())
        self.assertFalse(_is_encrypted(signed))

    def _distribution(self, project=None, document_project=None):
        n = self.env["project.document"].search_count([])
        doc_type = self.env["project.document.type"].create(
            {"name": f"Policy sign essai {n}", "code": f"POL-SIGN-ESSAI-{n}"}
        )
        document = self.env["project.document"].create(
            {
                "name": "Privacy policy",
                "code": f"PP-SIGN-ESSAI-{n}",
                "type_id": doc_type.id,
                "project_id": document_project.id if document_project else False,
            }
        )
        version = self.env["project.document.version"].create(
            {"document_id": document.id, "version_number": "1.0"}
        )
        return self.env["project.document.distribution"].create(
            {
                "version_id": version.id,
                "partner_id": self.env.user.partner_id.id,
                "project_id": project.id if project else False,
            }
        )

    def test_a_distributed_document_of_a_protected_mandate_is_locked(self):
        # As on the portal.
        if "project.document.distribution" not in self.env:
            self.skipTest("project_knowledge_matrix is not installed")
        mail_type = self.env["bf.document.protection.type"]._for_mail_attachments()
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": mail_type.id,
                "password": "Distributed-Pass-1",
            }
        )
        for project, document_project in (
            (self.protected, None),
            (None, self.protected),
        ):
            with self.subTest(by_the_distribution=bool(project)):
                request = self._request(self._distribution(project, document_project))
                signed = self._sign(request)
                self.assertTrue(_opens_with(signed, "Distributed-Pass-1"))
                self.assertEqual(
                    self._seal_verdict(signed, "Distributed-Pass-1"), (True, True, True)
                )

    def test_a_distribution_of_two_mandates_is_refused_or_left_open(self):
        if "project.document.distribution" not in self.env:
            self.skipTest("project_knowledge_matrix is not installed")
        other = self.env["project.project"].create({"name": "Mandate Elsewhere"})
        with self.assertRaises(UserError):
            self._request(self._distribution(self.protected, other))._bf_doc_sign_check()
        # No protected mandate: as before.
        self.assertIsNone(
            self._request(self._distribution(other))._bf_doc_sign_plan()
        )

    def test_other_source_without_listed_report_is_untouched(self):
        partner = self.env["res.partner"].create({"name": "Somebody"})
        signed = self._sign(self._request(partner))
        self.assertFalse(_is_encrypted(signed))

    def test_type_with_a_watermark_only_leaves_the_signed_document_as_it_is(self):
        self.signed_type.write(
            {"encrypt": False, "watermark": True, "allow_modify": True}
        )
        signed = self._sign(self._request(self.task))
        self.assertFalse(_is_encrypted(signed))

    def test_type_with_restrictions_only_locks_without_password(self):
        self.signed_type.write(
            {"encrypt": False, "watermark": False, "allow_modify": False}
        )
        request = self._request(self.task)
        signed = self._sign(request)
        self.assertTrue(_is_encrypted(signed))
        self.assertTrue(_opens_with(signed, ""))
        self.assertEqual(self._seal_verdict(signed, ""), (True, True, True))
        self.assertTrue(request._verify_integrity()["seal_ok"])

    # -- refused rather than sealed in clear ------------------------------------

    def test_no_type_left_refuses_sending_and_signing(self):
        request = self._request(self.task)
        request.action_send()
        self.signed_type.active = False
        self.env.ref("bf_document_protection.document_type_default").active = False
        with self.assertRaisesRegex(UserError, NO_TYPE):
            request._bf_doc_sign_check()
        with self._certificate():
            self._raises(
                UserError,
                NO_TYPE,
                request.register_signer_signature,
                request.signer_ids[0],
                _png(),
                None,
                True,
            )
        # Refused before the signer was marked signed (no harness rollback:
        # what bf_sign's route would commit).
        self.assertNotEqual(request.signer_ids[0].state, "signed")
        other = self._request(self.task)
        with self.assertRaisesRegex(UserError, NO_TYPE):
            other.action_send()

    def test_pyhanko_missing_refuses(self):
        request = self._request(self.task)
        with (
            patch(
                "odoo.addons.bf_document_protection_sign.models.bf_sign_request.lock_available",
                return_value=False,
            ),
            self.assertRaisesRegex(UserError, "pyHanko"),
        ):
            request.action_send()

    def test_locking_failure_seals_nothing_in_clear(self):
        request = self._request(self.task)
        request.action_send()
        with (
            patch(
                "odoo.addons.bf_document_protection_sign.models.bf_document_protection."
                "BfDocumentProtection._bf_sign_lock",
                side_effect=UserError("boom"),
            ),
            self._certificate(),
        ):
            # Not assertRaises: it rolls back by itself, and would hide what
            # bf_sign's route commits after the error.
            self._raises(
                UserError,
                NOT_LOCKED,
                request.register_signer_signature,
                request.signer_ids[0],
                _png(),
                None,
                True,
            )
        self.assertNotEqual(request.state, "signed")
        # The signature is undone with it: the signer can sign again.
        self.assertNotEqual(request.signer_ids[0].state, "signed")
        self.assertFalse(request.signed_attachment_id)
        self.assertFalse(request.signed_on)
        self.assertFalse(
            self.env["ir.attachment"].search(
                [("res_model", "=", "bf.sign.request"), ("res_id", "=", request.id)]
            )
        )

    def test_expired_link_is_still_recorded_as_expired(self):
        request = self._request(self.task)
        request.action_send()
        request.expiry_date = "2020-01-01 00:00:00"
        self._raises(
            UserError,
            ".",
            request.register_signer_signature,
            request.signer_ids[0],
            _png(),
            None,
            True,
        )
        # bf_sign records the expiry before refusing: kept under protection.
        self.assertEqual(request.state, "expired")

    # -- a report as the document to sign ---------------------------------------

    def _task_report(self):
        view = self.env["ir.ui.view"].create(
            {
                "name": "bf_document_protection_sign.test_task",
                "type": "qweb",
                "key": "bf_document_protection_sign.test_task",
                "arch": """<t t-name="bf_document_protection_sign.test_task">
                    <t t-call="web.html_container"><t t-foreach="docs" t-as="o">
                    <t t-call="web.basic_layout"><div class="page">
                    <p t-out="o.name"/></div></t></t></t></t>""",
            }
        )
        return self.env["ir.actions.report"].create(
            {
                "name": "Task to sign",
                "model": "project.task",
                "report_type": "qweb-pdf",
                "report_name": view.key,
            }
        )

    def test_listed_report_is_signed_in_clear_and_locked_by_its_type(self):
        report = self._task_report()
        listing = self.env["bf.document.protection.type"].create(
            {"name": "Minutes", "report_ids": [(6, 0, report.ids)], "watermark": True}
        )
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": listing.id,
                "password": "Minutes-Pass-1",
            }
        )
        # Without the bridge, the report engine would lock it: bf_sign
        # refuses an encrypted document.
        self.assertTrue(
            _is_encrypted(
                self.env["ir.actions.report"]
                .with_context(force_report_rendering=True)
                ._render_qweb_pdf(report.report_name, self.task.ids)[0]
            )
        )
        request = self.Request.with_context(
            force_report_rendering=True
        ).create_from_record(
            self.task,
            report_ref=report.report_name,
            signers=[
                {
                    "name": "Client",
                    "email": "client@example.com",
                    "partner_id": self.client_contact.id,
                }
            ],
        )
        self.assertEqual(request.bf_doc_report_id, report)
        self.assertFalse(_is_encrypted(base64.b64decode(request.document_file)))
        request.require_signer_otp = False
        signed = self._sign(request)
        self.assertTrue(_opens_with(signed, "Minutes-Pass-1"))
        self.assertFalse(_opens_with(signed, self.protected.bf_doc_password))
        self.assertEqual(
            self._seal_verdict(signed, "Minutes-Pass-1"), (True, True, True)
        )

    def test_a_copy_keeps_the_report_it_was_prepared_from(self):
        # Without it, the copy of a request on a quote would be sealed in
        # clear.
        report = self._task_report()
        listing = self.env["bf.document.protection.type"].create(
            {"name": "Minutes", "report_ids": [(6, 0, report.ids)]}
        )
        user = new_test_user(
            self.env,
            login="sign_copier_essai",
            groups="base.group_user,project.group_project_user,bf_sign.group_sign_user",
        )
        request = self.Request.with_user(user).with_context(
            force_report_rendering=True
        ).create_from_record(
            self.task,
            report_ref=report.report_name,
            signers=[
                {
                    "name": "Client",
                    "email": "client@example.com",
                    "partner_id": self.client_contact.id,
                }
            ],
        )
        self.assertEqual(request.sudo().bf_doc_report_id, report)
        copy = request.copy()
        self.assertEqual(copy.sudo().bf_doc_report_id, report)
        self.assertEqual(copy.sudo()._bf_doc_sign_plan()[1], listing)

    def test_report_of_an_open_mandate_stays_clear(self):
        report = self._task_report()
        self.env["bf.document.protection.type"].create(
            {"name": "Minutes", "report_ids": [(6, 0, report.ids)]}
        )
        request = self.Request.with_context(
            force_report_rendering=True
        ).create_from_record(
            self.open_task,
            report_ref=report.report_name,
            signers=[
                {
                    "name": "Client",
                    "email": "client@example.com",
                    "partner_id": self.client_contact.id,
                }
            ],
        )
        request.require_signer_otp = False
        self.assertFalse(_is_encrypted(self._sign(request)))

    def test_rendering_in_clear_ends_with_the_preparation(self):
        report = self._task_report()
        self.env["bf.document.protection.type"].create(
            {"name": "Minutes", "report_ids": [(6, 0, report.ids)]}
        )
        Report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        self.Request.with_context(force_report_rendering=True).create_from_record(
            self.task, report_ref=report.report_name
        )
        self.assertTrue(
            _is_encrypted(Report._render_qweb_pdf(report.report_name, self.task.ids)[0])
        )

    def test_report_of_the_request_is_not_edited_by_users(self):
        user = new_test_user(
            self.env,
            login="sign_user_essai",
            groups="base.group_user,project.group_project_user,bf_sign.group_sign_user",
        )
        request = self._request(self.task)
        report = self._task_report()
        with self.assertRaisesRegex(AccessError, NOT_EDITED):
            request.with_user(user).write({"bf_doc_report_id": report.id})
        created = self.Request.with_user(user).create(
            {"document_file": base64.b64encode(_pdf()), "bf_doc_report_id": report.id}
        )
        self.assertFalse(created.sudo().bf_doc_report_id)
