from odoo import fields, models

from ..models.selection import REWRITE_SELECTION


class MailComposeMessage(models.TransientModel):
    _inherit = "mail.compose.message"

    bf_link_rewrite = fields.Selection(
        REWRITE_SELECTION, string="Links", default="default", required=True,
        help="Track links: the links of this email become tracked short links (/r/...), "
             "whose destination can be changed after sending. Default follows the "
             "recipient, the project, then the general setting.")

    def _prepare_mail_values_static(self):
        values = super()._prepare_mail_values_static()
        if self.bf_link_rewrite != "default":
            # A mail.message field: message_post stores it on the message (comment
            # mode), mail.mail stores it through its parent message (mass mode).
            values["bf_link_rewrite"] = self.bf_link_rewrite
        return values
