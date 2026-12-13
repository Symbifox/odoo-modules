from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfDocumentProtectionType(models.Model):
    _inherit = "bf.document.protection.type"

    timelines = fields.Boolean(
        string="Timelines",
        copy=False,
        help="Protects the PDF of a protected mandate's timeline (the Gantt "
        "of a project, or of a standalone plan referencing it): download, "
        "attachment, portal. Without such a type, the default type protects "
        "it.",
    )

    @api.constrains("timelines", "active")
    def _check_one_timelines_type(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("timelines", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect timelines.")
            )

    @api.model
    def _for_timelines(self):
        """The active type of timeline PDFs: the one marked for them, else
        the default type. Empty when none is left (the caller refuses rather
        than hand out in clear).

        🔴 active_test is forced: an archived type is never used."""
        types = self.with_context(active_test=True)
        return types.search([("timelines", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )
