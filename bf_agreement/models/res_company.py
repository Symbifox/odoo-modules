from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    agreement_legal_name = fields.Char(
        string="Legal name in agreements",
        help="Name the firm signs its agreements under, e.g. « Example "
        "Consulting Services Inc. ». Empty: the company name.",
    )
    agreement_short_name = fields.Char(
        string="Short name in agreements",
        help="How the agreement names the firm after the parties "
        "(hereinafter « … »), the way the clauses do. Empty: the company name.",
    )
    agreement_signatory_id = fields.Many2one(
        "res.partner",
        string="Signs agreements",
        domain="['|', ('company_id', '=', False), ('company_id', '=', id)]",
        help="Person who signs the agreements for the firm. New agreements "
        "start with this signatory.",
    )
    agreement_jurisdiction = fields.Char(
        string="Judicial district",
        help="Judicial district of new agreements, e.g. « Montréal ». Empty: "
        "each agreement names it, and an agreement whose clauses cite it cannot "
        "be sent without it.",
    )
    agreement_signatory_function = fields.Char(
        string="Agreement signatory title",
        help="Title printed under the firm's signatory. Empty: the contact's "
        "job position.",
    )
