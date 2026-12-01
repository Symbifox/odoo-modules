from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    bf_desjardins_ofx_ref = fields.Char(
        string="Desjardins OFX identifier",
        copy=False,
        help="Account identifier written in the OFX files of Desjardins' new platform "
        "(e.g. 7351), which is not the card number. Learned the first time such a file "
        "is imported from this journal.",
    )
