import logging

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.bf_process.controllers.portail import CarteAtelier

_logger = logging.getLogger(__name__)


def protect_served_file(response, res_id):
    """``response`` (a file a route served for the resource ``res_id``, the
    route having checked its token) with its bytes protected by the mandate
    of the resource's map; a refusal when they cannot be. A redirection, a
    refusal or a page passes as it is.

    Shared by the workshop QR route (here) and the client portal route
    (bf_document_protection_process_portal)."""
    if getattr(response, "status_code", None) != 200:
        return response
    resource = (
        request.env["bf.process.node.resource"].sudo().browse(int(res_id)).exists()
    )
    if not resource:
        return response
    # The file the route served: the resource's own only when it is admitted
    # (``_piece_publique``), otherwise the body rendered in its place.
    piece = resource._piece_publique()
    if piece:
        name, mimetype = piece.name or "", piece.mimetype or ""
    else:
        # The body of a procedure, rendered by the report engine.
        mimetype = response.mimetype or ""
        name = "document.pdf" if mimetype == "application/pdf" else ""
    content = response.get_data()
    try:
        # Read as superuser, watermarked in the name of whoever asks.
        locked = resource._bf_doc_served(content, name=name, mimetype=mimetype)
    except UserError as error:
        _logger.warning("Process map resource %s not served: %s", resource.id, error)
        return request.make_response(
            str(error.args[0] if error.args else error),
            headers=[("Content-Type", "text/plain; charset=utf-8")],
            status=403,
        )
    if locked is not content:
        response.set_data(locked)
    return response


class CarteAtelierProtegee(CarteAtelier):
    @http.route()
    def fichier_ressource(self, node_id, res_id, access_token=None, **kw):
        response = super().fichier_ressource(
            node_id, res_id, access_token=access_token, **kw
        )
        return protect_served_file(response, res_id)
