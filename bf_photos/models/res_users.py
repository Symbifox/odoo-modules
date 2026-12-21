from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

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
    # 18.0.15.0.0: the theme one's shared pages wear unless given another
    bf_photo_page_theme_id = fields.Many2one(
        "bf.photo.page.theme", string="Photos: my page theme", ondelete="set null", copy=False,
        domain="['|', ('user_id', '=', id), ('is_global', '=', True)]", groups="bf_photos.group_photo_pages",
        help="The theme of your shared pages that are not given another: one of yours or a global "
             "one. Empty: each page keeps its look's own style.")

    def write(self, vals):
        res = super().write(vals)
        if "bf_photo_page_theme_id" in vals:
            # another default theme: a background photo no longer asked for loses its large copy
            self.env["bf.photo.page"].sudo().search([("user_id", "in", self.ids)])._drop_other_covers()
        return res

    @api.constrains("bf_photo_page_theme_id")
    def _check_photo_page_theme(self):
        for user in self:
            theme = user.bf_photo_page_theme_id.sudo()
            if theme and not theme.is_global and theme.user_id != user:
                raise ValidationError(_("Your default theme is one of your own themes, or a global one."))

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + list(STEP_FIELDS.values()) + ["bf_photo_page_theme_id"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + list(STEP_FIELDS.values()) + ["bf_photo_page_theme_id"]
