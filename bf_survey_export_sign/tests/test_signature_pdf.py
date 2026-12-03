import re
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_survey_export.models.survey_survey import (
    SurveySurvey as ExportSurvey,
)
from odoo.addons.bf_survey_sign.tests.common import data_uri, png_b64

QUESTIONS = "bf_survey_export.action_report_bf_survey_questions"
ANSWERS = "bf_survey_export.action_report_bf_survey_answers"
SIGNER = "Jane Roe, Chief Executive"
IP = "203.0.113.77"
BROWSER = "ProbeBrowser/9.4"


@tagged("post_install", "-at_install")
class SignaturePdfCase(TransactionCase):
    """A questionnaire that ends with a Signature question, and its PDFs."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.survey = cls.env["survey.survey"].create({"title": "Supplier pledge"})
        if "bf_numbering" in cls.survey._fields:
            cls.survey.bf_numbering = False
        cls._line("Commitments", 10, page=True)
        cls.q_text = cls._line("Your company", 20)
        cls.q_sign = cls._line(
            "Signature of the authorised person",
            30,
            question_type="bf_signature",
            bf_sign_ask_name=True,
            bf_sign_name_label="Name and title",
        )

    @classmethod
    def _line(cls, title, sequence, page=False, **vals):
        vals.update({"title": title, "sequence": sequence, "is_page": page})
        if not page:
            vals.setdefault("question_type", "char_box")
        cls.survey.write({"question_and_page_ids": [(0, 0, vals)]})
        return cls.survey.question_and_page_ids.filtered(lambda q: q.title == title)

    def _response(self, sign=True, submit=True, test_entry=False):
        response = self.env["survey.user_input"].create(
            {
                "survey_id": self.survey.id,
                "email": "pledge@example.com",
                "test_entry": test_entry,
            }
        )
        response._save_lines(self.q_text, "Acme Tools")
        if sign:
            line = response._save_lines(
                self.q_sign,
                {"name": SIGNER, "image": data_uri(png_b64()), "mode": "draw"},
            )
            line.write({"bf_signed_ip": IP, "bf_signed_user_agent": BROWSER})
        if submit:
            response._mark_done()
        return response

    def _item(self, response, title):
        for section in response._bf_answer_sections():
            for item in section["items"]:
                if item["title"] == title:
                    return item
        return None

    def _sign_line(self, response):
        return response.user_input_line_ids.filtered(
            lambda ln: ln.answer_type == "bf_signature"
        )

    def _html(self, report, records, user=None):
        Report = self.env["ir.actions.report"]
        if user:
            Report = Report.with_user(user)
        return Report._render_qweb_html(report, records.ids)[0].decode()

    # ------------------------------------------------------------------
    # A response
    # ------------------------------------------------------------------

    def test_signature_is_printed(self):
        response = self._response()
        self.assertEqual(response.bf_signature_status, "signed")
        item = self._item(response, self.q_sign.title)
        self.assertEqual(item["kind"], "signature")
        self.assertTrue(item["image"].startswith("data:image/png;base64,iVBOR"))
        self.assertEqual(item["name"], SIGNER)
        self.assertIn("UTC", item["signed_at"])
        html = self._html(ANSWERS, response)
        self.assertIn('src="data:image/png;base64,iVBOR', html)
        self.assertIn('alt="Signature"', html)
        self.assertIn(SIGNER, html)
        self.assertIn("Signed on", html)
        self.assertIn(item["signed_at"], html)
        self.assertNotIn('class="bfs-notice', html)
        self.assertNotIn("No answer", html)

    def test_trail_stays_in_odoo(self):
        response = self._response()
        line = response.user_input_line_ids.filtered(
            lambda ln: ln.answer_type == "bf_signature"
        )
        html = self._html(ANSWERS, response)
        for secret in (IP, BROWSER, line.bf_signature_sha256, response.bf_answers_sha256):
            self.assertTrue(secret)
            self.assertNotIn(secret, html)

    def test_answers_changed_after_signing_warn(self):
        response = self._response()
        response._save_lines(self.q_text, "Acme Tools and Dies")
        self.assertEqual(response.bf_signature_status, "altered")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("not the answers that were signed", html)
        # The signature is still shown, under the warning.
        self.assertLess(html.index('class="bfs-notice'), html.index('class="bfs-sig"'))

    def test_signature_deleted_after_submission_warns(self):
        response = self._response()
        response.user_input_line_ids.filtered(
            lambda ln: ln.answer_type == "bf_signature"
        ).unlink()
        self.assertEqual(response.bf_signature_status, "altered")
        self.assertIn('class="bfs-notice danger"', self._html(ANSWERS, response))

    def test_missing_mandatory_signature_warns(self):
        self.q_sign.constr_mandatory = True
        response = self._response(sign=False)
        self.assertEqual(response.bf_signature_status, "missing")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("A mandatory signature is missing from this response.", html)

    def test_signed_not_submitted_warns(self):
        response = self._response(submit=False)
        self.assertEqual(response.bf_signature_status, "pending")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice warning"', html)
        self.assertIn("not submitted yet", html)

    def test_no_signature_no_notice(self):
        response = self._response(sign=False)
        self.assertEqual(response.bf_signature_status, "none")
        self.assertEqual(response._bf_signature_notices(), [])
        html = self._html(ANSWERS, response)
        self.assertNotIn('class="bfs-notice', html)
        self.assertNotIn('class="bfs-sig"', html)

    def test_name_typed_before_the_conversion_stays_text(self):
        """A response given while the question was still a text question."""
        response = self._response(sign=False, submit=False)
        self.env["survey.user_input.line"].create(
            {
                "user_input_id": response.id,
                "question_id": self.q_sign.id,
                "survey_id": self.survey.id,
                "answer_type": "char_box",
                "value_char_box": SIGNER,
            }
        )
        response.state = "done"
        self.q_sign.constr_mandatory = True
        item = self._item(response, self.q_sign.title)
        self.assertEqual(
            item, {"title": self.q_sign.title, "kind": "bfs_typed", "value": SIGNER}
        )
        html = self._html(ANSWERS, response)
        self.assertNotIn('class="bfs-sig"', html)
        self.assertIn(SIGNER, html)
        self.assertIn('class="bfs-typed"', html)
        self.assertIn("Not signed (name entered as text)", html)
        # A typed name is an answer: no "signature missing" for it.
        self.assertNotIn('class="bfs-notice', html)

    def test_long_text_typed_before_the_conversion_stays_text(self):
        """The question was a multi-line text question before it became a
        Signature question: an answer too, never a missing signature."""
        response = self._response(sign=False, submit=False)
        self.env["survey.user_input.line"].create(
            {
                "user_input_id": response.id,
                "question_id": self.q_sign.id,
                "survey_id": self.survey.id,
                "answer_type": "text_box",
                "value_text_box": SIGNER,
            }
        )
        response.state = "done"
        self.q_sign.constr_mandatory = True
        item = self._item(response, self.q_sign.title)
        self.assertEqual(
            item, {"title": self.q_sign.title, "kind": "bfs_typed", "value": SIGNER}
        )
        html = self._html(ANSWERS, response)
        self.assertIn("Not signed (name entered as text)", html)
        self.assertNotIn('class="bfs-notice', html)

    def test_other_text_answers_carry_no_mention(self):
        response = self._response()
        self.assertEqual(
            self._item(response, self.q_text.title),
            {"title": self.q_text.title, "kind": "text", "value": "Acme Tools"},
        )
        self.assertNotIn('class="bfs-typed"', self._html(ANSWERS, response))

    def test_signature_erased_after_signing_warns(self):
        response = self._response()
        self._sign_line(response).bf_signature_image = False
        self.assertEqual(response.bf_signature_status, "altered")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        # A lost image is not called a changed one.
        self.assertIn("The image of the signature cannot be found", html)
        self.assertNotIn("no longer matches the one that was given", html)
        self.assertIn("Signature image unavailable", html)
        self.assertNotIn('alt="Signature"', html)
        self.assertIn(SIGNER, html)
        # The answers themselves are intact: not said to be changed.
        self.assertNotIn("were changed after it was signed and submitted", html)

    def test_signature_replaced_after_signing_warns(self):
        response = self._response()
        other = png_b64(color=(200, 30, 30, 255))
        self._sign_line(response).bf_signature_image = other
        self.assertEqual(response.bf_signature_status, "altered")
        self.assertFalse(self._item(response, self.q_sign.title)["image"])
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("no longer matches the one that was given", html)
        self.assertNotIn('alt="Signature"', html)
        self.assertNotIn(other[-60:], html)
        self.assertNotIn("The image of the signature cannot be found", html)
        # Only the image was replaced: the answers are not said to be changed.
        self.assertNotIn("were changed after it was signed and submitted", html)

    def test_unreadable_image_is_lost_not_changed(self):
        """The attachment is there, its file is not: the image is not
        printed, but nothing is said to have changed."""
        response = self._response()
        self.env.invalidate_all()
        attachment_model = type(self.env["ir.attachment"])
        with patch.object(attachment_model, "_file_read", lambda self, fname: b""):
            self.assertEqual(response.bf_signature_status, "signed")
            html = self._html(ANSWERS, response)
        self.assertIn("The image of the signature cannot be found", html)
        self.assertNotIn("no longer matches the one that was given", html)
        self.assertNotIn("were changed after it was signed and submitted", html)
        self.assertNotIn('alt="Signature"', html)

    def test_image_replaced_before_submission_warns_once(self):
        """Not sealed: the line warning says what changed, the warning about
        submitted answers does not apply."""
        response = self._response(submit=False)
        self._sign_line(response).bf_signature_image = png_b64(color=(200, 30, 30, 255))
        self.assertEqual(response.bf_signature_status, "altered")
        html = self._html(ANSWERS, response)
        self.assertIn("no longer matches the one that was given", html)
        self.assertNotIn("were changed after it was signed and submitted", html)
        self.assertNotIn('alt="Signature"', html)

    def test_image_replaced_before_submission_is_still_not_submitted(self):
        """The status says "altered", which takes precedence over "pending":
        the response is still not submitted, and the PDF says so."""
        response = self._response(submit=False)
        self._sign_line(response).bf_signature_image = png_b64(color=(200, 30, 30, 255))
        self.assertEqual(response.bf_signature_status, "altered")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice warning"', html)
        self.assertIn("Signed, but not submitted yet: the answers can still change.", html)
        self.assertNotIn(
            "not submitted yet", self._html(ANSWERS, self._response()))

    def test_signature_kept_intact_prints(self):
        """The same image written again is still the one that was signed."""
        response = self._response()
        line = self._sign_line(response)
        line.bf_signature_image = line.bf_signature_image
        self.assertTrue(self._item(response, self.q_sign.title)["image"])
        self.assertNotIn('class="bfs-notice', self._html(ANSWERS, response))

    def test_submitted_without_seal_warns(self):
        """Ended without _mark_done (a live session closed by its host, a
        state written directly): no fingerprint, so nothing would show a
        later change."""
        response = self._response(submit=False)
        response.state = "done"
        self.assertFalse(response.bf_answers_sha256)
        self.assertEqual(response.bf_signature_status, "unsealed")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice warning"', html)
        self.assertIn("not sealed when it was submitted", html)

    def test_second_mandatory_signature_missing_warns(self):
        self.q_sign.constr_mandatory = True
        self._line(
            "Signature of the witness",
            40,
            question_type="bf_signature",
            constr_mandatory=True,
        )
        response = self._response()
        self.assertEqual(response.bf_signature_status, "missing")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("A mandatory signature is missing from this response.", html)
        self.assertIn('class="bfs-sig"', html)

    def test_skipped_mandatory_signature_warns(self):
        self.q_sign.constr_mandatory = True
        response = self._response(sign=False, submit=False)
        response._save_lines(self.q_sign, "")
        self.assertTrue(response.user_input_line_ids.filtered("skipped"))
        response._mark_done()
        self.assertEqual(response.bf_signature_status, "missing")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("A mandatory signature is missing from this response.", html)

    def test_missing_signature_without_predefined_questions(self):
        """A response made without its list of questions (bf_survey_sign
        then sees no question at all): the survey's questions are read."""
        self.q_sign.constr_mandatory = True
        response = self.env["survey.user_input"].create(
            {"survey_id": self.survey.id, "predefined_question_ids": [(6, 0, [])]}
        )
        response._save_lines(self.q_text, "Acme Tools")
        response._mark_done()
        self.assertFalse(response.predefined_question_ids)
        self.assertEqual(response.bf_signature_status, "missing")
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice danger"', html)
        self.assertIn("A mandatory signature is missing from this response.", html)

    def test_mandatory_signature_not_missing_before_submission(self):
        self.q_sign.constr_mandatory = True
        response = self._response(sign=False, submit=False)
        self.assertNotIn('class="bfs-notice', self._html(ANSWERS, response))

    def test_hidden_mandatory_signature_is_not_missing(self):
        """A Signature question hidden by its condition was never shown."""
        self.q_sign.constr_mandatory = True
        q_choice = self._line("Do you agree?", 25, question_type="simple_choice")
        q_choice.write(
            {"suggested_answer_ids": [(0, 0, {"value": "Yes"}), (0, 0, {"value": "No"})]}
        )
        yes = q_choice.suggested_answer_ids.filtered(lambda a: a.value == "Yes")
        self.q_sign.triggering_answer_ids = yes
        no = q_choice.suggested_answer_ids - yes
        # Submitted, or ended without _mark_done (which also drops the hidden
        # questions from the list given to the respondent).
        for submitted in (True, False):
            with self.subTest(submitted=submitted):
                response = self._response(sign=False, submit=False)
                response._save_lines(q_choice, no.id)
                if submitted:
                    response._mark_done()
                else:
                    response.state = "done"
                    self.assertIn(self.q_sign, response.predefined_question_ids)
                self.assertNotIn('class="bfs-notice', self._html(ANSWERS, response))

    def test_test_response_warns(self):
        response = self._response(test_entry=True)
        html = self._html(ANSWERS, response)
        self.assertIn('class="bfs-notice warning"', html)
        self.assertIn("This is a test response.", html)
        self.assertNotIn("This is a test response.", self._html(ANSWERS, self._response()))

    def test_officer_prints_the_image(self):
        """The image is an attachment: a survey officer reads it with the
        response, without any right on attachments of their own."""
        officer = new_test_user(
            self.env, "bf_sign_pdf_off", groups="base.group_user,survey.group_survey_user"
        )
        response = self._response()
        self.env.flush_all()
        html = self._html(ANSWERS, response, user=officer)
        self.assertIn('src="data:image/png;base64,iVBOR', html)

    def test_employee_prints_nothing(self):
        employee = new_test_user(self.env, "bf_sign_pdf_emp", groups="base.group_user")
        response = self._response()
        with self.assertRaises(AccessError):
            self._html(ANSWERS, response, user=employee)

    def test_officer_outside_a_restricted_survey_prints_nothing(self):
        officer = new_test_user(
            self.env, "bf_sign_pdf_out", groups="base.group_user,survey.group_survey_user"
        )
        allowed = new_test_user(
            self.env, "bf_sign_pdf_in", groups="base.group_user,survey.group_survey_user"
        )
        self.survey.restrict_user_ids = allowed
        response = self._response()
        self.env.flush_all()
        with self.assertRaises(AccessError):
            self._html(ANSWERS, response, user=officer)
        self.assertIn(SIGNER, self._html(ANSWERS, response, user=allowed))

    # ------------------------------------------------------------------
    # The blank questionnaire
    # ------------------------------------------------------------------

    def test_blank_box_with_name_field(self):
        html = self._html(QUESTIONS, self.survey)
        self.assertIn('class="bfs-box"', html)
        self.assertIn("Name and title", html)
        box = html[html.index('class="bfs-box"'):]
        self.assertLess(box.index("Name and title"), box.index('class="bfs-pad"'))

    def test_blank_box_without_name_field(self):
        self.q_sign.bf_sign_ask_name = False
        html = self._html(QUESTIONS, self.survey)
        self.assertIn('class="bfs-box"', html)
        self.assertNotIn("Name and title", html)

    def test_blank_rows_stay_aligned(self):
        rows = self.survey._bf_questions_rows()
        named = [r for r in rows if "bf_sign_name" in r]
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0]["title"], self.q_sign.title)
        self.assertEqual(named[0]["bf_sign_name"], "Name and title")

    def _witness(self):
        return self._line(
            "Signature of the witness",
            40,
            question_type="bf_signature",
            bf_sign_ask_name=True,
            bf_sign_name_label="Witness name",
        )

    def test_two_signature_boxes_keep_their_own_labels(self):
        witness = self._witness()
        rows = self.survey._bf_questions_rows()
        named = {r["title"]: r["bf_sign_name"] for r in rows if "bf_sign_name" in r}
        self.assertEqual(
            named, {self.q_sign.title: "Name and title", witness.title: "Witness name"}
        )
        html = self._html(QUESTIONS, self.survey)
        self.assertEqual(html.count('class="bfs-box"'), 2)
        order = [
            html.index(self.q_sign.title),
            html.index("Name and title"),
            html.index(witness.title),
            html.index("Witness name"),
        ]
        self.assertEqual(order, sorted(order))

    def test_rows_out_of_step_get_no_name_field(self):
        """Should bf_survey_export ever change its rows, no box gets the name
        field of another question."""
        self._witness()
        original = ExportSurvey._bf_questions_rows

        def swap_signatures(rows):
            i, j = (n for n, r in enumerate(rows) if r.get("qtype") == "bf_signature")
            rows[i], rows[j] = rows[j], rows[i]
            return rows

        def retype_signature(rows):
            for row in rows:
                if row.get("qtype") == "bf_signature":
                    row["qtype"] = "char_box"
            return rows

        def page_as_question(rows):
            rows[0]["section"] = False
            rows[0]["qtype"] = False
            return rows

        for change in (swap_signatures, retype_signature, page_as_question):
            with self.subTest(change=change.__name__), patch.object(
                ExportSurvey,
                "_bf_questions_rows",
                lambda survey, change=change: change(original(survey)),
            ):
                rows = self.survey._bf_questions_rows()
                self.assertEqual(len(rows), len(self.survey.question_and_page_ids))
                self.assertFalse([r for r in rows if "bf_sign_name" in r])

    # ------------------------------------------------------------------
    # Language, the PDF itself
    # ------------------------------------------------------------------

    def test_in_the_language_of_the_person_who_prints(self):
        lang = self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(
            ["bf_survey_export", "bf_survey_export_sign"], [lang.code]
        )
        response = self._response()
        response._save_lines(self.q_text, "Acme Tools and Dies")
        Report = self.env["ir.actions.report"].with_context(lang=lang.code)
        html = Report._render_qweb_html(ANSWERS, response.ids)[0].decode()
        self.assertIn("Signé le", html)
        self.assertIn("ne sont pas celles qui ont été signées", html)
        self.assertNotIn("Signed on", html)

    def test_real_pdf_carries_the_image(self):
        """One more image in the PDF of a signed response than in the PDF of
        the same response unsigned (the band may carry a logo)."""
        Report = self.env["ir.actions.report"].with_context(force_report_rendering=True)

        def images(response):
            pdf, kind = Report._render_qweb_pdf(ANSWERS, response.ids)
            self.assertEqual(kind, "pdf")
            return len(re.findall(rb"/Subtype\s*/Image", pdf))

        self.assertGreater(images(self._response()), images(self._response(sign=False)))
        pdf, kind = Report._render_qweb_pdf(QUESTIONS, self.survey.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
