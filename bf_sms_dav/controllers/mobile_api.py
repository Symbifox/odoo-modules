"""« Ajouter à un carnet » pour l'appli Android (API mobile de bf_sms_archive).

Ici et non dans ``bf_sms_archive/controllers/mobile_api.py`` : les deux routes
n'existent que là où les carnets existent (``bf_dav_server``) et où le nom d'un
fil les suit (ce pont). Chez un locataire sans eux, elles répondent 404, et
``/config`` ne porte pas ``config.add_to_book`` : l'appli cache le geste.
Mêmes jeton porteur, langue et forme d'erreur que les autres routes
(``_authed``) ; le POST est rejouable sans double effet (``_idempotent``).
"""

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.bf_sms_archive.controllers.mobile_api import (
    BASE,
    _authed,
    _body,
    _idempotent,
    _json,
)


class BfSmsDavMobileApi(http.Controller):

    @http.route(f"{BASE}/books", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def books(self, device, **kw):
        """Carnets où l'usager de l'appareil peut ajouter une carte."""
        return _json(request.env["sms.archive.thread"]._bf_sms_dav_books_payload())

    @http.route(f"{BASE}/thread/add_to_book", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def thread_add_to_book(self, device, **kw):
        """JSON : ``thread_id``, ``book_id``, ``name``, et ``client_uuid``
        facultatif (voir ``_idempotent``)."""
        data = _body()
        if not isinstance(data, dict):
            return _json({"error": "invalid_request"}, 400)
        return _idempotent("/thread/add_to_book", data.get("client_uuid"),
                           lambda: self._add_to_book(data))

    def _add_to_book(self, data):
        # Un corps qui n'est pas un objet JSON,
        # ou des valeurs du mauvais type, rendent 400 et jamais 500.
        if not isinstance(data, dict):
            return _json({"error": "invalid_request"}, 400)
        for cle in ("thread_id", "book_id"):
            valeur = data.get(cle)
            if valeur in (None, "", 0):
                return _json({"error": f"missing_{cle}"}, 400)
            # ``isdecimal`` et non ``isdigit`` : « ² » est un
            # chiffre pour ``isdigit``, mais ``int()`` le refuse (500).
            if isinstance(valeur, bool) or not isinstance(valeur, (int, str)) \
                    or not str(valeur).strip().isdecimal():
                return _json({"error": "invalid_request"}, 400)
        nom = data.get("name")
        if nom is not None and not isinstance(nom, str):
            return _json({"error": "invalid_request"}, 400)
        if not (nom or "").strip():
            return _json({"error": "missing_name"}, 400)
        try:
            res = request.env["sms.archive.thread"].messenger_add_to_book(
                int(data["thread_id"]), int(data["book_id"]), nom)
        except AccessError as exc:
            # Une seule réponse pour « n'existe pas » et « pas à vous » : ni le
            # fil ni le carnet d'un autre ne se devinent. (Une UserError, elle,
            # sort en 400 par ``_authed``.)
            return _json({"error": "not_found", "detail": str(exc)}, 404)
        return _json({"ok": True, **res})
