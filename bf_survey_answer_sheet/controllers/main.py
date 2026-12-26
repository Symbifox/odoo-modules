import base64

from werkzeug.exceptions import NotFound

from odoo import http
from odoo.exceptions import AccessError, MissingError
from odoo.http import content_disposition, request

from odoo.addons.survey.controllers.main import Survey


class SurveyAnswerSheet(Survey):
    """The results page of a survey that files answer sheets.

    Its Print button hands the page to the browser, and a browser cannot
    encrypt what it prints: on such a survey it printed, in clear, the answers
    of every company on the page, and what left was not the protected sheet.
    Here, a page
    narrowed to one completed participation gives that participation's sheet,
    the very file that was filed; a page that shows more than one warns before
    it prints.
    """

    @http.route()
    def survey_report(self, survey, answer_token=None, **post):
        response = super().survey_report(survey, answer_token=answer_token, **post)
        # `sudo`: who files the sheets is a setting, readable by Settings only,
        # and a Surveys user on this page must still be warned.
        if not survey.sudo().bf_sheet_enabled or not getattr(response, "qcontext", None):
            return response
        response.qcontext.update({
            "bf_sheet_protected": True,
            "bf_sheet_input": self._bf_sheet_single_input(survey, post),
        })
        return response

    def _bf_sheet_single_input(self, survey, post):
        """The one completed participation the page shows, or nothing.

        Read from the same lines the page itself draws its figures from, so
        that "one participation" means what the reader sees: the filters, the
        finished-only switch and the test entries left out.
        """
        user_input_lines, _filters = self._extract_filters_data(survey, post)
        user_inputs = user_input_lines.user_input_id
        if len(user_inputs) != 1 or user_inputs.state != "done" or user_inputs.test_entry:
            return False
        return user_inputs

    @http.route("/survey/answer_sheet/<int:user_input_id>", type="http", auth="user")
    def bf_survey_answer_sheet(self, user_input_id, **kwargs):
        """The sheet of one participation, encrypted, for whoever may read it.

        The filed copy when there is one, byte for byte: the reader finds the
        same file in Odoo, in the client's folder and in the downloads. While
        the courier has not filed it yet - or gave up - the sheet is rendered
        and encrypted here, the same way, and filed nowhere.
        """
        user_input = request.env["survey.user_input"].browse(user_input_id)
        # One answer for "does not exist" and "not yours": a 403 against a 404
        # would tell anybody logged in which participations exist.
        try:
            user_input.check_access("read")
        except (AccessError, MissingError):
            raise NotFound() from None
        user_input = user_input.sudo().exists()
        if not user_input:
            raise NotFound()
        if (not user_input.survey_id.bf_sheet_enabled or user_input.test_entry
                or user_input.state != "done"):
            raise NotFound()

        sheet = user_input.bf_sheet_attachment_id
        # `datas` is empty when the filestore lost the file: render it again
        # rather than fail.
        if sheet and sheet.datas:
            content, filename = base64.b64decode(sheet.datas), sheet.name
        else:
            password = user_input.survey_id._bf_sheet_get_password()
            content = user_input._bf_sheet_encrypt(user_input._bf_sheet_render(), password)
            filename = user_input._bf_sheet_filename()
        return request.make_response(content, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Length", len(content)),
            ("Content-Disposition", content_disposition(filename)),
            # Somebody's answers: no shared cache keeps a copy.
            ("Cache-Control", "no-store"),
        ])
