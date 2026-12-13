from odoo import models

from .nc_tools import put_guard


class NextcloudDocumentConfig(models.Model):
    _inherit = "nextcloud.document.config"

    def _webdav_put(self, path, content, content_type="application/octet-stream"):
        """The bytes a protection guard gives (see ``nc_tools.guarding_puts``),
        when one is set: a protected mandate's PDF leaves locked. A guard that
        raises sends nothing."""
        guard = put_guard()
        if guard is not None:
            content = guard(path, content, content_type)
        return super()._webdav_put(path, content, content_type)
