# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class ResCompany(models.Model):
    """Charity identity carried onto every official donation receipt."""

    _inherit = "res.company"

    charity_registration_number = fields.Char(
        string="Registration number (CRA)",
        help="CRA charity registration number, BN/RR format, e.g. "
             "“123456789 RR 0001”.",
    )
    charity_signatory_name = fields.Char(string="Authorized signatory")
    charity_signatory_title = fields.Char(string="Signatory’s title")
    charity_signature = fields.Image(
        string="Signature", max_width=1024, max_height=512
    )
    receipt_place_of_issue = fields.Char(string="Place of issue")
    receipt_show_place_of_issue = fields.Boolean(
        string="Show the place of issue",
        default=False,
        help="The CRA’s 2024 modernization makes the place of issue optional.",
    )
    receipt_show_appraiser = fields.Boolean(
        string="Show the appraiser (gifts in kind)", default=True
    )
    charity_cra_url = fields.Char(
        string="CRA address (charities)",
        default="canada.ca/organismesdebienfaisance",
    )
