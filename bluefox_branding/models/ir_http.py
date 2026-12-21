"""Publish the installable-app choice to the web client.

Which applications may be installed as their own PWA is a tenant decision, not a
code one: see ``models/pwa_app.py``. The menu entry is decided in the browser, so
the result rides along in the session info rather than costing a round trip
every time the user menu opens.

``scoped_app_restricted`` false means every application, which is what a fresh
tenant gets. True with an empty ``scoped_app_menus`` (the allowed tiles' root
menu ids) means none: the two keys cannot be folded into one list, an empty list
would read as "all".
"""

from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        info = super().session_info()
        allowed = self.env["bluefox_branding.pwa_app"]._allowed_menu_ids(self.env.user)
        info["scoped_app_restricted"] = allowed is not None
        info["scoped_app_menus"] = sorted(allowed or ())
        return info
