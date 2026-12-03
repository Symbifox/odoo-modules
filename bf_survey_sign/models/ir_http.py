from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _get_translation_frontend_modules_name(cls):
        # The pad's messages are shown on the public survey page. The frontend
        # only loads the translations of the modules listed here (survey and
        # bf_survey_upload list themselves the same way).
        return super()._get_translation_frontend_modules_name() + ["bf_survey_sign"]
