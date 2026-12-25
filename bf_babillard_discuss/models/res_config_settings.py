from odoo import fields, models

from .babillard_post import PARAM_ACTIF, PARAM_CANAL


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_babillard_discuss_actif = fields.Boolean(
        "Announce noticeboard posts in Discuss", config_parameter=PARAM_ACTIF,
    )
    bf_babillard_discuss_channel_id = fields.Many2one(
        "discuss.channel", "Noticeboard announcements channel",
        config_parameter=PARAM_CANAL, domain=[("channel_type", "=", "channel")],
        help="Empty: #general. A post is announced in a channel only if everyone who can "
             "read the channel is in the post's audience.",
    )
