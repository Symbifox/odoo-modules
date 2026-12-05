import io
import sys
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

ANSWERS = "bf_survey_export.action_report_bf_survey_answers"
QUESTIONS = "bf_survey_export.action_report_bf_survey_questions"
PASSWORD = "Essai-Mot-De-Passe"


def _reader(pdf):
    from pyhanko.pdf_utils.reader import PdfFileReader

    return PdfFileReader(io.BytesIO(pdf))


def _first_page_content(reader):
    from pyhanko.pdf_utils.generic import StreamObject

    contents = reader.root["/Pages"]["/Kids"][0]["/Contents"]
    if isinstance(contents, StreamObject):
        return contents.data
    return b"".join(part.get_object().data for part in contents)


@tagged("post_install", "-at_install")
class PdfPasswordCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Report = cls.env["ir.actions.report"].with_context(
            force_report_rendering=True
        )
        cls.survey = cls.env["survey.survey"].create({"title": "Locked intake"})
        cls.question = cls.env["survey.question"].create(
            {
                "survey_id": cls.survey.id,
                "title": "Your name",
                "sequence": 10,
                "question_type": "char_box",
            }
        )
        cls.response = cls._response(cls.survey, cls.question, "Ada")
        cls.other = cls.env["survey.survey"].create({"title": "Open intake"})
        cls.other_question = cls.env["survey.question"].create(
            {
                "survey_id": cls.other.id,
                "title": "Your town",
                "sequence": 10,
                "question_type": "char_box",
            }
        )
        cls.other_response = cls._response(cls.other, cls.other_question, "Lyon")
        # A report on responses that this module does not own, keeping a copy.
        view = cls.env["ir.ui.view"].create(
            {
                "name": "bf_test_foreign_report",
                "type": "qweb",
                "key": "bf_survey_export.bf_test_foreign_report",
                "arch": """<t t-name="bf_survey_export.bf_test_foreign_report">
                    <t t-call="web.html_container"><t t-foreach="docs" t-as="o">
                    <div class="article" t-att-data-oe-model="o._name"
                    t-att-data-oe-id="o.id"><div class="page">
                    <p>Foreign <t t-out="o.id"/></p></div></div>
                    </t></t></t>""",
            }
        )
        cls.foreign = cls.env["ir.actions.report"].create(
            {
                "name": "Foreign response report",
                "model": "survey.user_input",
                "report_type": "qweb-pdf",
                "report_name": view.key,
                "attachment": "'foreign-%s.pdf' % object.id",
                "attachment_use": False,
            }
        )
        cls.officer = new_test_user(
            cls.env,
            login="bf_lock_officer",
            groups="base.group_user,survey.group_survey_user",
        )

    @classmethod
    def _response(cls, survey, question, value):
        response = cls.env["survey.user_input"].create(
            {"survey_id": survey.id, "state": "done", "email": "r@example.com"}
        )
        response._save_lines(question, value)
        return response

    def _print(self, report, records, user=None):
        Report = self.Report.with_user(user) if user else self.Report
        pdf, kind = Report._render_qweb_pdf(report, records.ids)
        self.assertEqual(kind, "pdf")
        self.assertTrue(pdf.startswith(b"%PDF"))
        return pdf

    def test_without_password_the_pdf_is_open(self):
        pdf = self._print(ANSWERS, self.response)
        self.assertFalse(_reader(pdf).encrypted)

    def test_with_password_the_pdf_is_locked_aes256(self):
        clear = self._print(ANSWERS, self.response)
        self.survey.bf_pdf_password = PASSWORD
        locked = self._print(ANSWERS, self.response)
        self.assertIn(b"/AESV3", locked)
        reader = _reader(locked)
        self.assertTrue(reader.encrypted)
        self.assertNotEqual(reader.decrypt("wrong").status.name, "USER")
        reader = _reader(locked)
        self.assertEqual(reader.decrypt(PASSWORD).status.name, "USER")
        # The same document, page for page: nothing lost in the copy.
        original = _reader(clear)
        self.assertEqual(
            reader.root["/Pages"]["/Count"], original.root["/Pages"]["/Count"]
        )
        self.assertEqual(_first_page_content(reader), _first_page_content(original))

    def test_every_report_on_responses_is_locked(self):
        self.survey.bf_pdf_password = PASSWORD
        pdf = self._print(self.foreign, self.response)
        self.assertTrue(_reader(pdf).encrypted)

    def test_report_that_keeps_copies_keeps_none_while_locked(self):
        Attachment = self.env["ir.attachment"]
        domain = [
            ("res_model", "=", "survey.user_input"),
            ("name", "like", "foreign-"),
        ]
        self.survey.bf_pdf_password = PASSWORD
        self._print(self.foreign, self.response)
        self.assertFalse(Attachment.search(domain))
        # Control: the same report does keep its copy without a password.
        self._print(self.foreign, self.other_response)
        self.assertEqual(len(Attachment.search(domain)), 1)

    def test_blank_questionnaire_never_locked(self):
        self.survey.bf_pdf_password = PASSWORD
        pdf = self._print(QUESTIONS, self.survey)
        self.assertFalse(_reader(pdf).encrypted)

    def test_reports_on_other_models_never_look_up_a_password(self):
        # A survey's id can equal a locked response's id: only the report's
        # model tells them apart.
        self.survey.bf_pdf_password = PASSWORD
        with patch.object(
            type(self.env["survey.user_input"]),
            "_bf_pdf_password",
            side_effect=AssertionError("looked up for a survey report"),
        ):
            pdf = self._print(QUESTIONS, self.survey)
        self.assertFalse(_reader(pdf).encrypted)

    def test_rendering_open_from_python_only(self):
        from odoo.addons.bf_survey_export.models.pdf_lock import rendering_open

        self.survey.bf_pdf_password = PASSWORD
        with rendering_open():
            pdf = self._print(ANSWERS, self.response)
        self.assertFalse(_reader(pdf).encrypted)
        # Locked again once the block ends, even after an error inside it.
        with self.assertRaises(ZeroDivisionError), rendering_open():
            1 / 0  # noqa: B018
        self.assertTrue(_reader(self._print(ANSWERS, self.response)).encrypted)

    def test_no_context_key_opens_the_lock(self):
        # What a browser can send: any context. None of it may open the lock.
        self.survey.bf_pdf_password = PASSWORD
        Report = self.Report.with_context(
            rendering_open=True,
            bf_survey_export_rendering_open=True,
            report_pdf_no_attachment=True,
        )
        pdf, _kind = Report._render_qweb_pdf(ANSWERS, self.response.ids)
        self.assertTrue(_reader(pdf).encrypted)

    def test_another_survey_stays_open(self):
        self.survey.bf_pdf_password = PASSWORD
        pdf = self._print(ANSWERS, self.other_response)
        self.assertFalse(_reader(pdf).encrypted)

    def test_mixed_passwords_refused(self):
        self.survey.bf_pdf_password = PASSWORD
        with self.assertRaises(UserError):
            self.Report._render_qweb_pdf(
                ANSWERS, (self.response | self.other_response).ids
            )

    def test_same_password_together_is_locked(self):
        self.survey.bf_pdf_password = PASSWORD
        self.other.bf_pdf_password = PASSWORD
        pdf = self._print(ANSWERS, self.response | self.other_response)
        self.assertTrue(_reader(pdf).encrypted)

    def test_officer_prints_locked_without_reading_the_password(self):
        self.survey.bf_pdf_password = PASSWORD
        pdf = self._print(ANSWERS, self.response, user=self.officer)
        reader = _reader(pdf)
        self.assertEqual(reader.decrypt(PASSWORD).status.name, "USER")
        with self.assertRaises(AccessError):
            self.survey.with_user(self.officer).read(["bf_pdf_password"])

    def test_password_not_copied(self):
        self.survey.bf_pdf_password = PASSWORD
        self.assertFalse(self.survey.copy().sudo().bf_pdf_password)

    def test_password_without_edge_spaces(self):
        with self.assertRaises(ValidationError):
            self.survey.bf_pdf_password = " " + PASSWORD

    def test_no_password_without_pyhanko(self):
        with (
            patch.dict(sys.modules, {"pyhanko.pdf_utils.writer": None}),
            self.assertRaises(ValidationError),
        ):
            self.survey.bf_pdf_password = PASSWORD

    def test_never_in_clear_without_pyhanko(self):
        self.survey.bf_pdf_password = PASSWORD
        with (
            patch.dict(sys.modules, {"pyhanko.pdf_utils.writer": None}),
            self.assertRaises(UserError),
        ):
            self.Report._render_qweb_pdf(ANSWERS, self.response.ids)

    def test_never_in_clear_when_encryption_fails(self):
        self.survey.bf_pdf_password = PASSWORD
        with (
            patch(
                "pyhanko.pdf_utils.writer.copy_into_new_writer",
                side_effect=RuntimeError("boom"),
            ),
            self.assertRaises(UserError),
        ):
            self.Report._render_qweb_pdf(ANSWERS, self.response.ids)
