from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfDocumentProtectionType(models.Model):
    _inherit = "bf.document.protection.type"

    secure_transfers = fields.Boolean(
        string="Secure transfers",
        copy=False,
        help="Protects the PDFs of a secure transfer sent under a protected "
        "mandate. Without such a type, the default type protects them.",
    )

    @api.constrains("secure_transfers", "active")
    def _check_one_secure_transfers_type(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("secure_transfers", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect secure transfers.")
            )

    @api.model
    def _for_secure_transfers(self):
        """The active type of the PDFs of a secure transfer: the one marked
        for them, else the default type. Empty when none is left (the caller
        refuses rather than send in clear)."""
        types = self.with_context(active_test=True)
        return types.search([("secure_transfers", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )
