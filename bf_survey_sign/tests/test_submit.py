import json

from odoo.tests import HttpCase, tagged

from odoo.addons.survey.tests import common

from .common import data_uri, png_b64


@tagged("-at_install", "post_install")
class TestSurveySignatureSubmit(common.TestSurveyCommon, HttpCase):
    """The whole public flow, through the routes the form calls."""

    def setUp(self):
        super().setUp()
        self.survey_s = self.env["survey.survey"].create({
            "title": "Signed questionnaire",
            "access_mode": "public",
            "users_login_required": False,
            "users_can_go_back": True,
            "questions_layout": "page_per_section",
        })
        S = self.env["survey.question"]
        self.p1 = S.create({"survey_id": self.survey_s.id, "title": "P1", "is_page": True,
                            "question_type": False, "sequence": 1})
        self.q_company = S.create({"survey_id": self.survey_s.id, "title": "Company",
                                   "question_type": "char_box", "sequence": 2})
        self.p2 = S.create({"survey_id": self.survey_s.id, "title": "P2", "is_page": True,
                            "question_type": False, "sequence": 3})
        self.q_sign = S.create({"survey_id": self.survey_s.id, "title": "Sign here please",
                                "question_type": "bf_signature", "sequence": 4,
                                "constr_mandatory": True, "bf_sign_name_label": "Name and title",
                                "question_placeholder": "First Last, title"})
        self.p3 = S.create({"survey_id": self.survey_s.id, "title": "P3", "is_page": True,
                            "question_type": False, "sequence": 5})
        self.q_last = S.create({"survey_id": self.survey_s.id, "title": "Anything else",
                                "question_type": "char_box", "sequence": 6})

    def _submit(self, token, csrf, page, values, **extra):
        post = {"page_id": page.id, "csrf_token": csrf, "token": token, **extra}
        post.update({str(k): v for k, v in values.items()})
        response = self._access_submit(self.survey_s, token, post)
        self.assertEqual(response.status_code, 200)
        return response.json().get("result")

    def test_public_flow(self):
        response = self._access_start(self.survey_s)
        csrf = self._find_csrf_token(response.text)
        answer = self.env["survey.user_input"].search([("survey_id", "=", self.survey_s.id)])
        token = answer.access_token
        self._access_begin(self.survey_s, token)

        self._submit(token, csrf, self.p1, {self.q_company.id: "ACME"})
        page = self._access_page(self.survey_s, token).text
        self.assertIn("o_bf_survey_signature", page)
        self.assertIn('data-stored="0"', page)
        self.assertIn("Name and title", page)
        self.assertIn('placeholder="First Last, title"', page)

        # Blank pad: refused, nothing saved.
        result = self._submit(token, csrf, self.p2, {self.q_sign.id: {
            "name": "Ada", "image": data_uri(png_b64(blank=True)), "mode": "draw"}})
        self.assertIn("validation", json.dumps(result))
        self.assertIn(str(self.q_sign.id), json.dumps(result))
        self.assertFalse(answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_sign))

        # A real signature.
        self._submit(token, csrf, self.p2, {self.q_sign.id: {
            "name": "Ada Lovelace, CEO", "image": data_uri(png_b64()), "mode": "draw"}})
        line = answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_sign)
        self.assertEqual(line.answer_type, "bf_signature")
        self.assertEqual(line.value_char_box, "Ada Lovelace, CEO")
        self.assertEqual(line.bf_signed_ip, "127.0.0.1")
        self.assertTrue(line.bf_signed_user_agent)
        signed_at, sha = line.bf_signed_at, line.bf_signature_sha256

        # Back from page 3: the stored signature is shown, and "keep" leaves it.
        # The form gets the previous page in the submit response itself.
        result = self._submit(token, csrf, self.p3, {self.q_last.id: ""}, previous_page_id=self.p2.id)
        page = result[1]["survey_content"]
        self.assertIn("Sign here please", page)
        self.assertIn('data-stored="1"', page)
        self.assertIn("o_bf_sign_stored_img", page)
        self.assertIn("data:image/png;base64,", page)
        self._submit(token, csrf, self.p2, {self.q_sign.id: {"keep": True}})
        line = answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_sign)
        self.assertEqual((line.bf_signed_at, line.bf_signature_sha256), (signed_at, sha))

        self._submit(token, csrf, self.p3, {self.q_last.id: "No"})
        self.assertEqual(answer.state, "done")
        self.assertEqual(answer.bf_signature_status, "signed")
        self.assertEqual(len(answer.bf_answers_sha256), 64)

        # Printed response: name, image, date.
        printed = self.url_open(
            f"/survey/print/{self.survey_s.access_token}?answer_token={token}").text
        self.assertIn("Ada Lovelace, CEO", printed)
        self.assertIn("o_bf_sign_print_signed_on", printed)
        self.assertIn("data:image/png;base64,", printed)

        # Results page: the signer is listed.
        self.authenticate("admin", "admin")
        results = self.url_open(f"/survey/results/{self.survey_s.id}")
        self.assertEqual(results.status_code, 200)
        self.assertIn("Ada Lovelace, CEO", results.text)

    def _print(self, answer):
        self.env.flush_all()
        return self.url_open(
            f"/survey/print/{self.survey_s.access_token}?answer_token={answer.access_token}").text

    def _answered(self, sign=True, submit=True):
        answer = self.survey_s._create_answer(email="ada@example.com")
        answer._save_lines(self.q_company, "ACME")
        if sign:
            answer._save_lines(self.q_sign, {
                "name": "Ada Lovelace, CEO", "image": data_uri(png_b64()), "mode": "draw"})
        answer._save_lines(self.q_last, "No")
        if submit:
            answer._mark_done()
        return answer

    def test_print_shows_only_the_signed_image(self):
        """The printed response (what the respondent and a manager look at)
        shows the signature only while it is the one that was given, and says
        what the status of the response says. Read by its classes: the page
        is in the language of the website."""
        intact = self._answered()
        page = self._print(intact)
        self.assertIn("o_bf_sign_stored_img", page)
        self.assertNotIn("o_bf_sign_print_notice", page)
        self.assertNotIn("o_bf_sign_print_unavailable", page)

        replaced = self._answered()
        other = png_b64(size=(320, 110))
        replaced.user_input_line_ids.filtered(
            lambda l: l.answer_type == "bf_signature").bf_signature_image = other
        self.assertEqual(replaced.bf_signature_status, "altered")
        page = self._print(replaced)
        self.assertIn("o_bf_sign_print_altered", page)
        self.assertIn("o_bf_sign_print_unavailable", page)
        self.assertNotIn("o_bf_sign_stored_img", page)
        self.assertNotIn(other[-60:], page)
        self.assertIn("Ada Lovelace, CEO", page)

        missing = self._answered(sign=False)
        self.assertEqual(missing.bf_signature_status, "missing")
        self.assertIn("o_bf_sign_print_missing", self._print(missing))

        unsealed = self._answered(submit=False)
        unsealed.state = "done"
        self.assertEqual(unsealed.bf_signature_status, "unsealed")
        page = self._print(unsealed)
        self.assertIn("o_bf_sign_print_unsealed", page)
        self.assertIn("o_bf_sign_stored_img", page)

    def test_blank_print_has_a_box(self):
        self.authenticate("admin", "admin")
        printed = self.url_open(f"/survey/print/{self.survey_s.access_token}").text
        self.assertIn("o_bf_sign_print_blank_box", printed)
