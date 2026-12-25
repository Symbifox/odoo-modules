"""Surface mobile des discussions : le patron maison, sans écart.

Même forme que ``bf_calendar_mobile`` : jeton porteur de l'app, ``/ping``
public qui annonce la capacité, tout le reste en ``auth="public"`` gardé par le
jeton, et la collecte déléguée au modèle pour que l'appartenance à la
conversation soit vérifiée au même endroit pour chaque geste.

⚠️ Le jeton est reconnu sans dépendre du module qui l'a émis : les deux moitiés
de l'app (messages, courriel) sont indépendantes par conception.

⚠️ ``/post`` accepte un ``client_uuid`` : la réponse depuis la notification et
la file hors ligne rejouent un envoi dont la réponse s'est perdue, et sans
garde le collègue recevrait deux fois le même message.
"""

import json
import logging
import urllib.parse

import psycopg2

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

BASE = "/bf_discuss/mobile/v1"

_DEVICE_MODELS = ("sms.archive.mobile.device", "bf.email.mobile.device")

_RECU = "bf.discuss.mobile.receipt"

UPLOAD_MAX = 25 * 1024 * 1024


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, default=str),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _body():
    try:
        data = json.loads(request.httprequest.get_data(as_text=True) or "{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _device():
    header = request.httprequest.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else None
    if not token:
        return None
    for model in _DEVICE_MODELS:
        if model not in request.env:
            continue
        device = request.env[model].sudo()._resolve(token)
        # Un appareil valide dont l'USAGER est archivé garderait sinon ses
        # conversations et le droit d'y écrire, en son nom. Le portail, lui,
        # est déjà refusé par les deux `_resolve` (mutation survivante sinon).
        if device and device.user_id.active:
            return device
    return None


def _authed():
    """Bascule l'environnement sur l'usager de l'appareil, ou rend None."""
    device = _device()
    if not device:
        return None
    if "last_seen" in device._fields:
        device.sudo().write({"last_seen": fields.Datetime.now()})
    request.update_env(user=device.user_id.id)
    return device


def _guarded(fn):
    """Rend les erreurs en JSON plutôt qu'en page d'erreur Odoo.

    🔴 Dans un point de sauvegarde : sans lui, une erreur
    APRÈS ``message_post`` rendait un 500 mais la transaction était validée
    quand même, avec le message et sa poussée, et sans accusé ; l'app
    rejouait et le collègue recevait le message deux fois.

    Les erreurs de concurrence de PostgreSQL remontent telles quelles : c'est
    ce qui permet à Odoo de rejouer la requête.
    """
    try:
        with request.env.cr.savepoint():
            return fn()
    except psycopg2.OperationalError:
        raise
    except AccessError:
        # Sans le détail : il nommerait ce qui existe hors de la portée.
        return _json({"error": "forbidden"}, 403)
    except UserError as exc:
        # Le détail des SEULS refus de ce module (UserError exacte) : les
        # sous-classes d'Odoo (MissingError, ValidationError) portent des noms
        # de modèles et des identifiants.
        detail = str(exc) if type(exc) is UserError else ""
        return _json({"error": "bad_request", "detail": detail}, 400)
    except Exception:  # noqa: BLE001
        _logger.exception("API discussions mobile : erreur inattendue")
        return _json({"error": "server_error"}, 500)


def _idempotent(route, brut, run, resume, rejouer):
    """Le geste une seule fois par ``client_uuid`` (même patron que l'agenda mobile).

    L'accusé ne garde que ``resume(réponse)`` (un identifiant), et le rejeu
    reconstruit la réponse par ``rejouer(accusé)`` : le corps d'un message n'a
    pas à dormir 30 jours dans une table d'accusés.
    """
    if brut is None or brut == "":
        return run()
    Recu = request.env[_RECU].sudo()
    try:
        cle = Recu._normalize(brut)
    except ValueError:
        return _json({"error": "invalid_client_uuid"}, 400)
    uid = request.env.uid
    deja = Recu._acquire(uid, cle)
    if deja is not None:
        route_origine, charge = deja
        if route_origine and route_origine != route:
            return _json({"error": "invalid_client_uuid",
                          "detail": "client_uuid already used by another request"}, 400)
        return _guarded(lambda: _json({**rejouer(charge), "replay": True}))
    reponse = run()
    if 200 <= reponse.status_code < 300:
        corps = json.loads(reponse.get_data(as_text=True))
        Recu._record(uid, cle, route, json.dumps(resume(corps)))
    return reponse


def _channels():
    return request.env["discuss.channel"]


class BfDiscussMobileApi(http.Controller):

    # ------------------------------------------------------------------
    # Capacité
    # ------------------------------------------------------------------

    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        """Sans cette sonde, l'app n'affiche jamais la section."""
        module = request.env["ir.module.module"].sudo().search(
            [("name", "=", "bf_discuss_mobile")], limit=1)
        return _json({
            "ok": True,
            "module": "bf_discuss_mobile",
            # api 1 : tête-à-tête et groupes, fil paginé, envoi, pièces
            # jointes, lu, réactions, collègues. Les canaux (18.0.1.3.0) se
            # demandent par `canaux=1` et se disent dans `features.channels`.
            "api": 1,
            "idempotency": 1,
            "version": module.latest_version or "",
            "enabled": True,
        })

    @http.route(f"{BASE}/config", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def config(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)

        def run():
            env = request.env
            return _json({
                "ok": True,
                "user": env.user.display_name,
                "user_id": env.user.id,
                "partner_id": env.user.partner_id.id,
                "user_tz": env.user.tz or "",
                "upload_max": UPLOAD_MAX,
                "features": {"groups": True, "reactions": True, "attachments": True,
                             "channels": True},
            })
        return _guarded(run)

    # ------------------------------------------------------------------
    # Lecture
    # ------------------------------------------------------------------

    @http.route(f"{BASE}/conversations", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def conversations(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        # `canaux=1` : l'app sait montrer les canaux (3.38.0).
        canaux = kw.get("canaux") in ("1", "true")
        return _guarded(lambda: _json(_channels()._bf_mobile_conversations(canaux=canaux)))

    @http.route(f"{BASE}/messages", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def messages(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        return _guarded(lambda: _json(_channels()._bf_mobile_messages(
            kw.get("channel_id"), before=kw.get("before"), limit=kw.get("limit"))))

    @http.route(f"{BASE}/colleagues", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def colleagues(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        return _guarded(lambda: _json(_channels()._bf_mobile_colleagues(kw.get("q"))))

    @http.route(f"{BASE}/attachment", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def attachment(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)

        def run():
            attachment = _channels()._bf_mobile_attachment(
                kw.get("message_id"), kw.get("attachment_id"))
            payload = attachment.raw or b""
            return request.make_response(payload, headers=[
                ("Content-Type", attachment.mimetype or "application/octet-stream"),
                ("Content-Length", str(len(payload))),
                ("Content-Disposition",
                 "attachment; filename*=UTF-8''%s" % urllib.parse.quote(attachment.name or "fichier")),
                ("Cache-Control", "private, max-age=0, no-store"),
                # `nosniff` : posé par Odoo sur TOUTE réponse (`set_csp`).
            ])
        return _guarded(run)

    # ------------------------------------------------------------------
    # Écriture
    # ------------------------------------------------------------------

    @http.route(f"{BASE}/post", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def post(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        data = _body()
        return _idempotent(
            "post", data.get("client_uuid"),
            lambda: _guarded(lambda: _json(_channels()._bf_mobile_post(
                data.get("channel_id"),
                body=data.get("body"),
                attachment_ids=data.get("attachment_ids"),
                parent_id=data.get("parent_id"),
            ))),
            resume=lambda corps: {"message_id": (corps.get("message") or {}).get("id")},
            rejouer=lambda recu: _channels()._bf_mobile_replay_post(recu.get("message_id")))

    @http.route(f"{BASE}/upload", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def upload(self, **kw):
        """Multipart plutôt que base64 dans du JSON : une photo gonflerait d'un tiers."""
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        upload = request.httprequest.files.get("file")
        if upload is None:
            return _json({"error": "missing_file"}, 400)
        content = upload.read(UPLOAD_MAX + 1)
        if not content:
            return _json({"error": "empty_file"}, 400)
        if len(content) > UPLOAD_MAX:
            return _json({"error": "too_large"}, 413)
        channel_id = request.httprequest.form.get("channel_id")
        return _guarded(lambda: _json(_channels()._bf_mobile_upload(
            channel_id, upload.filename, content, upload.mimetype)))

    @http.route(f"{BASE}/read", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def read(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        data = _body()
        return _guarded(lambda: _json(_channels()._bf_mobile_mark_read(
            data.get("channel_id"), data.get("message_id"))))

    @http.route(f"{BASE}/react", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def react(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        data = _body()
        return _guarded(lambda: _json(_channels()._bf_mobile_react(
            data.get("message_id"), data.get("content"), data.get("action") or "add")))

    @http.route(f"{BASE}/chat", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def chat(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        data = _body()
        return _guarded(lambda: _json(_channels()._bf_mobile_open_chat(data.get("user_id"))))

    @http.route(f"{BASE}/group", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def group(self, **kw):
        if not _authed():
            return _json({"error": "unauthorized"}, 401)
        data = _body()
        return _idempotent(
            "group", data.get("client_uuid"),
            lambda: _guarded(lambda: _json(_channels()._bf_mobile_create_group(
                data.get("user_ids"), name=data.get("name")))),
            resume=lambda corps: {"channel_id": (corps.get("conversation") or {}).get("id")},
            rejouer=lambda recu: _channels()._bf_mobile_replay_group(recu.get("channel_id")))
