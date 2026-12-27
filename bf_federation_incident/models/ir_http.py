from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        """Tell the web client who the IT provider is, so the error dialog can offer the ticket.

        Nothing is sent when no provider is designated: the dialog stays Odoo's.
        """
        info = super().session_info()
        user = self.env.user
        if info and user and user._is_internal():
            peer = self.env["federation.peer"].sudo()._incident_providers(
                self.env["federation.incident"]._incident_company())[:1]
            if peer:
                info["bf_federation_incident"] = {"provider": peer.name, "scope": peer.incident_scope}
        return info
