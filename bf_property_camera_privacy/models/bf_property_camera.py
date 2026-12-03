"""La conservation déclarée au registre doit être celle de chaque caméra (même
principe que bf_property_access_privacy). Le pont compare et le dit, sans
corriger : lequel des deux a raison est une décision de l'organisation."""
from odoo import _, api, fields, models


class BfPropertyCamera(models.Model):
    _inherit = "bf.property.camera"

    retention_declared = fields.Integer(
        string="Durée déclarée au registre",
        compute="_compute_retention_declared",
        help="Ce que la politique de conservation de la vidéosurveillance "
             "annonce au registre des activités de traitement.",
    )
    retention_warning = fields.Char(
        string="Écart de conservation", compute="_compute_retention_declared")

    def _video_retention_policy(self):
        """La politique qui vaut pour cette caméra : active, de sa société
        d'abord, sinon commune (sans société)."""
        self.ensure_one()
        purpose = self.env.ref(
            "bf_property_camera_privacy.purpose_property_video_surveillance",
            raise_if_not_found=False)
        if not purpose:
            return self.env["privacy.retention.policy"]
        policies = self.env["privacy.retention.policy"].sudo().search([
            ("purpose_id", "=", purpose.id), ("active", "=", True),
            ("company_id", "in", (self.company_id.id, False)),
        ])
        return (policies.filtered(lambda p: p.company_id == self.company_id)
                or policies.filtered(lambda p: not p.company_id))[:1]

    @api.depends("retention_days", "recording_mode", "company_id")
    def _compute_retention_declared(self):
        for cam in self:
            policy = cam._video_retention_policy()
            declared = policy.retention_days if policy else 0
            cam.retention_declared = declared
            if cam.recording_mode == "live_only":
                cam.retention_warning = ""
            elif not policy:
                cam.retention_warning = _(
                    "Aucune politique de conservation n'est déclarée pour la "
                    "vidéosurveillance.")
            elif not cam.retention_days:
                cam.retention_warning = _(
                    "Le registre des traitements annonce %(declared)d jours, et "
                    "aucune conservation n'est déclarée pour cette caméra.") % {
                        "declared": declared}
            elif cam.retention_days != declared:
                cam.retention_warning = _(
                    "Le registre des traitements annonce %(declared)d jours, cette "
                    "caméra garde ses images %(applied)d jours.") % {
                        "declared": declared, "applied": cam.retention_days}
            else:
                cam.retention_warning = ""
