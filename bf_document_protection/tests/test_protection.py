import io
import re
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models import pdf_tools

# The PyPDF2 that Odoo ships cannot decrypt AES (no PyCryptodome in the
# image): the PDFs are read back with pyHanko, the library that wrote them.


def _reader(pdf, password=None):
    """A pyHanko reader of ``pdf``, decrypted with ``password`` when given.
    A wrong password fails the test."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if password is not None and reader.encrypted:
        result = reader.decrypt(password)
        assert result.status.name != "FAILED", "the password does not open the PDF"
    return reader


def _opens_with(pdf, password):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    return reader.decrypt(password).status.name != "FAILED"


def _pages(reader):
    def walk(node):
        node = node.get_object()
        if node["/Type"] == "/Page":
            yield node
        else:
            for kid in node["/Kids"]:
                yield from walk(kid)

    return list(walk(reader.root["/Pages"]))


def _content(pdf, password=None):
    """The decoded content streams of every page, as text. The watermark is
    drawn by reportlab in Helvetica: its words appear here as written (the
    report body, drawn by wkhtmltopdf with embedded fonts, does not)."""
    from pyhanko.pdf_utils.generic import ArrayObject

    chunks = []
    for page in _pages(_reader(pdf, password)):
        contents = page["/Contents"]
        if isinstance(contents.get_object(), ArrayObject):
            parts = [part.get_object() for part in contents.get_object()]
        else:
            parts = [contents.get_object()]
        chunks.extend(part.data for part in parts)
    text = b"\n".join(chunks).decode("latin-1")
    # reportlab writes spaces and non-ASCII characters as octal escapes.
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def _perms(pdf):
    """The /P flags of an encrypted PDF (bit 3 print, 4 modify, 5 copy)."""
    return int(_reader(pdf).trailer["/Encrypt"]["/P"]) & 0xFFFFFFFF


@tagged("post_install", "-at_install")
class ProtectionCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A real PDF makes wkhtmltopdf fetch its stylesheets from report.url,
        # or web.base.url: the test server itself, whose request thread waits
        # for the registry lock this test holds. A closed address fails that
        # fetch at once; the PDF still renders, without styles.
        cls.env["ir.config_parameter"].sudo().set_param(
            "report.url", "http://127.0.0.1:9"
        )
        cls.Report = cls.env["ir.actions.report"].with_context(
            force_report_rendering=True
        )
        # web.basic_layout gives each record its own "article", which a
        # report that keeps a copy of what it prints needs.
        view = cls.env["ir.ui.view"].create(
            {
                "name": "bf_document_protection.test_task",
                "type": "qweb",
                "key": "bf_document_protection.test_task",
                "arch": """<t t-name="bf_document_protection.test_task">
                    <t t-call="web.html_container"><t t-foreach="docs" t-as="o">
                        <t t-call="web.basic_layout">
                            <div class="page"><p>Body <t t-out="o.name"/></p></div>
                        </t>
                    </t></t></t>""",
            }
        )
        cls.task_report = cls.env["ir.actions.report"].create(
            {
                "name": "Test task sheet",
                "model": "project.task",
                "report_type": "qweb-pdf",
                "report_name": view.key,
            }
        )
        cls.project_report = cls.env["ir.actions.report"].create(
            {
                "name": "Test mandate sheet",
                "model": "project.project",
                "report_type": "qweb-pdf",
                "report_name": view.key,
            }
        )
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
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

    def _print(self, report, records):
        content, kind = self.Report._render_qweb_pdf(report.id, records.ids)
        self.assertEqual(kind, "pdf")
        return content

    # -- mandate password -------------------------------------------------

    def test_protection_draws_a_password(self):
        password = self.protected.bf_doc_password
        self.assertRegex(password, r"^([a-z2-9]{4}-){3}[a-z2-9]{4}$")
        other = self.env["project.project"].create(
            {"name": "Other", "bf_doc_protected": True}
        )
        self.assertNotEqual(password, other.bf_doc_password)

    def test_unprotected_project_has_no_password(self):
        self.assertFalse(self.open_project.bf_doc_password)

    def test_turning_protection_on_draws_a_password(self):
        self.open_project.bf_doc_protected = True
        self.assertTrue(self.open_project.bf_doc_password)

    def test_emptying_the_password_draws_a_new_one(self):
        old = self.protected.bf_doc_password
        self.protected.bf_doc_password = False
        self.assertTrue(self.protected.bf_doc_password)
        self.assertNotEqual(self.protected.bf_doc_password, old)

    def test_password_typed_by_hand(self):
        self.protected.bf_doc_password = "Agreed-With-Client"
        self.assertEqual(self.protected.bf_doc_password, "Agreed-With-Client")
        self.assertTrue(
            _opens_with(self._print(self.task_report, self.task), "Agreed-With-Client")
        )

    def test_password_with_spaces_refused(self):
        with self.assertRaises(ValidationError):
            self.protected.bf_doc_password = " padded "

    def test_renew(self):
        old = self.protected.bf_doc_password
        self.protected.action_bf_doc_renew_password()
        self.assertNotEqual(self.protected.bf_doc_password, old)
        pdf = self._print(self.task_report, self.task)
        self.assertFalse(_opens_with(pdf, old))
        self.assertTrue(_opens_with(pdf, self.protected.bf_doc_password))

    def test_company_setting_protects_new_projects(self):
        from odoo.tests import Form

        self.env.company.bf_doc_protect_new_projects = True
        project = self.env["project.project"].create({"name": "New mandate"})
        self.assertTrue(project.bf_doc_protected)
        self.assertTrue(project.bf_doc_password)
        # The web client sends every field of the form: the setting must
        # come through the defaults, not through a missing key.
        form = Form(self.env["project.project"])
        form.name = "From the form"
        project = form.save()
        self.assertTrue(project.bf_doc_protected)
        self.assertTrue(project.bf_doc_password)
        # An explicit value still wins.
        project = self.env["project.project"].create(
            {"name": "Explicit", "bf_doc_protected": False}
        )
        self.assertFalse(project.bf_doc_protected)

    def test_install_protects_nothing(self):
        # No field default: installing must not protect existing projects.
        field = self.env["project.project"]._fields["bf_doc_protected"]
        self.assertFalse(field.default)
        project = self.env["project.project"].create({"name": "Plain"})
        self.assertFalse(project.bf_doc_protected)

    def test_short_password_refused(self):
        with self.assertRaises(ValidationError):
            self.protected.bf_doc_password = "1234"

    def test_passwords_of_other_companies_hidden(self):
        other_company = self.env["res.company"].create({"name": "Other Co"})
        theirs = self.env["project.project"].create(
            {"name": "Theirs", "bf_doc_protected": True, "company_id": other_company.id}
        )
        self.env["bf.document.password"].create(
            {"project_id": theirs.id, "type_id": self.default_type.id}
        )
        manager = new_test_user(
            self.env,
            "bf_doc_mgr",
            groups="project.group_project_manager",
            company_id=self.env.company.id,
            company_ids=[(6, 0, self.env.company.ids)],
        )
        lines = self.env["bf.document.password"].with_user(manager).search([])
        self.assertNotIn(theirs, lines.project_id)

    def test_copy_does_not_carry_protection_or_password(self):
        copy = self.protected.copy()
        self.assertFalse(copy.bf_doc_protected)
        self.assertFalse(copy.bf_doc_password)

    def test_project_user_cannot_turn_protection_off(self):
        user = new_test_user(
            self.env, "bf_doc_off", groups="project.group_project_user"
        )
        with self.assertRaises(AccessError):
            self.protected.with_user(user).write({"bf_doc_protected": False})
        self.assertTrue(self.protected.bf_doc_protected)

    def test_protection_flag_hidden_from_project_users(self):
        user = new_test_user(
            self.env, "bf_doc_flag", groups="project.group_project_user"
        )
        with self.assertRaises(AccessError):
            self.protected.with_user(user).read(["bf_doc_protected"])

    def test_plan_called_by_someone_who_cannot_read_the_mandate(self):
        # Lots 2 to 4 call the plan with the records of whoever sends. Someone
        # who follows a task of a private project, without reading the
        # project, still gets the mandate's protection.
        user = new_test_user(
            self.env, "bf_doc_plan", groups="project.group_project_user"
        )
        self.protected.privacy_visibility = "followers"
        self.task.message_subscribe(partner_ids=user.partner_id.ids)
        task = self.task.with_user(user)
        task.check_access("read")
        with self.assertRaises(AccessError):
            self.protected.with_user(user).check_access("read")
        Protection = self.env["bf.document.protection"].with_user(user)
        plan = Protection._plan(task, self.default_type.with_user(user))
        self.assertEqual(plan[0], self.protected)
        self.assertEqual(plan[2], self.protected.bf_doc_password)

    def test_password_hidden_from_project_users(self):
        user = new_test_user(
            self.env, "bf_doc_user", groups="project.group_project_user"
        )
        with self.assertRaises(AccessError):
            self.protected.with_user(user).read(["bf_doc_password"])
        with self.assertRaises(AccessError):
            self.env["bf.document.password"].with_user(user).search([])

    def _notes(self, project):
        return project.message_ids.filtered(
            lambda m: "Document passwords displayed" in (m.body or "")
        )

    def test_manager_shows_the_passwords_in_clear_with_a_note(self):
        manager = new_test_user(
            self.env, "bf_doc_show", groups="project.group_project_manager"
        )
        project = self.protected.with_user(manager)
        action = project.action_bf_doc_show_passwords()
        view = self.env.ref(
            "bf_document_protection.project_project_view_form_bf_doc_passwords"
        )
        self.assertEqual(action["target"], "new")
        self.assertEqual(action["res_id"], self.protected.id)
        self.assertEqual(action["views"], [(view.id, "form")])
        # The dialog's fields carry no password="True": the manager reads it.
        arch = project.get_views([(view.id, "form")])["views"]["form"]["arch"]
        self.assertIn('name="bf_doc_password"', arch)
        self.assertNotIn('password="', arch)
        self.assertEqual(
            project.read(["bf_doc_password"])[0]["bf_doc_password"],
            self.protected.bf_doc_password,
        )
        note = self._notes(self.protected)
        self.assertEqual(len(note), 1)
        self.assertEqual(note.author_id, manager.partner_id)
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        self.assertIn(manager.name, note.body)
        # A trace, not a message: nobody is notified.
        self.assertFalse(note.partner_ids)
        self.assertFalse(note.notification_ids)

    def test_manager_without_email_can_show_the_passwords(self):
        manager = new_test_user(
            self.env, "bf_doc_show_nomail", groups="project.group_project_manager"
        )
        manager.partner_id.email = False
        self.protected.with_user(manager).action_bf_doc_show_passwords()
        self.assertEqual(self._notes(self.protected).author_id, manager.partner_id)

    def test_project_user_cannot_show_the_passwords(self):
        user = new_test_user(
            self.env, "bf_doc_noshow", groups="project.group_project_user"
        )
        # The module's own refusal, not the one mail.message would raise later:
        # a user allowed to post on the project must still be refused.
        with self.assertRaisesRegex(AccessError, "Only project managers"):
            self.protected.with_user(user).action_bf_doc_show_passwords()
        self.assertFalse(self._notes(self.protected))

    def test_show_needs_to_read_the_mandate(self):
        # A manager of another company, or of a project the rules hide.
        manager = new_test_user(
            self.env, "bf_doc_show_rule", groups="project.group_project_manager"
        )
        other = self.env["res.company"].create({"name": "Other company"})
        hidden = self.env["project.project"].create(
            {"name": "Elsewhere", "company_id": other.id, "bf_doc_protected": True}
        )
        # The record rule, before anything is posted.
        with self.assertRaisesRegex(AccessError, r"top[- ]secret"):
            hidden.with_user(manager).action_bf_doc_show_passwords()
        self.assertFalse(self._notes(hidden))

    # -- printing ----------------------------------------------------------

    def test_unprotected_mandate_prints_in_clear(self):
        pdf = self._print(self.task_report, self.open_task)
        self.assertFalse(_reader(pdf).encrypted)
        self.assertNotIn("Confidential", _content(pdf))

    def test_protected_mandate_prints_locked(self):
        pdf = self._print(self.task_report, self.task)
        self.assertTrue(_reader(pdf).encrypted)
        self.assertFalse(_opens_with(pdf, "wrong"))
        self.assertFalse(_opens_with(pdf, ""))
        content = _content(pdf, self.protected.bf_doc_password)
        self.assertIn("Confidential", content)
        self.assertIn("Mandate Alpha", content)

    def test_the_project_itself_is_a_mandate(self):
        pdf = self._print(self.project_report, self.protected)
        self.assertTrue(_opens_with(pdf, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(pdf, ""))

    def test_password_by_document_type(self):
        minutes = self.env["bf.document.protection.type"].create(
            {"name": "Minutes", "report_ids": [(6, 0, self.task_report.ids)]}
        )
        line = self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": minutes.id,
                "password": "Minutes-Only",
            }
        )
        pdf = self._print(self.task_report, self.task)
        self.assertTrue(_opens_with(pdf, "Minutes-Only"))
        self.assertFalse(_opens_with(pdf, self.protected.bf_doc_password))
        # The other reports keep the mandate's password.
        pdf = self._print(self.project_report, self.protected)
        self.assertTrue(_opens_with(pdf, self.protected.bf_doc_password))
        line.action_renew()
        self.assertNotEqual(line.password, "Minutes-Only")

    def test_restrictions_follow_the_type(self):
        self.default_type.write(
            {"allow_copy": False, "allow_modify": False, "allow_print": True}
        )
        raw = _perms(self._print(self.task_report, self.task))
        self.assertTrue(raw & 4, "printing allowed")
        self.assertFalse(raw & 16, "copying refused")
        self.assertFalse(raw & 8, "modifying refused")

    def test_everything_allowed_by_the_type(self):
        self.default_type.write(
            {"allow_copy": True, "allow_modify": True, "allow_print": True}
        )
        raw = _perms(self._print(self.task_report, self.task))
        self.assertTrue(raw & 4 and raw & 16 and raw & 8)

    def test_printing_refused_by_the_type(self):
        self.default_type.write({"allow_print": False})
        self.assertFalse(_perms(self._print(self.task_report, self.task)) & 4)

    def test_restrictions_without_password(self):
        self.default_type.write({"encrypt": False, "allow_copy": False})
        pdf = self._print(self.task_report, self.task)
        self.assertTrue(_reader(pdf).encrypted)
        # Opens without a password, the restriction stays.
        self.assertTrue(_opens_with(pdf, ""))
        self.assertFalse(_perms(pdf) & 16)

    def test_watermark_only(self):
        self.default_type.write({"encrypt": False, "allow_modify": True})
        pdf = self._print(self.task_report, self.task)
        self.assertFalse(_reader(pdf).encrypted)
        self.assertIn("Confidential", _content(pdf))

    def test_password_without_watermark(self):
        self.default_type.write({"watermark": False})
        pdf = self._print(self.task_report, self.task)
        self.assertNotIn("Confidential", _content(pdf, self.protected.bf_doc_password))

    def test_type_without_protection_prints_in_clear(self):
        self.default_type.write(
            {"encrypt": False, "watermark": False, "allow_modify": True}
        )
        pdf = self._print(self.task_report, self.task)
        self.assertFalse(_reader(pdf).encrypted)
        self.assertNotIn("Confidential", _content(pdf))

    def test_no_type_left_refuses_instead_of_clear(self):
        self.default_type.active = False
        with self.assertRaises(UserError):
            self._print(self.task_report, self.task)
        # An unprotected mandate still prints.
        self.assertFalse(
            _reader(self._print(self.task_report, self.open_task)).encrypted
        )

    def test_mixed_with_unprotected_refused(self):
        with self.assertRaises(UserError):
            self._print(self.task_report, self.task | self.open_task)
        loose = self.env["project.task"].create({"name": "No project"})
        with self.assertRaises(UserError):
            self._print(self.task_report, self.task | loose)

    def test_archived_type_never_picked(self):
        # /report/pdf applies the context the browser sends: active_test=False
        # must not bring back an archived type without protection.
        clear = self.env["bf.document.protection.type"].create(
            {
                "name": "Internal",
                "sequence": 1,
                "encrypt": False,
                "watermark": False,
                "allow_modify": True,
                "report_ids": [(6, 0, self.task_report.ids)],
            }
        )
        clear.active = False
        self.env["bf.document.protection.type"].create(
            {
                "name": "Client",
                "sequence": 2,
                "report_ids": [(6, 0, self.task_report.ids)],
            }
        )
        report = self.Report.with_context(active_test=False)
        content, _kind = report._render_qweb_pdf(self.task_report.id, self.task.ids)
        self.assertFalse(_opens_with(content, ""))

    def test_other_models_need_a_type(self):
        # Quotes, purchase orders and products also carry a project_id: the
        # default type leaves their reports alone, a type that lists one
        # protects it.
        Type = self.env["bf.document.protection.type"]
        other = self.env["ir.actions.report"].create(
            {
                "name": "Test timesheet",
                "model": "account.analytic.line",
                "report_type": "qweb-pdf",
                "report_name": "bf_document_protection.test_task",
            }
        )
        self.assertFalse(Type._for_report(other))
        listed = Type.create({"name": "Timesheets", "report_ids": [(6, 0, other.ids)]})
        self.assertEqual(Type._for_report(other), listed)
        self.assertEqual(Type._for_report(self.task_report), self.default_type)

    def test_two_mandates_with_two_passwords_refused(self):
        other = self.env["project.project"].create(
            {"name": "Mandate Beta", "bf_doc_protected": True}
        )
        task = self.env["project.task"].create({"name": "Beta", "project_id": other.id})
        with self.assertRaises(UserError):
            self._print(self.task_report, self.task | task)

    def test_two_mandates_sharing_a_password_refused(self):
        # One PDF names one mandate: the document of one client never names
        # another, even when they share a password.
        other = self.env["project.project"].create(
            {
                "name": "Mandate Beta",
                "bf_doc_protected": True,
                "bf_doc_password": self.protected.bf_doc_password,
            }
        )
        task = self.env["project.task"].create({"name": "Beta", "project_id": other.id})
        with self.assertRaises(UserError):
            self._print(self.task_report, self.task | task)

    def test_one_mandate_several_records(self):
        task = self.env["project.task"].create(
            {"name": "Second", "project_id": self.protected.id}
        )
        pdf = self._print(self.task_report, self.task | task)
        reader = _reader(pdf, self.protected.bf_doc_password)
        self.assertEqual(len(_pages(reader)), 2)

    def test_mix_allowed_when_no_type_protects(self):
        # A report no type covers, or a type that protects nothing, leaves a
        # mixed batch alone, as it leaves a protected one.
        Protection = self.env["bf.document.protection"]
        batch = self.task | self.open_task
        self.assertIsNone(Protection._plan(batch, self.env["bf.document.protection.type"]))
        idle = self.env["bf.document.protection.type"].create(
            {
                "name": "Internal",
                "encrypt": False,
                "watermark": False,
                "allow_modify": True,
                "report_ids": [(6, 0, self.task_report.ids)],
            }
        )
        self.assertIsNone(Protection._plan(batch, idle))
        self.assertFalse(_reader(self._print(self.task_report, batch)).encrypted)

    def _stored_copies(self):
        return self.env["ir.attachment"].search_count(
            [("res_model", "=", "project.task"), ("res_id", "=", self.task.id)]
        )

    def test_no_clear_copy_is_kept(self):
        self.task_report.write({"attachment": "'sheet.pdf'", "attachment_use": True})
        before = self._stored_copies()
        self._print(self.task_report, self.task)
        self.assertEqual(self._stored_copies(), before)

    def test_a_stored_clear_copy_is_not_handed_back(self):
        self.task_report.write({"attachment": "'sheet.pdf'", "attachment_use": True})
        self.protected.bf_doc_protected = False
        before = self._stored_copies()
        self._print(self.task_report, self.task)  # stored in clear while open
        self.assertEqual(self._stored_copies(), before + 1)
        self.protected.bf_doc_protected = True
        self.assertTrue(_reader(self._print(self.task_report, self.task)).encrypted)

    def test_door_opens_for_server_code_only(self):
        with pdf_tools.rendering_open():
            pdf = self._print(self.task_report, self.task)
        self.assertFalse(_reader(pdf).encrypted)
        self.assertTrue(_reader(self._print(self.task_report, self.task)).encrypted)

    def test_empty_password_refuses_instead_of_clear(self):
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        doc = canvas.Canvas(buf)
        doc.drawString(10, 10, "a")
        doc.showPage()
        doc.save()
        self.default_type.watermark = False
        plan = (self.protected, self.default_type, "")
        with self.assertRaises(UserError):
            self.env["bf.document.protection"]._protect(buf.getvalue(), plan)

    def test_watermark_keeps_form_fields(self):
        from reportlab.pdfgen import canvas

        from odoo.tools import pdf as otools_pdf

        buf = io.BytesIO()
        doc = canvas.Canvas(buf)
        doc.acroForm.textfield(name="client_name", x=50, y=700, value="Filled")
        doc.showPage()
        doc.save()
        out = pdf_tools.stamp_pdf(self.env, buf.getvalue(), ["Confidential"])
        reader = otools_pdf.PdfReader(io.BytesIO(out))
        self.assertEqual(reader.get_fields()["client_name"].get("/V"), "Filled")
        self.assertIn("Confidential", _content(out))
        # No clear copy of the page rides along with the widget (/P).
        self.assertEqual(len(re.findall(rb"/Type\s*/Page(?![s\w])", out)), 1)

    def test_printed_by_a_project_user(self):
        user = new_test_user(
            self.env,
            "bf_doc_printer",
            name="Printer Person",
            groups="project.group_project_user",
        )
        self.protected.privacy_visibility = "employees"
        content, _kind = self.Report.with_user(user)._render_qweb_pdf(
            self.task_report.id, self.task.ids
        )
        # The password the user cannot read still locks what the user prints.
        self.assertFalse(_opens_with(content, ""))
        self.assertIn(
            "Printer Person", _content(content, self.protected.bf_doc_password)
        )

    def test_missing_pyhanko_refuses_instead_of_clear(self):
        with (
            patch.dict("sys.modules", {"pyhanko.pdf_utils.writer": None}),
            self.assertRaises(UserError),
        ):
            self._print(self.task_report, self.task)

    @mute_logger("odoo.addons.bf_document_protection.models.pdf_tools")
    def test_failed_watermark_refuses_instead_of_clear(self):
        self.default_type.write({"encrypt": False, "allow_modify": True})
        with (
            patch("reportlab.pdfgen.canvas.Canvas", side_effect=RuntimeError),
            self.assertRaises(UserError),
        ):
            self._print(self.task_report, self.task)

    def test_duplicate_a_type(self):
        copy = (
            self.env["bf.document.protection.type"]
            .create({"name": "Minutes", "report_ids": [(6, 0, self.task_report.ids)]})
            .copy()
        )
        self.assertFalse(copy.report_ids)
        self.assertFalse(self.default_type.copy().is_default)

    def test_constraints_hold_on_write_and_unarchive(self):
        Type = self.env["bf.document.protection.type"]
        second = Type.create({"name": "Second"})
        with self.assertRaises(ValidationError):
            second.is_default = True
        a = Type.create({"name": "A", "report_ids": [(6, 0, self.task_report.ids)]})
        a.active = False
        b = Type.create({"name": "B", "report_ids": [(6, 0, self.task_report.ids)]})
        with self.assertRaises(ValidationError):
            a.active = True
        del b

    def test_one_default_type_only(self):
        with self.assertRaises(ValidationError):
            self.env["bf.document.protection.type"].create({"name": "Second", "is_default": True})

    def test_report_in_one_type_only(self):
        reports = [(6, 0, self.task_report.ids)]
        self.env["bf.document.protection.type"].create({"name": "A", "report_ids": reports})
        with self.assertRaises(ValidationError):
            self.env["bf.document.protection.type"].create({"name": "B", "report_ids": reports})
