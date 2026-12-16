from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_meeting_landing_enabled = fields.Boolean(
        string="Meeting landing page",
        config_parameter="bf_meeting_landing.enabled",
        help="Invitations and their .ics point to a branded page (Join, agenda, "
             "report) instead of the raw video-call room. Untick to send the "
             "room link again.",
    )
