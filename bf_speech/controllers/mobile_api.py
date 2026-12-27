"""API mobile de la dictée.

⚠️ L'authentification accepte le jeton d'appareil de **l'une ou l'autre** moitié
de l'app (messages ou courriel). Les deux modules sont indépendants par
conception — chacun doit rester publiable seul — donc ce module ne peut dépendre
ni de l'un ni de l'autre : il reconnaît celui qui est installé, au moment de la
requête. Un téléphone connecté à n'importe laquelle des deux a la dictée.
"""

import json
import logging

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

BASE = "/bf_speech/mobile/v1"

# Ordre d'essai des porteurs de jeton. Le premier modèle présent qui reconnaît le
# jeton gagne ; un jeton n'est jamais valide dans les deux à la fois.
_DEVICE_MODELS = ("sms.archive.mobile.device", "bf.email.mobile.device")

# Ce qu'un téléphone Android produit avec MediaRecorder, plus les formats qu'un
# autre client raisonnable pourrait envoyer. Le service ASR passe de toute façon
# par ffmpeg ; cette liste n'est là que pour refuser tôt ce qui n'est pas du son.
_TYPES = (
    "audio/", "video/mp4", "application/octet-stream",
)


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


class BfSpeechMobileApi(http.Controller):

    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        """Sonde de capacité : sans elle, l'app n'affiche pas le micro."""
        module = request.env["ir.module.module"].sudo().search(
            [("name", "=", "bf_speech")], limit=1)
        return _json({
            "ok": True,
            "module": "bf_speech",
            "api": 1,
            "version": module.installed_version or "",
            # Le micro ne doit pas apparaître si aucun service n'est configuré :
            # un bouton qui ne peut pas aboutir vaut moins que pas de bouton.
            "enabled": request.env["bf.speech.transcriber"].sudo().is_configured(),
        })

    @http.route(f"{BASE}/transcribe", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def transcribe(self, **kw):
        """Multipart : champ `audio` (+ `language` optionnel) → `{ok, text}`."""
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        if "last_seen" in device._fields:
            device.sudo().write({"last_seen": fields.Datetime.now()})
        request.update_env(user=device.user_id.id)

        upload = request.httprequest.files.get("audio")
        if upload is None:
            return _json({"error": "aucun fichier audio"}, 400)
        content_type = (upload.mimetype or "").lower()
        if content_type and not content_type.startswith(_TYPES):
            return _json({"error": "format non reconnu : %s" % content_type}, 400)

        try:
            text = request.env["bf.speech.transcriber"].transcribe(
                upload.read(),
                filename=upload.filename or "dictee.m4a",
                language=kw.get("language") or None,
            )
        except UserError as exc:
            return _json({"error": str(exc)}, 400)
        except Exception:  # noqa: BLE001
            _logger.exception("bf_speech: erreur inattendue à la transcription")
            return _json({"error": "server_error"}, 500)
        return _json({"ok": True, "text": text})
