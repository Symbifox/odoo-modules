"""API mobile de l'hébergement — ce qui va mal, et rien d'autre.

L'app affiche une bannière rouge et une notification permanente tant qu'un
service est à terre. La surface est donc volontairement minuscule : deux points
d'entrée, en LECTURE SEULE. Rien ici ne doit pouvoir redémarrer, acquitter ou
modifier quoi que ce soit — une bannière qui offrirait un bouton d'action depuis
un téléphone est le meilleur moyen de relancer une pile au mauvais moment.

⚠️ Le jeton d'appareil de l'app est reconnu SANS dépendre du module qui l'a
émis : les deux moitiés (`bf_sms_archive`, `bf_email_management`) sont
indépendantes par conception, et `hosting_management` ne doit dépendre ni de
l'une ni de l'autre. Même parade que `bf_speech` : on essaie les modèles
porteurs présents, dans l'ordre.

La collecte elle-même vit dans le modèle (`hosting.service.mobile_alerts`) :
elle y passe par les droits de l'appelant, et s'y laisse éprouver sans jeton.
"""

import json
import logging

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

BASE = "/bf_hosting/mobile/v1"

# Ordre d'essai des porteurs de jeton. Le premier modèle présent qui reconnaît
# le jeton gagne ; un jeton n'est jamais valide dans les deux à la fois.
_DEVICE_MODELS = ("sms.archive.mobile.device", "bf.email.mobile.device")

# Servi quand l'utilisateur n'a pas l'hébergement : une absence de capacité,
# pas une erreur. L'app cache la bannière et cesse d'interroger — un 403 la
# ferait au contraire réessayer et journaliser à chaque cycle.
_DISABLED = {"ok": True, "enabled": False, "severity": "none",
             "count": 0, "summary": "", "alerts": []}

# Les genres qu'un client peut demander. Filtré contre cette liste plutôt que
# passé tel quel : un genre inconnu ne doit pas silencieusement tout éteindre.
_KINDS = ("down", "slow", "storage", "backup", "maintenance")


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, default=str),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _device():
    header = request.httprequest.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else None
    if not token:
        return None
    for model in _DEVICE_MODELS:
        if model not in request.env:
            continue
        device = request.env[model].sudo()._resolve(token)
        # Un appareil valide dont l'USAGER est archivé garderait sinon sa
        # surface. Même garde que bf_calendar_mobile et bf_claude_chat.
        # Audit du 2026-09-08 (S-H1).
        if device and device.user_id.active and not device.user_id.share:
            return device
    return None


class BfHostingMobileApi(http.Controller):

    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        """Sonde de capacité : sans elle, l'app ne va jamais chercher d'alerte."""
        module = request.env["ir.module.module"].sudo().search(
            [("name", "=", "bf_hosting_mobile")], limit=1)
        return _json({
            "ok": True,
            "module": "bf_hosting_mobile",
            "api": 1,
            "version": module.installed_version or "",
        })

    @http.route(f"{BASE}/alerts", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def alerts(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        if "last_seen" in device._fields:
            device.sudo().write({"last_seen": fields.Datetime.now()})
        request.update_env(user=device.user_id.id)

        if not request.env.user.has_group("hosting_management.group_hosting_user"):
            return _json(_DISABLED)
        # `kinds=down,storage` restreint la collecte ; absent = tout, ce qui
        # garde les versions d'app antérieures inchangées.
        raw = (kw.get("kinds") or "").strip()
        kinds = [k for k in raw.split(",") if k in _KINDS] or None
        try:
            return _json(request.env["hosting.service"].mobile_alerts(kinds=kinds))
        except AccessError:
            return _json(_DISABLED)
        except UserError as exc:
            return _json({"error": str(exc)}, 400)
        except Exception:  # noqa: BLE001
            _logger.exception("API hébergement mobile : erreur inattendue")
            return _json({"error": "server_error"}, 500)
