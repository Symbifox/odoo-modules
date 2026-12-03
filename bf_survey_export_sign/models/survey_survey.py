from odoo import models


def _same_line(row, line):
    """Whether a row of bf_survey_export is the one made from ``line``."""
    if bool(row.get("section")) != bool(line.is_page):
        return False
    if row.get("title") != (line.title or ""):
        return False
    return line.is_page or row.get("qtype") == line.question_type


class SurveySurvey(models.Model):
    _inherit = "survey.survey"

    def _bf_questions_rows(self):
        """The rows of the blank questionnaire, with the label of the name
        field of each Signature question that asks for one."""
        rows = super()._bf_questions_rows()
        lines = self.question_and_page_ids
        # bf_survey_export makes one row per section or question, in order.
        # Should that ever change, the box is printed without its name field
        # rather than with the name field of another question.
        if len(rows) != len(lines) or not all(
            _same_line(row, line) for row, line in zip(rows, lines)
        ):
            return rows
        for row, line in zip(rows, lines):
            if line.question_type == "bf_signature" and line.bf_sign_ask_name:
                row["bf_sign_name"] = line._bf_sign_name_label()
        return rows
