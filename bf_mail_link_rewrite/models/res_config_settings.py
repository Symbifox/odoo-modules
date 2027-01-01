from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_mail_link_rewrite_enabled = fields.Boolean(
        string="Track links in outgoing emails",
        config_parameter="bf_mail_link_rewrite.enabled",
        help="Replace the links of outgoing emails by tracked short links (/r/...), so their "
             "destination can be changed after sending. Projects, contacts and messages can "
             "override this.")
