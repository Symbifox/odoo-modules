from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfDocumentProtectionType(models.Model):
    _inherit = "bf.document.protection.type"

    nextcloud_deposits = fields.Boolean(
        string="Nextcloud deposits",
        copy=False,
        help="Protects the PDFs Odoo deposits on Nextcloud for a protected "
        "mandate: registry export, file browser, new version of a project "
        "document. Without such a type, the default type protects them.",
    )

    @api.constrains("nextcloud_deposits", "active")
    def _check_one_nextcloud_deposits_type(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("nextcloud_deposits", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect Nextcloud deposits.")
            )

    @api.model
    def _for_nextcloud_deposits(self):
        """The active type of the PDFs deposited on Nextcloud: the one marked
        for them, else the default type. Empty when none is left (the caller
        deposits nothing rather than deposit in clear).

        🔴 active_test is forced: an archived type is never used."""
        types = self.with_context(active_test=True)
        return types.search([("nextcloud_deposits", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )
