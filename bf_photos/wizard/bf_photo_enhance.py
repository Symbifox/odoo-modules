from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.bf_photo_contribution import ENHANCE_SETTINGS, RETOUCHABLE_STATES


class BfPhotoEnhance(models.TransientModel):
    _name = "bf.photo.enhance"
    _description = "Enhance photos (retouch setting)"

    contribution_ids = fields.Many2many("bf.photo.contribution", string="Photos")
    setting = fields.Selection(ENHANCE_SETTINGS, required=True, default="minimal")

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if self.env.context.get("active_model") == "bf.photo.contribution":
            recs = self.env["bf.photo.contribution"].browse(self.env.context.get("active_ids") or [])
            vals["contribution_ids"] = [(6, 0, recs.exists().filtered(
                lambda r: r.state in RETOUCHABLE_STATES).ids)]
        return vals

    def action_confirm(self):
        self.ensure_one()
        if not self.contribution_ids:
            raise UserError(_("A photo that went to a platform is not retouched: the file there would no longer be "
                              "the one here."))
        self.contribution_ids.request_enhance(self.setting)
        return {"type": "ir.actions.act_window_close"}
