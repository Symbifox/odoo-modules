from odoo import fields, models


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    bf_doc_portal_noted = fields.Boolean(
        string="Served unprotected on the portal (noted)",
        copy=False,
        help="Set once a note on the project or the task has named this file, "
        "served on the portal without protection (not a PDF, or a signed PDF).",
    )
