from odoo import models


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def _get_message_create_valid_field_names(self):
        # message_post refuses any mail.message field outside this list: the choice
        # made in the composer reaches the message through it.
        return super()._get_message_create_valid_field_names() | {"bf_link_rewrite"}
