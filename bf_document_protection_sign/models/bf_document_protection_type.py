from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfDocumentProtectionType(models.Model):
    _inherit = "bf.document.protection.type"

    signed_documents = fields.Boolean(
        string="Signed documents",
        copy=False,
        help="Protects the document an electronic signature request of a "
        "project or a task of a protected mandate produces, once signed. A "
        "signed document never gets a watermark. A request whose document is "
        "a report follows the type that lists the report instead. Without "
        "such a type, the default type protects them.",
    )

    @api.constrains("signed_documents", "active")
    def _check_one_signed_documents_type(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("signed_documents", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect signed documents.")
            )

    @api.model
    def _for_signed_documents(self):
        """The active type of the documents a signature request of a project
        or a task produces: the one marked for them, else the default type.
        Empty when none is left (the caller refuses rather than seal in
        clear).

        🔴 active_test is forced: an archived type is never used."""
        types = self.with_context(active_test=True)
        return types.search([("signed_documents", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )
