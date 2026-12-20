from odoo import fields, models

from .bf_photo_contribution import STEP_FIELDS


class ResUsers(models.Model):
    """18.0.14.0.0: the steps of the photo pipeline each person uses.

    To consider, Set aside and Published are always there. Each of the other steps can be left
    out, by its own person only (Preferences, or Steps… in the mosaic): the screens then skip it
    and hide it, and the moves forward and back go past it. Leaving a step out moves no photo.
    Every step is used by default: nothing changes for a person who never opens the setting.
    """
    _inherit = "res.users"

    bf_photo_step_kept = fields.Boolean(
        string="Kept", default=True,
        help="Photos kept wait here for their retouch. Without it, Keep sends a photo to the next "
             "step you use. 🪄 and Adjust still go through Kept while the retouch works.")
    bf_photo_step_prepared = fields.Boolean(
        string="Ready to upload", default=True,
        help="Photos whose file is ready to send. Without it, the step you use before Sent is "
             "the one a photo is sent from.")
    bf_photo_step_submitted = fields.Boolean(
        string="Sent · in review", default=True,
        help="Photos sent, waiting for the platform's answer. Without it, Mark as sent marks "
             "them Published, dated today.")
    bf_photo_step_declined = fields.Boolean(
        string="Declined and withdrawn", default=True,
        help="Photos the platform declined, and photos you withdrew.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + list(STEP_FIELDS.values())

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + list(STEP_FIELDS.values())
