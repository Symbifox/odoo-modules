from . import models
from .models.survey_user_input import SEAL_KEY_PARAM, _ensure_seal_key


def post_init_hook(env):
    """The key of the fingerprints, made once."""
    _ensure_seal_key(env)


def uninstall_hook(env):
    """Take the signature images away with the module.

    Dropping a binary column leaves its attachments behind, in the database
    and the filestore, where nobody sees them any more: signatures are
    personal data, they must not outlive the module that showed them. The key
    of the fingerprints goes with them.
    """
    env["ir.attachment"].sudo().search([
        ("res_model", "=", "survey.user_input.line"),
        ("res_field", "=", "bf_signature_image"),
    ]).unlink()
    env["ir.config_parameter"].sudo().search([("key", "=", SEAL_KEY_PARAM)]).unlink()
    # The choices this module took off their question instead of deleting
    # them: without the module, the results page would break on them (KeyError
    # on rows no longer on the question) and survey officers could no longer
    # read them. Deleted as Odoo would have done: the answers' links are set
    # to null by the database. In SQL: the module's own unlink still keeps
    # them while it is loaded.
    env.cr.execute("""
        DELETE FROM survey_question_answer
         WHERE question_id IS NULL AND matrix_question_id IS NULL
           AND bf_detached_survey_id IS NOT NULL
    """)
    env["survey.question.answer"].invalidate_model()
    env["survey.user_input.line"].invalidate_model(["suggested_answer_id", "matrix_row_id"])
