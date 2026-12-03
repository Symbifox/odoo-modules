"""Le délai du journal des caméras, déclaré contre appliqué (même principe que
la conservation des accès dans bf_property_access_privacy)."""
from odoo import _, api, fields, models


class BfPropertyOrganisation(models.Model):
    _inherit = "bf.property.organisation"

    camera_log_retention_declared = fields.Integer(
        string="Durée déclarée au registre (journal des caméras)",
        compute="_compute_camera_log_retention",
    )
    camera_log_retention_warning = fields.Char(
        string="Écart de conservation (journal des caméras)",
        compute="_compute_camera_log_retention",
    )

    def _camera_log_policy(self):
        self.ensure_one()
        purpose = self.env.ref(
            "bf_property_camera_privacy.purpose_property_video_accountability",
            raise_if_not_found=False)
        if not purpose:
            return self.env["privacy.retention.policy"]
        policies = self.env["privacy.retention.policy"].sudo().search([
            ("purpose_id", "=", purpose.id), ("active", "=", True),
            ("company_id", "in", (self.company_id.id, False)),
        ])
        return (policies.filtered(lambda p: p.company_id == self.company_id)
                or policies.filtered(lambda p: not p.company_id))[:1]

    @api.depends("camera_log_retention_days", "company_id")
    def _compute_camera_log_retention(self):
        for org in self:
            policy = org._camera_log_policy()
            declared = policy.retention_days if policy else 0
            org.camera_log_retention_declared = declared
            applied = org.camera_log_retention_days
            if not policy:
                org.camera_log_retention_warning = _(
                    "Aucune politique de conservation n'est déclarée pour le journal "
                    "des caméras.")
            elif not applied:
                org.camera_log_retention_warning = _(
                    "Le registre des traitements annonce %(declared)d jours, et cette "
                    "organisation ne purge pas le journal des caméras.") % {
                        "declared": declared}
            elif applied != declared:
                org.camera_log_retention_warning = _(
                    "Le registre des traitements annonce %(declared)d jours pour le "
                    "journal des caméras, cette organisation en applique "
                    "%(applied)d.") % {"declared": declared, "applied": applied}
            else:
                org.camera_log_retention_warning = ""
