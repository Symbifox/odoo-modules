from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The lines of a response signed and submitted: what deleting a choice or a
# question would change under its signature. Sealed or not: a response
# submitted unsealed says "signed" too.
SIGNED_RESPONSE_LINES = [
    ("user_input_id.state", "=", "done"),
    ("user_input_id.user_input_line_ids.answer_type", "=", "bf_signature"),
]


class SurveyQuestionAnswer(models.Model):
    _inherit = "survey.question.answer"

    # Set when the choice is taken off its question (unlink below): the record
    # rule of survey officers reads the survey through the question, which a
    # choice taken off no longer has. Without it, an officer could not open a
    # signed response that answered with such a choice.
    bf_detached_survey_id = fields.Many2one(
        "survey.survey",
        string="Survey (taken off the questionnaire)",
        ondelete="cascade",
        readonly=True,
        index="btree_not_null",
        copy=False,
    )

    def _bf_used_by_signed_responses(self):
        """Those of these choices or matrix rows that a response signed and
        submitted answered with."""
        if not self.ids:
            return self.browse()
        lines = self.env["survey.user_input.line"].sudo().search_fetch([
            "|", ("suggested_answer_id", "in", self.ids), ("matrix_row_id", "in", self.ids),
        ] + SIGNED_RESPONSE_LINES, ["suggested_answer_id", "matrix_row_id"])
        used = set((lines.suggested_answer_id | lines.matrix_row_id).ids)
        return self.filtered(lambda a: a.id in used)

    def unlink(self):
        """A choice or a matrix row that a signed response answered with is
        taken off its question instead of deleted.

        Deleting it would empty the answer under the signature (the line's
        link is set to null by the database): the response would read as
        changed after signing, and the answer given would be lost. Taken off
        its question, the choice is no longer asked, and the signed answer
        keeps it. Only someone allowed to delete it can take it off.
        """
        kept = self._bf_used_by_signed_responses()
        # Already taken off (deleted again from the list of suggested values):
        # nothing left to do, and its survey must stay noted.
        to_detach = kept.filtered(lambda a: a.question_id or a.matrix_question_id)
        if to_detach:
            to_detach.check_access("unlink")
            questions = (to_detach.question_id | to_detach.matrix_question_id).sudo()
            kept_sudo = to_detach.sudo()
            # What a deletion does to the questionnaire itself: a question
            # shown on this choice no longer depends on it (otherwise nobody
            # could ever see it again, and copying the survey would fail).
            triggered = self.env["survey.question"].sudo().search(
                [("triggering_answer_ids", "in", to_detach.ids)])
            for question in triggered:
                question.triggering_answer_ids -= kept_sudo
            for answer in kept_sudo:
                answer.write({
                    "bf_detached_survey_id": (answer.question_id | answer.matrix_question_id).survey_id.id,
                    "question_id": False,
                    "matrix_question_id": False,
                })
            # The constraints of the questions on their choices (one row per
            # column...), as a deletion would have run them.
            questions._validate_fields(["suggested_answer_ids", "matrix_row_ids"])
        return super(SurveyQuestionAnswer, self - kept).unlink()

    def write(self, vals):
        # A choice a signed response answered with, moved to another
        # question, would change what was signed (and deleting that question
        # would then delete the answer). Taking it off is unlink's to do: it
        # checks the right to delete, notes the survey and clears the
        # triggers, which emptying the question here would skip.
        if not self.env.su and ("question_id" in vals or "matrix_question_id" in vals):
            used = self._bf_used_by_signed_responses()
            for fname in ("question_id", "matrix_question_id"):
                if vals.get(fname) and any(a[fname].id != vals[fname] for a in used):
                    raise UserError(_(
                        "A choice answered in a response signed and submitted "
                        "cannot be moved to another question."))
            for answer in used.filtered(lambda a: a.question_id or a.matrix_question_id):
                question = vals.get("question_id", answer.question_id.id)
                matrix = vals.get("matrix_question_id", answer.matrix_question_id.id)
                if not question and not matrix:
                    raise UserError(_(
                        "A choice answered in a response signed and submitted is "
                        "taken off its question by deleting it from the questionnaire."))
        return super().write(vals)

    @api.constrains("question_id", "matrix_question_id")
    def _check_question_not_empty(self):
        # A choice taken off its question (above) belongs to none: allowed
        # while a signed response answered with it, and only then.
        detached = self.filtered(lambda a: not a.question_id and not a.matrix_question_id)
        allowed = detached._bf_used_by_signed_responses()
        return super(SurveyQuestionAnswer, self - allowed)._check_question_not_empty()
