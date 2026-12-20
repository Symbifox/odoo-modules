from odoo import fields, models

from .res_company import SENDER_DISPLAY


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_sender_display = fields.Selection(
        [("company", "As set by the company")] + SENDER_DISPLAY,
        string="Sender of relayed e-mails", default="company", required=True,
        help="How the e-mails you receive from the system show the person behind "
             "them. « As set by the company » follows the company's setting.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ["bf_sender_display"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ["bf_sender_display"]
