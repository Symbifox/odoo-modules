"""API mobile de GenFox — mêmes conversations et mêmes outils que le panneau web.

Trois choix structurent ce fichier.

**Le même `/chat-stream` que le bureau.** Mêmes outils (écriture comprise), même
`claude_session_id`, donc une conversation commencée au téléphone se poursuit à
l'écran et l'inverse. C'était volontairement en lecture seule à la livraison ;
la parité complète a été retenue le 2026-08-16.

**Asynchrone, malgré le flux.** Un tour agentique dure parfois des minutes et le
serveur n'a que deux travailleurs : tenir un SSE ouvert par téléphone les
affamerait, et un lien mobile lâche de toute façon. Le fil d'exécution consomme
donc le flux du bridge côté serveur et **écrit l'avancement dans le message** ;
le téléphone sonde. La progression est réelle (texte qui pousse, outils qui
apparaissent) et le tour survit à l'écran qui l'a lancé.
⚠️ Ne jamais tuer le CLI à l'événement `done` : voir `_reap_after_result` côté
bridge — c'est le tour SUIVANT qui perdrait la mémoire.

**Jeton d'appareil de l'app.** GenFox est une CAPACITÉ de la session mobile
existante, pas un troisième compte. Le module ne dépendant d'aucune des deux
moitiés de l'app, le contrôleur reconnaît celle qui est là.
"""

import json
import logging

import psycopg2.errors

from odoo import http
from odoo.http import request

from odoo.addons.bf_ai_bridge.tools import transport

from ..models.claude_chat_flag import MOTIFS, PRECISIONS_MAX, nettoyer_precisions
from ..models.claude_chat_session import usage_shown

from .main import (
    AUTO_BRIEF_PROMPT, _check_rate_limit, _get_settings, _validated_context_ref,
    launch_background_turn, plan_usage,
)

_logger = logging.getLogger(__name__)

BASE = "/bf_claude_chat/mobile/v1"

_DEVICE_MODELS = ("sms.archive.mobile.device", "bf.email.mobile.device")

