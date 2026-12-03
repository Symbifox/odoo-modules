"""Ouvrir le flux ou consigner une extraction : un motif d'abord, une ligne au
journal ensuite, au nom de la personne connectée."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.bf_property_camera_log import LOG_KINDS, LOG_REASONS


class BfPropertyCameraOpen(models.TransientModel):
    _name = "bf.property.camera.open"
    _description = "Ouvrir le flux d'une caméra ou consigner une extraction"

    camera_id = fields.Many2one("bf.property.camera", string="Caméra", required=True,
                                readonly=True, ondelete="cascade")
    kind = fields.Selection(LOG_KINDS, string="Geste", required=True, readonly=True,
                            default="consultation")
    reason = fields.Selection(LOG_REASONS, string="Motif", required=True)
    reason_note = fields.Text(string="Précisions")
    request_id = fields.Many2one(
        "bf.property.camera.request", string="Demande d'accès",
        domain="[('camera_ids', 'in', camera_id), ('state', '=', 'received')]")
    period_from = fields.Datetime(string="Images du")
    period_to = fields.Datetime(string="Images au")
    recipient = fields.Char(string="Remises à")

    @api.model
    def _check_viewer(self, camera):
        """Seules les personnes nommées à la caméra ouvrent son flux ou
        consignent une extraction. Le groupe Gestionnaire n'y suffit pas : il
        peut se nommer, et ce geste-là se voit au chatter."""
        camera.check_access("read")
        if not camera.active:
            raise UserError(_("Cette caméra est archivée."))
        if self.env.user not in camera.sudo().viewer_ids:
            raise AccessError(_("Vous n'êtes pas parmi les personnes qui ont accès "
                                "aux images de %s.") % camera.display_name)

    @api.onchange("request_id")
    def _onchange_request_id(self):
        if self.request_id:
            self.reason = "access_request"
            self.period_from = self.request_id.period_from
            self.period_to = self.request_id.period_to

    def action_confirm(self):
        self.ensure_one()
        camera = self.camera_id
        self._check_viewer(camera)
        if self.request_id:
            self.request_id.check_access("read")
            if self.request_id.state != "received":
                raise UserError(_("Cette demande d'accès a déjà reçu sa réponse."))
        url = camera.sudo().stream_url
        if self.kind == "consultation" and not url:
            raise UserError(_("Cette caméra n'a pas de lien vers le flux."))
        self.env["bf.property.camera.log"].sudo().create({
            "camera_id": camera.id,
            "kind": self.kind,
            "reason": self.reason,
            "reason_note": self.reason_note,
            "request_id": self.request_id.id,
            "period_from": self.period_from,
            "period_to": self.period_to,
            "recipient": self.recipient,
        })
        if self.kind == "consultation":
            return {"type": "ir.actions.act_url", "url": url, "target": "new"}
        return {"type": "ir.actions.act_window_close"}
