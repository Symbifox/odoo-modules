from odoo import http

from odoo.addons.bf_document_protection_process.controllers.portail import (
    protect_served_file,
)
from odoo.addons.bf_process_portal.controllers.portail import PortailCartographie


class PortailCartographieProtegee(PortailCartographie):
    """The client portal of process maps. The map itself (« PDF » button)
    comes from ``bf.process.exporter_pdf``, already locked by
    bf_document_protection_process; the files of the steps are served here."""

    @http.route()
    def portail_ressource(self, process_id, node_id, res_id, access_token=None, **kw):
        response = super().portail_ressource(
            process_id, node_id, res_id, access_token=access_token, **kw
        )
        return protect_served_file(response, res_id)
