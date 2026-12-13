from odoo import api, fields, models
from odoo.exceptions import ValidationError


class BfDocumentProtectionType(models.Model):
    _inherit = "bf.document.protection.type"

    process_maps = fields.Boolean(
        string="Process maps",
        copy=False,
        help="Protects the PDFs of a protected mandate's process maps: the "
        "map, one level, the workshop print, the delta view, the deliverable, "
        "and the files of its steps on the QR pages. Without such a type, the "
        "default type protects them.",
    )

    @api.constrains("process_maps", "active")
    def _check_one_process_maps_type(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("process_maps", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect process maps.")
            )

    @api.model
    def _for_process_maps(self):
        """The active type of the process map PDFs: the one marked for them,
        else the default type. Empty when none is left (the caller refuses
        rather than hand out in clear).

        🔴 active_test is forced: an archived type is never used."""
        types = self.with_context(active_test=True)
        return types.search([("process_maps", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )
