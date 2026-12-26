import io
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

SHEET_PASSWORD = "Sheet-Password-Essai"


@tagged("post_install", "-at_install")
class TestResultsPage(HttpCase):
    """The Print button of the results page hands the page to the
    browser, which cannot encrypt what it prints. Nothing here assumes a thing
    about the database it runs on."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        config = cls.env["nextcloud.document.config"].create({
            "name": "Nextcloud of the test",
            "nextcloud_base_url": "https://cloud.example.invalid",
            "nextcloud_user": "service",
            "webdav_path": "/remote.php/dav/files/service",
        })
        cls.survey = cls.env["survey.survey"].create({
            "title": "Diagnostic",
            "access_mode": "public",
            "bf_sheet_enabled": True,
            "bf_sheet_config_id": config.id,
            "bf_sheet_root": "/Programme",
            "bf_sheet_folders": "02 Questionnaire",
            "bf_sheet_password": SHEET_PASSWORD,
            "question_and_page_ids": [
                (0, 0, {"title": "Section one", "is_page": True, "sequence": 1}),
                (0, 0, {"title": "Company name", "question_type": "char_box",
                        "save_as_nickname": True, "sequence": 2}),
                (0, 0, {"title": "In your words", "question_type": "text_box", "sequence": 3}),
            ],
        })
        cls.q_company, cls.q_words = cls.survey.question_and_page_ids.filtered(
            lambda q: not q.is_page)
        cls.kestrel = cls._answer("Kestrel inc.")
        cls.osprey = cls._answer("Osprey ltée")
        cls.manager = cls.env["res.users"].create({
            "name": "Survey manager of the test", "login": "bf-sheet-manager",
            "password": "bf-sheet-manager-pw",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("survey.group_survey_manager").id])]})
        cls.stranger = cls.env["res.users"].create({
            "name": "Employee without surveys", "login": "bf-sheet-stranger",
            "password": "bf-sheet-stranger-pw",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])]})

    def setUp(self):
        super().setUp()
        # The render itself is proven by the other test classes. Under an HTTP
        # test, wkhtmltopdf asks this very server for the report's assets while
        # the request that renders holds the test cursor: it waits forever, and
        # a test that should fail would hang instead.
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        page = canvas.Canvas(buf)
        page.drawString(72, 720, "Osprey answered")
        page.showPage()
        page.save()
        self.fake_pdf = buf.getvalue()
        self.rendered = []

        def fake_render(user_input):
            self.rendered.append(user_input.id)
            return self.fake_pdf

        patcher = patch.object(type(self.env["survey.user_input"]), "_bf_sheet_render", fake_render)
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def _answer(cls, company, done=True, survey=None, **values):
        user_input = cls.env["survey.user_input"].create(dict(
            {"survey_id": (survey or cls.survey).id}, **values))
        user_input._save_lines(cls.q_company if not survey else survey.question_ids[0], company)
        if done:
            user_input._mark_done()
        else:
            user_input.state = "in_progress"
        return user_input

    def _company_filter(self, user_input):
        line = user_input.user_input_line_ids.filtered(lambda l: l.question_id == self.q_company)
        return f"?filters=L,0,{line.id}"

    def _page(self, survey=None, query=""):
        self.authenticate("bf-sheet-manager", "bf-sheet-manager-pw")
        response = self.url_open(f"/survey/results/{(survey or self.survey).id}{query}")
        self.assertEqual(response.status_code, 200)
        return response.text

    # ------------------------------------------------------------------ #
    # The page
    # ------------------------------------------------------------------ #
    def test_a_page_of_several_participations_warns_before_it_prints(self):
        page = self._page()
        self.assertIn('id="o_bf_sheet_print_warning"', page)
        # The words are translated (the page speaks the website's language):
        # the warning is found by what it is, an alert inside the collapse.
        warning = page[page.index('id="o_bf_sheet_print_warning"'):]
        self.assertIn('role="alert"', warning[:400])
        self.assertNotIn("o_bf_sheet_download", page)
        # The only button that still calls the browser's print is the one
        # inside the warning.
        self.assertEqual(page.count("o_survey_results_print"), 1)
        self.assertIn("o_survey_results_print", warning)

    def test_a_page_narrowed_to_one_participation_gives_its_sheet(self):
        page = self._page(query=self._company_filter(self.kestrel))
        self.assertIn(f'href="/survey/answer_sheet/{self.kestrel.id}"', page)
        self.assertNotIn(f"/survey/answer_sheet/{self.osprey.id}", page)
        self.assertNotIn("o_bf_sheet_print_warning", page)
        self.assertNotIn("o_survey_results_print", page,
                         "no button prints this participation in clear")

    def test_one_participation_still_being_answered_is_not_a_sheet(self):
        ongoing = self._answer("Merlin SENC", done=False)
        page = self._page(query=self._company_filter(ongoing))
        self.assertNotIn("/survey/answer_sheet/", page)
        self.assertIn('id="o_bf_sheet_print_warning"', page)

    def test_a_survey_that_files_nothing_prints_as_odoo_does(self):
        self.survey.bf_sheet_enabled = False
        page = self._page(query=self._company_filter(self.kestrel))
        self.assertEqual(page.count("o_survey_results_print"), 1)
        self.assertNotIn("o_bf_sheet_print_warning", page)
        self.assertNotIn("/survey/answer_sheet/", page)

    # ------------------------------------------------------------------ #
    # The sheet
    # ------------------------------------------------------------------ #
    def test_the_filed_sheet_is_served_byte_for_byte(self):
        filed = b"%PDF-1.7 the copy that was filed"
        self.kestrel._bf_sheet_attach(filed, "2026_12_07_Kestrel inc. - Results.pdf")
        self.authenticate("bf-sheet-manager", "bf-sheet-manager-pw")
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, filed)
        self.assertEqual(self.rendered, [], "the filed copy, not a new render")
        self.assertEqual(response.headers["Content-Type"], "application/pdf")
        self.assertIn("2026_12_07_Kestrel", response.headers["Content-Disposition"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_a_sheet_not_filed_yet_is_rendered_encrypted_and_filed_nowhere(self):
        from pyhanko.pdf_utils.reader import PdfFileReader

        self.assertFalse(self.osprey.bf_sheet_attachment_id)
        self.authenticate("bf-sheet-manager", "bf-sheet-manager-pw")
        response = self.url_open(f"/survey/answer_sheet/{self.osprey.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rendered, [self.osprey.id], "the sheet of THIS participation")
        self.assertTrue(response.content.startswith(b"%PDF"), response.content[:200])
        self.assertNotIn(b"Osprey answered", response.content, "never a sheet in clear")
        reader = PdfFileReader(io.BytesIO(response.content))
        self.assertTrue(reader.encrypted, "never a sheet in clear")
        self.assertEqual(reader.decrypt("not the password").status.name, "FAILED")
        reader = PdfFileReader(io.BytesIO(response.content))
        self.assertNotEqual(reader.decrypt(SHEET_PASSWORD).status.name, "FAILED")
        self.osprey.invalidate_recordset()
        self.assertFalse(self.osprey.bf_sheet_attachment_id, "a download files nothing")
        self.assertEqual(self.osprey.bf_sheet_state, "pending", "nor changes the courier's round")

    def test_who_cannot_read_the_participation_gets_nothing(self):
        self.kestrel._bf_sheet_attach(b"%PDF-1.7 filed", "sheet.pdf")
        self.authenticate("bf-sheet-stranger", "bf-sheet-stranger-pw")
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 404, "the same answer as a missing one")
        self.assertNotIn(b"filed", response.content)

    def test_a_surveys_user_reads_the_sheets_of_the_surveys_open_to_them(self):
        """The record rule of the Surveys group, not only its access rights:
        a survey restricted to other users keeps its sheets from them."""
        self.kestrel._bf_sheet_attach(b"%PDF-1.7 filed", "sheet.pdf")
        officer = self.env["res.users"].create({
            "name": "Surveys officer of the test", "login": "bf-sheet-officer",
            "password": "bf-sheet-officer-pw",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("survey.group_survey_user").id])]})
        self.authenticate("bf-sheet-officer", "bf-sheet-officer-pw")
        page = self.url_open(f"/survey/results/{self.survey.id}{self._company_filter(self.kestrel)}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(f'href="/survey/answer_sheet/{self.kestrel.id}"', page.text,
                      "the setting is read for them, though they cannot read it")
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"%PDF-1.7 filed")

        self.survey.restrict_user_ids = self.manager
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"filed", response.content)

    def test_a_filed_sheet_lost_from_the_filestore_is_rendered_again(self):
        self.kestrel._bf_sheet_attach(b"%PDF-1.7 filed", "sheet.pdf")
        self.kestrel.bf_sheet_attachment_id.sudo().write({"datas": False})
        self.authenticate("bf-sheet-manager", "bf-sheet-manager-pw")
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rendered, [self.kestrel.id])
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_an_anonymous_visitor_is_sent_to_the_login(self):
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}", allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        self.assertIn("/web/login", response.headers["Location"])

    def test_no_sheet_for_what_is_never_filed(self):
        self.authenticate("bf-sheet-manager", "bf-sheet-manager-pw")
        ongoing = self._answer("Merlin SENC", done=False)
        test_entry = self._answer("Harrier inc.", test_entry=True)
        missing = max(self.env["survey.user_input"].search([]).ids) + 1000
        for user_input_id in (ongoing.id, test_entry.id, missing):
            response = self.url_open(f"/survey/answer_sheet/{user_input_id}")
            self.assertEqual(response.status_code, 404, user_input_id)
        self.survey.bf_sheet_enabled = False
        response = self.url_open(f"/survey/answer_sheet/{self.kestrel.id}")
        self.assertEqual(response.status_code, 404, "a survey that files nothing has no sheet")
        self.assertEqual(self.rendered, [], "nothing was rendered for any of them")
