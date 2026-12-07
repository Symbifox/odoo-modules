"""Re-word the receivables opt-in, now that it gates a digest SECTION.

The field itself stays in bf_invoice_followup — only its label and help change
here, so uninstalling the bridge restores the original wording along with the
standalone email it describes.
"""
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_followup_digest = fields.Boolean(
        string="See overdue receivables in the daily digest",
        help="When ticked, the overdue invoices section appears in your daily "
             "digest, on days when invoices are overdue and unpaid. No separate "
             "email is sent.",
    )