def _json(data, status=200):
    return request.make_response(
        json.dumps(data, default=str),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _body():
    try:
        return json.loads(request.httprequest.get_data(as_text=True) or "{}")
    except (ValueError, TypeError):
        return {}


def _device():
    header = request.httprequest.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else None
    if not token:
        return None
    for model in _DEVICE_MODELS:
        if model not in request.env:
            continue
        device = request.env[model].sudo()._resolve(token)
        # `_resolve` refuses a revoked APPAREIL, personne ne vérifie l'USAGER :
        # un employé archivé dont le téléphone garde son jeton conserverait
        # sinon un assistant capable d'écrire, en son nom.
        if device and device.user_id.active:
            return device
    return None


def _tools(tool_log):
    """Journal d'outils → liste, tolérante à un champ vide ou abîmé."""
    if not tool_log:
        return []
    try:
        rows = json.loads(tool_log)
    except (ValueError, TypeError):
        return []
    return rows if isinstance(rows, list) else []


def _running_turn(env, session_ids):
    """Les tours en cours, par conversation : {session_id: message}.

    La liste du bureau en a besoin aussi ; la règle vit sur le
    modèle (`claude.chat.session._running_turns`).
    """
    return env["claude.chat.session"]._running_turns(session_ids)


def _push(env, user, session, text):
    """Prévient l'appareil quand la réponse arrive. Ne lève jamais."""
    model = "sms.archive.unifiedpush"
    if model not in env:
        return
    # La poussée sort de l'instance (UnifiedPush). Une conversation
    # privée n'y laisse ni son titre ni sa réponse.
    prive = bool(session.sudo().gen_private)
    try:
        env[model].sudo()._send(user, {
            "type": "genfox",
            "title": "Gen" if prive else (session.name or "Gen"),
            "body": env._("New answer from Gen.") if prive else text[:180],
            "session_id": session.id,
        })
    except Exception:  # noqa: BLE001
        _logger.warning("GenFox mobile : poussée impossible", exc_info=True)


class BfClaudeChatMobileApi(http.Controller):

    # ── Découverte ────────────────────────────────────────────────────
    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        settings = _get_settings()
        payload = {
            "ok": True,
            "module": "bf_claude_chat",
            # api 4 : `/stop`, `busy` par conversation, `end_reason`
            # d'un tour, et `/ask` qui refuse une seconde question pendant
            # qu'un tour tourne dans la même conversation.
            # api 5 : `/sessions?q=` cherche dans les titres et les
            # messages, `/rename-session`, et `/ask` qui ouvre une conversation
            # sur une fiche (`context`), avec la consigne de départ du bureau
            # quand `brief` est vrai.
            # api 6 : `res_label` sur chaque conversation de
            # `/sessions` (« Type · Nom », ou faux), `list_mode` dans la
            # réponse, et `/list-mode` pour mémoriser le choix sur l'usager.
            # api 7 : `closure_state`, `closure_reason` et
            # `link_task` sur chaque conversation et dans `/messages`,
            # `followup` sur un message de relance, `/sessions?follow=1`,
            # `/closure-answer` et `/link-answer`. La notification du jour a
            # le type `genfox_follow` (title, body, count, fermer, attend,
            # relance) et part avec le courriel quotidien.
            # api 8 : `unread` sur chaque conversation de
            # `/sessions` (Gen a écrit depuis la dernière lecture), et `/seen`
            # que l'app appelle quand la conversation est À L'ÉCRAN. Lire
            # `/messages` ne vaut pas lecture : l'app la relit en fin de tour,
            # même quand la personne est partie ailleurs.
            # api 9 : `totals` dans `/messages` (jetons neufs,
            # traités, coût et durée de la conversation entière, nombre de
            # tours), et `/usage?fresh=1` : le forfait (`plan`, `windows` :
            # five_hour et seven_day avec `utilization` et `resets_at`,
            # `measured_at`). Le pont garde un relevé 5 min, 15 s avec fresh.
            # api 10 : `/report` signale une réponse de Gen (motif,
            # précisions facultatives ; un seul par réponse et par personne),
            # et `reported` sur chaque message de `/messages`. Exigé par
            # Google Play pour le contenu généré par IA.
            # api 11 : `masque` et `masque_constate` sur chaque
            # message de `/messages` et dans `/turn` — le cadenas, c'est-à-dire
            # comment ce tour est parti vers le modèle (« complet » :
            # identifiants et noms masqués, « identifiants » : noms en clair,
            # « clair » : rien masqué, vide : pas de relais sur ce système).
            # `masque_constate` faux = annoncé par la sonde au départ et jamais
            # confirmé ; vrai = compté par le relais sur ce qui est vraiment parti.
            "api": 11,
            "enabled": bool(settings["enabled"]),
            # Parité complète depuis l'api 2 : mêmes outils qu'au bureau.
            "readonly": False,
        }
        # L'app sonde AVANT d'avoir un jeton (elle retire même l'en-tête sur
        # cette route) : le point reste donc public. Mais un appelant anonyme
        # n'a pas à apprendre quelle version tourne — la version ne part qu'à
        # un appareil reconnu.
        if _device():
            module = request.env["ir.module.module"].sudo().search(
                [("name", "=", "bf_claude_chat")], limit=1)
            payload["version"] = module.installed_version or ""
        return _json(payload)

    # ── Conversations ─────────────────────────────────────────────────
    @http.route(f"{BASE}/sessions", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def sessions(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        # Plus de filtre par origine : les conversations sont les mêmes des deux
        # côtés, c'est tout l'objet de la parité.
        Session = request.env["claude.chat.session"]
        domaine = [("user_id", "=", request.env.user.id)]
        requete = (kw.get("q") or "").strip()[:200]
        if requete:
            domaine += Session._search_domain(requete)
        if kw.get("follow") in ("1", "true", "True"):
            domaine += Session._to_follow_screen_domain()
        try:
            limite = max(1, min(int(kw.get("limit") or 30), 100))
            decalage = max(0, int(kw.get("offset") or 0))
        except (TypeError, ValueError):
            limite, decalage = 30, 0
        rows = Session.search_read(
            domaine,
            ["name", "write_date", "message_count", "origin", "res_model",
             "res_id", "name_manual"],
            order="list_date desc, id desc", limit=limite, offset=decalage,
        )
        # Plusieurs conversations peuvent travailler en même temps : la liste
        # dit lesquelles, pour qu'on sache où une réponse va tomber.
        running = _running_turn(request.env, [r["id"] for r in rows])
        for row in rows:
            tour = running.get(row["id"])
            row["busy"] = bool(tour)
            row["turn_id"] = tour.id if tour else False
        Session._with_res_labels(rows)
        Session._with_closure(rows)
        Session._with_unread(rows)
        return _json({"sessions": rows, "list_mode": Session._list_mode(),
                      "closure_enabled": Session._closure_enabled()})

    @http.route(f"{BASE}/messages", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def messages(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        # Cherchée parmi les SIENNES ; celle d'un autre levait une
        # erreur d'accès, qui disait qu'elle existe.
        session = request.env["claude.chat.session"].with_context(
            active_test=False)._own(kw.get("session_id"))
        if not session:
            return _json({"error": "conversation introuvable"}, 404)
        rows = request.env["claude.chat.message"].search_read(
            [("session_id", "=", session.id), ("internal", "=", False)],
            ["role", "content", "state", "end_reason", "tool_log", "create_date", "followup",
             "input_tokens", "output_tokens", "cache_read_tokens",
             "cache_write_tokens", "net_tokens", "total_tokens", "cost_usd",
             # Le cadenas de chaque tour, comme au bureau.
             "duration_ms", "masque", "masque_constate"],
            order="create_date asc, id asc", limit=200,
        )
        montrees = request.env.user._gen_meters_shown()
        # Ce que la personne a déjà signalé. sudo : le modèle n'a
        # aucun droit pour un usager ; on ne lit que SES signalements.
        signales = set(request.env["claude.chat.flag"].sudo().search([
            ("user_id", "=", request.env.user.id),
            ("message_id", "in", [r["id"] for r in rows]),
        ]).message_id.ids)
        for row in rows:
            row["reported"] = row["id"] in signales
            row.update(usage_shown(row, montrees))
            row["tools"] = _tools(row.pop("tool_log", None))
            # `search_read` rend `false` pour un texte vide ; `/turn` rend "".
            row["end_reason"] = row.get("end_reason") or ""
            row["masque"] = row.get("masque") or ""
        return _json({"session_id": session.id, "session_name": session.name,
                      "messages": rows, "totals": session._usage_totals_shown(montrees),
                      **session._closure_payload()})

    # ── Le forfait ────────────────────────────────────────
    @http.route(f"{BASE}/usage", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def usage(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        return _json(plan_usage(request.env, kw.get("fresh") in ("1", "true")))

    # ── Poser une question ────────────────────────────────────────────
    @http.route(f"{BASE}/ask", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def ask(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        user = request.env.user

        settings = _get_settings()
        if not settings["enabled"]:
            return _json({"error": "L'assistant n'est pas activé ici."}, 400)
        if not _check_rate_limit(user.id):
            return _json({"error": "Trop de requêtes — réessaie dans un instant."}, 429)

        body = _body()
        # « Envoyer à Gen » depuis une note, un événement, une
        # tâche. La fiche passe par le MÊME contrôle d'accès que le bureau,
        # et `brief` pose la même consigne de départ, en message interne.
        contexte = body.get("context") if isinstance(body.get("context"), dict) else None
        ctx_model, ctx_res_id = _validated_context_ref(request.env, contexte)
        if contexte and not ctx_model:
            return _json({"error": "Fiche introuvable."}, 404)
        brief = bool(body.get("brief")) and bool(ctx_model) and not body.get("session_id")
        question = AUTO_BRIEF_PROMPT if brief else (body.get("message") or "").strip()
        if not question:
            return _json({"error": "Question vide."}, 400)
        if len(question) > 4000:
            return _json({"error": "Question trop longue."}, 400)

        Session = request.env["claude.chat.session"]
        session_was_new = not body.get("session_id")
        if body.get("session_id"):
            session = Session.browse(int(body["session_id"]))
            if not session.exists() or session.user_id != user:
                return _json({"error": "conversation introuvable"}, 404)
            # Une conversation archivée à laquelle on reparle (lien
            # du courriel quotidien, écran resté ouvert) revient dans la liste
            # plutôt que de recevoir des tours invisibles.
            if not session.active:
                session.active = True
            # Un tour à la fois par conversation, comme au bureau :
            # deux CLI sur la même conversation Claude enregistrent tous deux
            # « (No response) ». Rien n'est écrit, et l'app reprend le tour en
            # cours plutôt que d'en lancer un second.
            running = _running_turn(request.env, session.ids).get(session.id)
            if running:
                return _json({"error": "busy", "session_id": session.id,
                              "turn_id": running.id}, 409)
            # La première vraie question d'une ouverture de porte
            # la titre, comme au bureau.
            if not brief and session._door_take_first_question():
                session_was_new = True
        else:
            vals = {"name": "New Chat", "user_id": user.id, "origin": "mobile"}
            if ctx_model:
                vals.update(res_model=ctx_model, res_id=ctx_res_id)
                vals["name"] = Session._record_title(ctx_model, ctx_res_id) or "New Chat"
            session = Session.create(vals)

        # Le même fil que le bureau (`controllers/turns.py`), lancé par la
        # fonction que partage le bouton « Envoyer vers Gen » du bureau.
        pending = launch_background_turn(
            request.env, session, question, settings,
            internal=brief, session_was_new=session_was_new,
        )

        return _json({
            "ok": True,
            "session_id": session.id,
            "turn_id": pending.id,
            "state": "pending",
        })

    @http.route(f"{BASE}/turn", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def turn(self, **kw):
        """Où en est un tour — texte PARTIEL compris, c'est ce qui donne au
        téléphone l'écriture progressive sans tenir de connexion ouverte."""
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        message = request.env["claude.chat.message"].browse(int(kw.get("turn_id") or 0))
        if not message.exists() or message.session_id.user_id != request.env.user:
            return _json({"error": "tour introuvable"}, 404)
        texte = message.content or ""
        return _json({
            "turn_id": message.id,
            "session_id": message.session_id.id,
            "session_name": message.session_id.name,
            "state": message.state,
            # « stopped » quand on a appuyé sur Arrêter : l'app ne le peint pas
            # comme une panne.
            "end_reason": message.end_reason or "",
            # Le cadenas, pendant le tour comme après.
            "masque": message.masque or "",
            "masque_constate": message.masque_constate,
            # Le point d'attente initial n'est pas une réponse : ne pas l'afficher.
            "text": "" if texte == "…" else texte,
            "tools": _tools(message.tool_log),
            # ⚠️ `net_tokens` est ce que le téléphone doit AFFICHER ; le total
            # est servi pour qui veut la charge brute, mais il additionne le
            # contexte relu (~93 % du volume) et se lit très mal. Les deux
            # voyagent, l'app choisit — et elle choisit la même chose que le
            # Cockpit, sinon les deux écrans se contredisent.
            "usage": usage_shown({
                "input_tokens": message.input_tokens,
                "output_tokens": message.output_tokens,
                "cache_read_tokens": message.cache_read_tokens,
                "cache_write_tokens": message.cache_write_tokens,
                "net_tokens": message.net_tokens,
                "total_tokens": message.total_tokens,
                "cost_usd": message.cost_usd,
                "duration_ms": message.duration_ms,
            }, request.env.user._gen_meters_shown()),
        })

    @http.route(f"{BASE}/stop", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def stop(self, **kw):
        """Le bouton Arrêter du téléphone, le même geste que `/claude-chat/stop`.

        Le drapeau d'abord, le pont ensuite : si le pont ne répond pas, le fil
        relit le drapeau à l'événement suivant et s'arrête quand même. Le tour
        s'enregistre alors avec ce qu'il avait écrit, sans reprise automatique
        et sans compter comme un échec de la conversation.
        """
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        try:
            turn_id = int(_body().get("turn_id") or 0)
        except (TypeError, ValueError):
            turn_id = 0
        # sudo pour le contrôle : le tour d'un autre est invisible à l'appelant,
        # et le lire lèverait une erreur d'accès au lieu de répondre 404.
        message = request.env["claude.chat.message"].sudo().browse(turn_id).exists()
        if (not message or message.role != "assistant"
                or message.session_id.user_id != request.env.user):
            return _json({"error": "tour introuvable"}, 404)
        if message.state != "pending":
            return _json({"ok": True, "status": "over"})
        message.write({"stop_requested": True})
        settings = _get_settings()
        try:
            transport.post(settings["socket"], "/chat-cancel", {
                "turn_key": message.turn_key, "tenant": settings["tenant"],
            }, 10)
        except Exception:  # noqa: BLE001
            _logger.info("Gen mobile : arrêt non transmis au pont", exc_info=True)
        return _json({"ok": True, "status": "stopping"})

    # ── Signaler une réponse ──────────────────────────────
    @http.route(f"{BASE}/report", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def report(self, **kw):
        """Signaler une réponse de Gen : motif, précisions facultatives.

        Exigé par Google Play pour une appli qui génère du contenu par IA. Le
        signalement reste sur CETTE instance ; un hébergeur qui veut être
        avisé n'en lit que le motif et la date (voir `claude.chat.flag`).
        Un second envoi de la même réponse (rejeu de la file hors ligne) rend
        le premier signalement avec `already`, sans rien créer ; deux envois
        simultanés aussi, mais `report_id` vaut alors 0 (le premier n'est pas
        lisible depuis la transaction du second). Un corps qui n'a pas la
        forme attendue rend 400, jamais 500. Les précisions perdent leurs
        caractères nuls et leurs demi-paires de substitution (PostgreSQL ne
        les écrit pas) ; une réponse supprimée entre le contrôle et l'écriture
        rend 404.
        """
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        user = request.env.user
        body = _body()
        if not isinstance(body, dict):
            return _json({"error": "requête invalide"}, 400)
        mid = body.get("message_id")
        # Un identifiant en texte se lit s'il est fait de chiffres (au plus 10 :
        # `int()` refuse les très longs, et rien d'utile ne les dépasse).
        if isinstance(mid, str) and mid.strip().isdecimal() and len(mid.strip()) <= 10:
            mid = int(mid)
        # Un booléen est un `int` pour Python : `true` ne vaut pas la réponse 1.
        if isinstance(mid, bool) or not isinstance(mid, int):
            return _json({"error": "réponse invalide"}, 400)
        # sudo pour le contrôle : la réponse d'un autre doit rendre 404, pas
        # une erreur d'accès qui dirait qu'elle existe.
        message = request.env["claude.chat.message"].sudo().browse(mid).exists()
        if (not message or message.role != "assistant" or message.internal
                or message.session_id.user_id != user):
            return _json({"error": "réponse introuvable"}, 404)
        if message.state == "pending":
            return _json({"error": "busy"}, 409)
        reason = body.get("reason")
        if not isinstance(reason, str) or reason not in dict(MOTIFS):
            return _json({"error": "motif inconnu"}, 400)
        comment = body.get("comment") or ""
        if not isinstance(comment, str):
            return _json({"error": "précisions invalides"}, 400)
        # Un caractère nul ou une demi-paire de substitution ferait lever
        # psycopg2 (500), et l'op en file serait refusée pour toujours : on
        # les retire plutôt que de refuser le signalement.
        comment = nettoyer_precisions(comment)
        if len(comment.strip()) > PRECISIONS_MAX:
            return _json({"error": "précisions trop longues"}, 400)
        try:
            flag, deja = request.env["claude.chat.flag"]._signaler(
                message, user, reason, comment)
        except psycopg2.errors.ForeignKeyViolation:
            # La réponse supprimée entre le contrôle et l'INSERT.
            return _json({"error": "réponse introuvable"}, 404)
        # `deja` AVANT le plafond : un envoi simultané rend « déjà » sans fiche
        # lisible, ce n'est pas un refus.
        if deja:
            return _json({"ok": True, "report_id": flag.id or 0, "already": True})
        if not flag:
            return _json({"error": "Trop de signalements — réessaie plus tard."}, 429)
        return _json({"ok": True, "report_id": flag.id, "already": False})

    @http.route(f"{BASE}/delete-session", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def delete_session(self, **kw):
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        session = request.env["claude.chat.session"].browse(
            int(_body().get("session_id") or 0))
        if not session.exists() or session.user_id != request.env.user:
            return _json({"error": "conversation introuvable"}, 404)
        session.with_context(gen_archive_source="mobile").write({"active": False})
        return _json({"ok": True})

    # ── Fermeture ─────────────────────────────────────────
    def _own_session(self):
        device = _device()
        if not device:
            return None, _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        try:
            sid = int(_body().get("session_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        # Cherchée parmi les SIENNES, comme au renommage : lire celle d'un
        # autre lèverait un 403, qui dirait qu'elle existe.
        session = request.env["claude.chat.session"].search(
            [("id", "=", sid), ("user_id", "=", request.env.user.id)], limit=1)
        if not session:
            return None, _json({"error": "conversation introuvable"}, 404)
        return session, None

    @http.route(f"{BASE}/closure-answer", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def closure_answer(self, **kw):
        """« archive » ou « later » sur la proposition de fermeture."""
        session, refus = self._own_session()
        if refus:
            return refus
        if not session._closure_answer(str(_body().get("answer") or "")):
            return _json({"error": "réponse inconnue"}, 400)
        return _json({"ok": True, **session._closure_payload()})

    @http.route(f"{BASE}/link-answer", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def link_answer(self, **kw):
        """Rattacher la conversation à la tâche proposée par Gen, ou non."""
        session, refus = self._own_session()
        if refus:
            return refus
        lie = session._link_answer(bool(_body().get("accept")))
        return _json({"ok": True, "linked": lie,
                      "res_model": session.res_model or False,
                      "res_id": session.res_id or False})

    @http.route(f"{BASE}/list-mode", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def list_mode(self, **kw):
        """Le même réglage que le bureau, porté par l'usager."""
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        retenu = request.env["claude.chat.session"]._set_list_mode(
            _body().get("mode"))
        if not retenu:
            return _json({"error": "mode inconnu"}, 400)
        return _json({"ok": True, "list_mode": retenu})

    @http.route(f"{BASE}/seen", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def seen(self, **kw):
        """La conversation est à l'écran jusqu'à `message_id`."""
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        body = _body()
        try:
            sid = int(body.get("session_id") or 0)
            mid = int(body.get("message_id") or 0)
        except (TypeError, ValueError):
            sid, mid = 0, 0
        # Cherchée parmi les SIENNES, comme `/rename-session`.
        session = request.env["claude.chat.session"].search(
            [("id", "=", sid), ("user_id", "=", request.env.user.id)], limit=1)
        if not session:
            return _json({"error": "conversation introuvable"}, 404)
        session._mark_seen(mid or None)
        return _json({"ok": True})

    @http.route(f"{BASE}/rename-session", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def rename_session(self, **kw):
        """Le nom donné ici n'est plus jamais réécrit."""
        device = _device()
        if not device:
            return _json({"error": "unauthorized"}, 401)
        request.update_env(user=device.user_id.id)
        body = _body()
        try:
            sid = int(body.get("session_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        # Cherchée parmi les SIENNES : lire celle d'un autre lèverait un 403,
        # qui dirait qu'elle existe.
        session = request.env["claude.chat.session"].search(
            [("id", "=", sid), ("user_id", "=", request.env.user.id)], limit=1)
        if not session:
            return _json({"error": "conversation introuvable"}, 404)
        nom = session._rename_by_hand(body.get("name"))
        if not nom:
            return _json({"error": "Nom vide."}, 400)
        return _json({"ok": True, "name": nom})
