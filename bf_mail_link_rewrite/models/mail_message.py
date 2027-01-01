from odoo import fields, models

from .selection import REWRITE_SELECTION


class MailMessage(models.Model):
    _inherit = "mail.message"

    # No default on purpose: a default makes the install run an UPDATE on every row
    # of mail_message (minutes on a large database, the table locked
    # meanwhile). Empty means "default", like the "default" value.
    bf_link_rewrite = fields.Selection(
        REWRITE_SELECTION, string="Links",
        help="Choice made when writing this message: it takes precedence over the "
             "recipient, the project and the general setting.")
