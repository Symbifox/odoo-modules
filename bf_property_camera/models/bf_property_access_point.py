from odoo import _, models, fields


class BfPropertyAccessPoint(models.Model):
    _inherit = "bf.property.access.point"

    camera_ids = fields.One2many("bf.property.camera", "access_point_id", string="Caméras")
    camera_count = fields.Integer(compute="_compute_camera_count", string="Nombre de caméras")

    def _compute_camera_count(self):
        data = self.env["bf.property.camera"]._read_group(
            [("access_point_id", "in", self.ids)], ["access_point_id"], ["__count"])
        counts = {point.id: n for point, n in data}
        for point in self:
            point.camera_count = counts.get(point.id, 0)

    def action_view_cameras(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Caméras : %s") % self.display_name,
            "res_model": "bf.property.camera",
            "view_mode": "list,form",
            "domain": [("access_point_id", "=", self.id)],
            "context": {"default_access_point_id": self.id,
                        "default_building_id": self.building_id.id},
        }
