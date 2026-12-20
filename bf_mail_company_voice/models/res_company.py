from odoo import fields, models

SENDER_DISPLAY = [
    ("name", "Person's name"),
    ("name_via", "Person's name (via the company)"),
]


class ResCompany(models.Model):
    _inherit = "res.company"

    bf_sender_display = fields.Selection(
        SENDER_DISPLAY, string="Sender of relayed e-mails", default="name",
        required=True,
        help="How an e-mail the system relays for a person shows its sender. "
             "« Person's name (via the company) » adds the company that relays it, "
             "e.g. « Jane Doe (via Your Company) ». The address never changes.")
