"""The Signature questions of bf_survey_sign on the filed sheet.

This module does not depend on bf_survey_sign: these tests run only where it
is installed, and the last one checks that a sheet without it is unchanged.
"""
from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged

SIGNER = "Jane Roe, Chief Executive"


def _sign_installed(env):
    return bool(env["ir.module.module"].sudo().search_count(
        [("name", "=", "bf_survey_sign"), ("state", "=", "installed")]))


@tagged("post_install", "-at_install")
class TestAnswerSheetSignature(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not _sign_installed(cls.env):
            cls.skipTest(cls, "bf_survey_sign is not installed")
        from odoo.addons.bf_survey_sign.tests.common import data_uri, png_b64
        cls.data_uri, cls.png_b64 = staticmethod(data_uri), staticmethod(png_b64)
        cls.survey = cls.env["survey.survey"].create({"title": "Pledge"})
        if "bf_numbering" in cls.survey._fields:
            cls.survey.bf_numbering = False
        cls.survey.write({"question_and_page_ids": [
            (0, 0, {"title": "Commitments", "is_page": True, "sequence": 10}),
            (0, 0, {"title": "Your company", "question_type": "char_box", "sequence": 20}),
            (0, 0, {"title": "Signature", "question_type": "bf_signature", "sequence": 30,
                    "bf_sign_ask_name": True, "constr_mandatory": True}),
        ]})
        questions = cls.survey.question_and_page_ids.filtered(lambda q: not q.is_page)
        cls.q_text, cls.q_sign = questions

    def _response(self, sign=True):
        response = self.env["survey.user_input"].create({"survey_id": self.survey.id})
        response._save_lines(self.q_text, "Acme Tools")
        if sign:
            response._save_lines(self.q_sign, {
                "name": SIGNER, "image": self.data_uri(self.png_b64()), "mode": "draw"})
        response._mark_done()
        return response

    def _answer(self, response):
        for section in response._bf_sheet_sections():
            for question in section["questions"]:
                if question["title"] == "Signature":
                    return question["answer"]
        return None

    def _line(self, response):
        return response.user_input_line_ids.filtered(lambda l: l.answer_type == "bf_signature")

    def _html(self, response):
        report = self.env.ref("bf_survey_answer_sheet.action_report_answer_sheet")
        html, _ = report._render_qweb_html(report.report_name, response.ids)
        return html.decode() if isinstance(html, bytes) else html

    def test_the_signature_is_printed_with_its_name_and_time(self):
        response = self._response()
        answer = self._answer(response)
        self.assertEqual(answer["kind"], "signature")
        self.assertTrue(answer["image"].startswith("data:image/png;base64,iVBOR"))
        self.assertEqual(answer["name"], SIGNER)
        self.assertEqual(answer["signed_at"], self._line(response).bf_signed_at_display)
        self.assertTrue(answer["signed_at"])
        html = self._html(response)
        self.assertIn('src="data:image/png;base64,iVBOR', html)
        self.assertIn(SIGNER, html)
        self.assertIn(answer["signed_at"], html)
        self.assertEqual(response._bf_sheet_notices(), [])

    def test_answers_changed_after_signing_are_said_so(self):
        response = self._response()
        response._save_lines(self.q_text, "Acme Tools and Dies")
        notices = response._bf_sheet_notices()
        self.assertTrue(any("changed after it was signed" in n for n in notices), notices)
        self.assertIn("changed after it was signed", self._html(response))

    def test_a_replaced_image_is_not_printed(self):
        response = self._response()
        self._line(response).bf_signature_image = self.png_b64(color=(200, 30, 30, 255))
        self.assertFalse(self._answer(response)["image"])
        html = self._html(response)
        self.assertIn("no longer matches the one that was given", html)
        self.assertIn("Signature image unavailable", html)

    def test_an_erased_image_is_lost_not_changed(self):
        response = self._response()
        self._line(response).bf_signature_image = False
        notices = response._bf_sheet_notices()
        self.assertTrue(any("cannot be found" in n for n in notices), notices)
        self.assertFalse(any("no longer matches" in n for n in notices), notices)

    def test_a_missing_mandatory_signature_is_said_so(self):
        response = self._response(sign=False)
        self.assertEqual(self._answer(response)["kind"], "none")
        self.assertTrue(any("mandatory signature is missing" in n
                            for n in response._bf_sheet_notices()))

    def test_the_filed_sheet_carries_the_signature(self):
        """The same path as the filing: render, then encrypt."""
        response = self._response()
        pdf = response._bf_sheet_render()
        self.assertTrue(pdf.startswith(b"%PDF"))
        unsigned = self._response(sign=False)._bf_sheet_render()
        images = pdf.count(b"/Subtype /Image")
        self.assertGreater(images, unsigned.count(b"/Subtype /Image"),
                           "the signature image is drawn in the PDF")

    def test_the_manifest_does_not_depend_on_bf_survey_sign(self):
        self.assertNotIn("bf_survey_sign", get_manifest("bf_survey_answer_sheet")["depends"])
