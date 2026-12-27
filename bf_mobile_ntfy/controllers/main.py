# -*- coding: utf-8 -*-
"""Route mobile : le compte ntfy de l'appareil.

Appelée par Symbifox Mobile quand elle devient son propre distributeur
UnifiedPush, organisation par organisation. Elle rend de quoi écouter (serveur,
sujet, usager, mot de passe) et l'adresse à inscrire ensuite par
``register_push``, comme le ferait un distributeur externe.
"""
import logging

from odoo import http

from odoo.addons.bf_sms_archive.controllers.mobile_api import BASE, _authed, _json

from ..models.mobile_device import ProvisionerError

_logger = logging.getLogger(__name__)


class BfMobileNtfy(http.Controller):

    @http.route(f"{BASE}/ntfy_account", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def ntfy_account(self, device, **kw):
        if device._bf_ntfy_trop_tot():
            return _json({"error": "too_soon"}, 429)
        try:
            compte = device._bf_ntfy_provision()
        except ProvisionerError as e:
            _logger.warning("ntfy : compte de l'appareil %s refusé (%s)", device.id, e)
            return _json({"error": "provisioner_unavailable"}, 502)
        if compte is None:
            # Locataire sans intermédiaire : l'appli garde le distributeur
            # externe seulement, comme avant.
            return _json({"error": "not_configured"}, 503)
        reponse = _json(compte)
        # Le mot de passe n'existe que dans cette réponse : aucun cache ne la garde.
        reponse.headers["Cache-Control"] = "no-store"
        return reponse
