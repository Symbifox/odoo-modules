from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Choices already taken off their question (by hand, before 1.2.0) and
    still answered: note the survey they came from, which the officers'
    record rule reads."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Answer = env["survey.question.answer"]
    loose = Answer.search([("question_id", "=", False), ("matrix_question_id", "=", False),
                           ("bf_detached_survey_id", "=", False)])
    lines = env["survey.user_input.line"].search(
        ["|", ("suggested_answer_id", "in", loose.ids), ("matrix_row_id", "in", loose.ids)])
    for answer in loose:
        surveys = lines.filtered(
            lambda l, a=answer: a in (l.suggested_answer_id | l.matrix_row_id)).survey_id
        if len(surveys) == 1:
            answer.bf_detached_survey_id = surveys
