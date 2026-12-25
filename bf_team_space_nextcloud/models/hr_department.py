import posixpath

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.bf_document_nextcloud_sync.models.nextcloud_document_config import (
    _sanitize_nc_path,
    _validate_path_under_prefix,
)


class HrDepartment(models.Model):
    _inherit = "hr.department"

    bf_nc_dossier = fields.Char(
        "Nextcloud folder",
        help="Opened by the « Team folder » button of the department's team channel. "
             "A path under the root of the Nextcloud file browser, such as "
             "/Company/Teams/Workshop. Empty: no button.",
    )

    @api.constrains("bf_nc_dossier")
    def _check_bf_nc_dossier(self):
        """Le chemin doit tomber sous la racine du navigateur : le bouton n'ouvre
        rien de plus que ce que le navigateur autonome montre déjà, mais un chemin
        hors racine donnerait un bouton qui ne mène nulle part."""
        config = self.env["bf.nc.browser"]._browsable_config()
        for dep in self.filtered("bf_nc_dossier"):
            if not config:
                raise ValidationError(_(
                    "Set up the Nextcloud file browser before choosing a folder "
                    "for a department."
                ))
            racine = _sanitize_nc_path(config.browser_root_prefix.strip())
            if dep.bf_nc_dossier != dep.bf_nc_dossier.strip():
                raise ValidationError(_("The Nextcloud folder cannot start or end with a space."))
            chemin = _sanitize_nc_path(dep.bf_nc_dossier)
            _validate_path_under_prefix(chemin, racine)
            # Sous la racine, pas la racine elle-même : le panneau rouvrirait à sa
            # dernière place, et le bouton aurait l'air de ne rien faire.
            if posixpath.normpath(chemin) == posixpath.normpath(racine):
                raise ValidationError(_(
                    "Choose a folder under the root of the file browser, not the root itself."))
