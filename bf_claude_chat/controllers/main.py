import html as _html
import json
import logging
import re as _re
import socket
import threading
import time
from collections import defaultdict

import odoo
from odoo import _, fields, http
from odoo.addons.bf_ai_bridge.tools import transport

from ..models.claude_chat_session import usage_shown
from odoo.addons.bf_claude_chat.models.claude_chat_instruction import (
    STEERING_MAX_CHARS,
)
from odoo.addons.bf_claude_chat.models.res_config_settings import (
    PERSONALITY_MAX_CHARS,
)
from odoo.http import request, Response
from odoo.modules.registry import Registry

from . import turns
from . import pieces as _pieces
from .. import pieces_jointes as _pj
from ..closure import ClosureFilter, strip_closure
from . import viewer_slots
from ..models import gen_sensitive

_logger = logging.getLogger(__name__)

# Per-user rate limiting for /chat endpoint
_rate_limit_lock = threading.Lock()
_rate_limit_data = defaultdict(list)  # user_id -> [timestamps]
_RATE_LIMIT_MAX = 30  # max requests
_RATE_LIMIT_WINDOW = 60  # per 60 seconds


def _check_rate_limit(user_id):
    """Return True if the user is within rate limits, False if exceeded."""
    now = time.monotonic()
    with _rate_limit_lock:
        timestamps = _rate_limit_data[user_id]
        # Prune old entries
        cutoff = now - _RATE_LIMIT_WINDOW
        _rate_limit_data[user_id] = [t for t in timestamps if t > cutoff]
        if len(_rate_limit_data[user_id]) >= _RATE_LIMIT_MAX:
            return False
        _rate_limit_data[user_id].append(now)
        return True


def _sanitize_html(html_str):
    """Sanitize HTML: strip dangerous tags/attributes, block javascript: URLs."""
    from odoo.tools import html_sanitize
    return html_sanitize(html_str, sanitize_attributes=True, strip_classes=False)


def _markdown_to_html(md):
    """Convert markdown to HTML (Python port of JS markdownToHtml)."""
    if not md:
        return ""

    text = md

    # If content already has block-level HTML tags, sanitize and return
    if _re.search(r"<(?:p|h[1-6]|ul|ol|table|div|hr)\b", text.strip(), _re.I):
        return _sanitize_html(text.strip())

    # Fenced code blocks — extract and replace with placeholders
    code_blocks = []

    def _save_code_block(m):
        lang = m.group(1) or ""
        code = m.group(2)
        code = code.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        code_blocks.append(
            f'<pre><code class="language-{lang}">{code}</code></pre>'
        )
        return f"\x00CODEBLOCK{len(code_blocks) - 1}\x00"

    text = _re.sub(r"```(\w*)\n([\s\S]*?)```", _save_code_block, text)

    # Inline code
    text = _re.sub(r"`([^`]+)`", r"<code>\1</code>", text)

    # Headers (largest to smallest so ### doesn't match before #####)
    text = _re.sub(r"^##### (.+)$", r"<h5>\1</h5>", text, flags=_re.M)
    text = _re.sub(r"^#### (.+)$", r"<h4>\1</h4>", text, flags=_re.M)
    text = _re.sub(r"^### (.+)$", r"<h4>\1</h4>", text, flags=_re.M)
    text = _re.sub(r"^## (.+)$", r"<h3>\1</h3>", text, flags=_re.M)
    text = _re.sub(r"^# (.+)$", r"<h3>\1</h3>", text, flags=_re.M)

    # Bold + italic
    text = _re.sub(r"\*\*\*(.+?)\*\*\*", r"<strong><em>\1</em></strong>", text)
    text = _re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = _re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)

    # Links — validate href using URL scheme whitelist
    def _safe_link(m):
        from urllib.parse import urlparse
        label, href = m.group(1), m.group(2)
        # Strip whitespace and control chars that could bypass scheme detection
        clean_href = _re.sub(r'[\s\x00-\x1f]', '', href)
        try:
            parsed = urlparse(clean_href)
            scheme = (parsed.scheme or '').lower()
            # Allow only safe schemes; relative URLs have no scheme
            if scheme and scheme not in ('http', 'https', 'mailto', 'tel'):
                return _html.escape(label)
        except Exception:
            return _html.escape(label)
        return f'<a href="{_html.escape(clean_href)}" target="_blank">{label}</a>'

    text = _re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _safe_link, text)

    # Markdown tables
    def _convert_table(m):
        table_block = m.group(0).strip()
        rows = [r for r in table_block.split("\n") if r.strip()]
        if len(rows) < 2:
            return table_block
        data_rows = [r for r in rows if not _re.match(r"^\|[\s\-:|]+\|$", r)]
        if not data_rows:
            return table_block
        out = '<table style="border-collapse:collapse;margin:4px 0">'
        for i, row in enumerate(data_rows):
            cells = row.split("|")
            # Remove first and last empty splits from leading/trailing |
            cells = cells[1:-1] if len(cells) > 2 else cells
            tag = "th" if i == 0 else "td"
            style = "border:1px solid #ddd;padding:4px 8px"
            out += "<tr>" + "".join(
                f"<{tag} style=\"{style}\">{c.strip()}</{tag}>" for c in cells
            ) + "</tr>"
        out += "</table>"
        return out

    text = _re.sub(r"((?:^\|.+\|$\n?)+)", _convert_table, text, flags=_re.M)

    # Horizontal rules
    text = _re.sub(r"^---+$", "<hr/>", text, flags=_re.M)

    # Ordered lists (1. item) — use a distinct marker to avoid collision
    text = _re.sub(r"^\d+\. (.+)$", r"<oli>\1</oli>", text, flags=_re.M)
    text = _re.sub(r"((?:<oli>.*?</oli>\n?)+)", lambda m: "<ol>" + m.group(1).replace("<oli>", "<li>").replace("</oli>", "</li>") + "</ol>", text)

    # Unordered lists
    text = _re.sub(r"^[-*] (.+)$", r"<li>\1</li>", text, flags=_re.M)
    text = _re.sub(r"((?:<li>.*?</li>\n?)+)", r"<ul>\1</ul>", text)

    # Paragraphs: split by double newline
    parts = _re.split(r"\n{2,}", text)
    processed = []
    for block in parts:
        block = block.strip()
        if not block:
            continue
        if _re.match(r"^<(?:h[1-6]|ul|ol|pre|table|div|blockquote|hr)", block):
            processed.append(block)
        else:
            processed.append(f'<p>{block.replace(chr(10), "<br/>")}</p>')
    text = "\n".join(processed)

    # Restore code blocks
    for i, cb in enumerate(code_blocks):
        text = text.replace(f"\x00CODEBLOCK{i}\x00", cb)

    return _sanitize_html(text)


# Defaults (overridden by Settings)
_DEFAULT_TIMEOUT = 660


def _get_api_key(env):
    """The tenant's decrypted API key, or '' (Max plan). Usable without request."""
    encrypted_key = env["ir.config_parameter"].sudo().get_param(
        "bf_claude_chat.api_key_encrypted", "")
    from odoo.addons.bf_claude_chat.models.res_config_settings import (
        ResConfigSettings,
    )
    return ResConfigSettings._decrypt_api_key(env, encrypted_key)


def _get_settings():
    """Read Claude settings from ir.config_parameter."""
    ICP = request.env["ir.config_parameter"].sudo()
    api_key = _get_api_key(request.env)
    return {
        "enabled": ICP.get_param("bf_claude_chat.enabled", "True") == "True",
        "streaming": ICP.get_param("bf_claude_chat.streaming", "True") == "True",
        "model": ICP.get_param("bf_claude_chat.model", "sonnet"),
        "max_turns": int(ICP.get_param("bf_claude_chat.max_turns", "45")),
        "api_key": api_key,
        "tenant": ICP.get_param("bf_claude_chat.tenant", "pme"),
        "socket": request.env["bf.ai.bridge"].socket_path(),
        "timeout": int(ICP.get_param("bf_claude_chat.timeout", str(_DEFAULT_TIMEOUT))),
    }


def plan_usage(env, fresh=False):
    """Où en est le forfait Claude, demandé au pont.

    Partagé par le bureau et le téléphone. Le pont relève lui-même (le jeton
    du compte est sur l'hôte) et tient un cache : 5 min sans ↻, 15 s avec.
    Un locataire sur clé d'API paie au jeton : il n'a pas de forfait à
    montrer. Ne lève jamais : sans relevé, l'écran n'affiche pas de compteur.

    Réservé aux usagers internes : un usager du portail ne lit pas le
    forfait. 8 s d'attente au plus (le pont n'attend lui-même que 5 s
    Anthropic) : un relevé lent ne doit pas tenir un worker.
    """
    if not env.user._is_internal():
        return {"plan": False}
    # Seulement les fenêtres que la personne voit (configuration
    # et choix), et sur le compte qui paie SES tours (`user_id` : la bascule
    # de forfait est par usager ; un basculé voyait le forfait de l'instance).
    montrees = env.user._gen_meters_shown()
    cles = [k for k, m in (("five_hour", "session"), ("seven_day", "week")) if montrees[m]]
    if not cles:
        return {"plan": False}
    if _get_api_key(env):
        return {"plan": False, "api_key": True}
    try:
        data = env["bf.ai.bridge"].call(
            "/usage", {"tenant": env["bf.ai.bridge"].tenant(), "fresh": bool(fresh),
                       "user_id": env.user.id}, 8)
    except Exception:
        _logger.info("Gen : forfait non relevé", exc_info=True)
        return {"plan": True, "windows": [], "error": "unavailable"}
    fenetres = [
        {"key": f.get("key"), "utilization": f.get("utilization"),
         "resets_at": f.get("resets_at")}
        for f in (data.get("windows") or [])
        if f.get("key") in cles
        and isinstance(f.get("utilization"), (int, float))
    ]
    return {"plan": True, "windows": fenetres,
            "measured_at": data.get("measured_at") or False,
            "error": "unavailable" if data.get("error") and not fenetres else False}


# ── Streaming (Server-Sent Events) ──────────────────────────────────────────

# After this many consecutive streamed failures, a session's Claude thread is
# treated as poisoned: the next message forks a fresh thread instead of
# resuming the broken one. This is what fixes "brisé pour ce contexte".
_STREAM_FAIL_THRESHOLD = 2



def _question_sans_texte():
    """La question gardée quand la personne n'envoie qu'une pièce jointe.

    Elle s'affiche dans sa bulle ; Gen la reçoit suivie du texte de la pièce. Dans la
    langue de la personne, et la même que l'écran affiche en attendant.
    """
    return _("📎 Read the attachments.")

_SSE_HEADERS = [
    ("Cache-Control", "no-cache"),
    ("Connection", "keep-alive"),
    # Tell nginx / NPM not to buffer, so tokens reach the browser live.
    ("X-Accel-Buffering", "no"),
]


# A read-only follower waits this many half-seconds for the owning thread to
# save a turn the bridge has finished, over at most this many resumes.
_WATCH_POLLS = 20
_WATCH_ROUNDS = 12


def _sse_line(event, data):
    """Format one Server-Sent Events frame as bytes."""
    return (
        f"event: {event}\n"
        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    ).encode("utf-8")


def _sse_response(iterable):
    """Wrap a byte iterator in a streamed SSE response (no buffering)."""
    return Response(
        iterable,
        headers=_SSE_HEADERS,
        content_type="text/event-stream; charset=utf-8",
        direct_passthrough=True,
    )


def _viewer_full(session_id, turn_id):
    """Réponse courte d'un écran refusé : le tour continue sans lui.

    Sans ``final``, l'écran revient par /claude-chat/attach avec son attente
    croissante (gen_turn.js), et reprend le direct dès qu'une place se libère.
    """
    return _sse_response(iter([
        _sse_line("session", {"odoo_session_id": session_id}),
        _sse_line("gen_turn", {"turn_id": turn_id}),
        _sse_line("viewer_full", {"turn_id": turn_id}),
    ]))


def _conversation_privee(db_name, session_id):
    """Vrai si la conversation est privée (ou introuvable) : relu en base, sous un
    curseur neuf, au moment de demander le titre."""
    registry = Registry(db_name)
    with registry.cursor() as cr:
        env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
        session = env["claude.chat.session"].browse(session_id).exists()
        return not session or bool(session.gen_private)


def _generate_smart_title(db_name, session_id, fallback, user_msg, asst_resp, api_key, socket_path):
    """Background thread: call /generate-title and update session name.

    🔴 Une conversation
    privée ne demande JAMAIS de titre au pont (sa question et le début de la
    réponse partiraient vers le modèle hors du tour). Elle garde le titre tiré
    de la question de la personne, ou celui qu'elle a donné. Vérifié ici, le
    seul point par lequel passent les deux routes (`turns.py`, `send_message`),
    et à chaque appelant."""
    try:
        if _conversation_privee(db_name, session_id):
            return
        payload = {
            "user_message": user_msg[:300],
            "assistant_response": asst_resp[:300],
        }
        if api_key:
            payload["api_key"] = api_key
        data = transport.post(socket_path, "/generate-title", payload, 20)
        title = data.get("title", "").strip()
        if not title:
            return
        # Open a new DB cursor (standard Odoo pattern for async writes)
        registry = Registry(db_name)
        with registry.cursor() as cr:
            env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
            session = env["claude.chat.session"].browse(session_id)
            if session.exists() and session.name == fallback \
                    and not session.name_manual:
                session.write({"name": title})
    except Exception:
        _logger.warning("Smart title generation failed", exc_info=True)


def _validated_context_ref(env, context):
    """(model, res_id) from the client-supplied page context, or (None, None).

    Single choke-point for the access check. It used to live only in the
    "new session" branch of send_message, while the block that actually ships
    the value to the bridge re-derived it from the raw payload and gated on
    nothing but ``model in env`` — so every message on an EXISTING session
    forwarded whatever model/res_id the caller typed. The bridge resolves that
    reference with its own credentials, so an unchecked pair is a way to have
    records summarised that the caller cannot read.

    Enforces the CALLER's access (ACL + record rules + multi-company) before the
    reference is trusted anywhere. Returns (None, None) on anything unusable.
    """
    if not context or not isinstance(context, dict):
        return None, None
    model = str(context.get("model", ""))[:64]
    try:
        res_id = int(context["res_id"]) if context.get("res_id") else 0
    except (TypeError, ValueError):
        return None, None
    if not model or not res_id or model not in env:
        return None, None
    try:
        record = env[model].browse(res_id)
        if not record.exists():
            return None, None
        record.check_access("read")
    except Exception:
        _logger.debug(
            "claude chat: refused unvalidated context %s/%s", model, res_id,
        )
        return None, None
    return model, res_id


def _resolve_persona_summary(env, model, res_id):
    """Look up the persona summary for a record, if bf_persona is installed.

    Resolves the partner from the record (directly when model is res.partner,
    via the standard partner_id field otherwise), then returns the persona's
    claude_context_summary. Silent on any failure so chat stays responsive.
    """
    if not model or not res_id or "contact.persona" not in env or model not in env:
        return ""
    # The persona is read in sudo below: without its role, the caller would get
    # through Gen what the persona form itself refuses them.
    if not env.user.has_group("bf_persona.group_persona_user"):
        return ""
    try:
        # Enforce the CALLER's read access on the record before any sudo, so a
        # crafted context (arbitrary model/res_id) cannot surface a record the
        # user is not allowed to see (record rules + multi-company).
        record = env[model].browse(res_id)
        if not record.exists():
            return ""
        record.check_access("read")
        partner_id = None
        if model == "res.partner":
            partner_id = res_id
        else:
            partner_field = record._fields.get("partner_id")
            if partner_field and partner_field.type == "many2one" \
                    and partner_field.comodel_name == "res.partner":
                partner_id = record.sudo().partner_id.id
        if not partner_id:
            return ""
        persona = env["contact.persona"].sudo().search(
            [("partner_id", "=", partner_id)], limit=1,
        )
        return persona.claude_context_summary or ""
    except Exception:
        _logger.debug("Persona lookup failed for %s/%s", model, res_id, exc_info=True)
        return ""


def _attach_steering(env, bridge_payload, ctx_model=None, door=None):
    """Compose the user's steering instructions into the bridge payload.

    Global instructions apply to every conversation, so this runs even when the
    user is not on a record and ``bridge_payload`` has no context yet. Silent on
    failure: a broken instruction must never cost the user their message.

    La porte de la conversation passe en tête, et les consignes
    des usagers se rangent dans ce qui reste du plafond, coupées sur une
    frontière de consigne comme avant.
    """
    Instruction = env["claude.chat.instruction"]
    door_lines = []
    if door:
        try:
            door_lines = door._steering_lines()
        except Exception:
            _logger.debug("Door steering failed for door %s", door.id, exc_info=True)
            door_lines = []
        door_lines, _dropped = Instruction._fit_lines(door_lines, STEERING_MAX_CHARS)
    budget = STEERING_MAX_CHARS
    if door_lines:
        budget -= Instruction._block_size(door_lines) + 1
    try:
        block = Instruction._build_prompt_block(ctx_model, max_chars=budget) \
            if budget > 0 else ""
    except Exception:
        _logger.debug("Steering lookup failed for %s", ctx_model, exc_info=True)
        block = ""
    block = "\n".join(door_lines + ([block] if block else []))
    if not block:
        return
    bridge_payload.setdefault("context", {})["steering"] = block[:STEERING_MAX_CHARS]


def _attach_identity(env, bridge_payload, door=None):
    """Compose the personality of Gen on this instance into the bridge payload.

    An administrator writes it once in Settings > Gen; it travels as
    ``identity`` in the context and the bridge renders it before the steering
    block. Tone only: nothing in it can widen what Gen may do, the tenant
    prompt on the bridge keeps that. Silent on failure, like the steering: a
    broken setting must never cost the user their message.

    La présentation d'une porte REMPLACE la personnalité de
    l'instance pour les conversations de cette porte. Les deux ensemble
    donneraient deux noms à Gen.
    """
    text = ""
    if door:
        try:
            text = door._presentation_text()
        except Exception:
            _logger.debug("Door presentation failed for door %s", door.id,
                          exc_info=True)
            text = ""
    try:
        if not text:
            text = env["ir.config_parameter"].sudo().get_param(
                "bf_claude_chat.personality", "")
    except Exception:
        _logger.debug("Personality lookup failed", exc_info=True)
        return
    text = (text or "").strip()
    if not text:
        return
    bridge_payload.setdefault("context", {})["identity"] = text[:PERSONALITY_MAX_CHARS]


# How long one person's writing guidance may be once it reaches the bridge. It
# is a short sentence (pronouns are capped at 40 characters where they are
# typed); the cap only bounds what a future version of the text could send.
PERSON_GUIDANCE_MAX_CHARS = 300


def _person_guidance(partner):
    """The writing guidance of a person, or "" when nothing can say it.

    Written by ``bf_preferred_name`` (``res.partner._bf_writing_guidance``):
    the pronouns the person gave and how to make words agree, epicene when
    nothing was given. Looked up by name so that Gen does not depend on that
    module; without it, nothing travels and the tenant prompt applies alone.
    """
    guidance = getattr(partner, "_bf_writing_guidance", None) if partner else None
    if not guidance:
        return ""
    try:
        return (guidance() or "")[:PERSON_GUIDANCE_MAX_CHARS]
    except Exception:
        _logger.debug("Writing guidance failed for partner %s", partner.id, exc_info=True)
        return ""


# Where the person of a record is, in order: most records name their contact
# ``partner_id``; an employee has none and names the person ``work_contact_id``.
PERSON_GUIDANCE_PARTNER_FIELDS = ("partner_id", "work_contact_id")


def _attach_person_guidance(env, bridge_payload):
    """Tell Gen how to write about the connected user and about the contact.

    Two lines, both optional: ``user_writing`` (the person Gen writes for,
    so that « je suis ravi·e » agrees) and ``contact_writing`` (the person of
    the record in context, persona or not). The record is the one already
    validated into the payload (``_validated_context_ref``), read with the
    caller's rights: a record they cannot read gives nothing. Its person is
    the record itself for a contact, else the first of
    ``PERSON_GUIDANCE_PARTNER_FIELDS`` it has. Silent on failure, like the
    identity.
    """
    ctx = bridge_payload.get("context") or {}
    lines = {}
    lines["user_writing"] = _person_guidance(env.user.partner_id)
    model, res_id = ctx.get("model"), ctx.get("res_id")
    if model and res_id and model in env:
        try:
            record = env[model].browse(res_id)
            if record.exists():
                record.check_access("read")
                partner = record if model == "res.partner" else None
                if partner is None:
                    for name in PERSON_GUIDANCE_PARTNER_FIELDS:
                        field = record._fields.get(name)
                        if field and field.type == "many2one" and field.comodel_name == "res.partner":
                            partner = record[name]
                            break
                if partner and partner != env.user.partner_id:
                    partner.check_access("read")
                    lines["contact_writing"] = _person_guidance(partner)
        except Exception:
            _logger.debug("Contact guidance failed for %s/%s", model, res_id, exc_info=True)
    lines = {key: value for key, value in lines.items() if value}
    if lines:
        bridge_payload.setdefault("context", {}).update(lines)


# Directive sent on the user's behalf the first time the panel opens on a
# record. It is stored as an internal message: Claude sees it, the panel does
# not render it, so the conversation opens straight on the briefing.
AUTO_BRIEF_PROMPT = (
    "Mets-moi en contexte sur la fiche que je regarde. Lis-la, parcours son fil "
    "de discussion et sa derniere activite, puis reponds en deux blocs courts : "
    "« Situation » (ou en est ce dossier, en trois puces au maximum) puis "
    "« Prochaines actions » (une a trois actions concretes). Va droit au but, "
    "pas de preambule, pas de rappel de ce que je vois deja a l'ecran."
)


def usage_vals(payload):
    """Map the bridge's usage block onto message fields.

    Returns an empty dict when the bridge reports nothing, so an older bridge
    (or a failed turn) simply stores no counters instead of zeros that would
    look like a free answer.
    """
    u = (payload or {}).get("usage") or {}
    if not isinstance(u, dict) or not u:
        return {}
    return {
        "input_tokens": int(u.get("input_tokens") or 0),
        "output_tokens": int(u.get("output_tokens") or 0),
        "cache_read_tokens": int(u.get("cache_read_tokens") or 0),
        "cache_write_tokens": int(u.get("cache_write_tokens") or 0),
        "cost_usd": float(u.get("cost_usd") or 0.0),
        "duration_ms": int(u.get("duration_ms") or 0),
    }


def settings_auto_brief(icp):
    """True when the proactive brief is enabled (default on)."""
    return icp.get_param("bf_claude_chat.auto_brief", "True") == "True"


# Plafond d'un « Envoyer vers Gen » groupé depuis le bureau : une
# conversation et un tour par fiche. La
# valeur vit sur le modèle (`_send_to_gen_max`), qui sert aussi de sonde de
# capacité à la boîte de bf_email_management.
def _send_to_gen_max(env):
    return env["claude.chat.session"]._send_to_gen_max()

# Un fil qui a échoué en série repart de zéro plutôt que d'être repris. Le
# téléphone a toujours compté trois échecs, le flux du bureau deux
# (`_STREAM_FAIL_THRESHOLD`) : le tour d'arrière-plan garde le seuil du
# téléphone, dont il vient.
_BACKGROUND_FAIL_THRESHOLD = 3


def launch_background_turn(env, session, question, settings, *, internal=False,
                           session_was_new=False):
    """Pose ``question`` dans ``session`` et lance le tour en arrière-plan.

    Le fil de `controllers/turns.py` : il écrit l'avancement dans le
    message « en cours », survit au processus qui l'a lancé (le cron s'y
    rattache) et reprend seul une fin propre du pont. Personne n'a besoin
    d'écouter. Partagé par le téléphone (`mobile_api.ask`) et le
    bouton « Envoyer vers Gen » du bureau, qui doivent faire
    exactement la même chose.

    ``session`` appartient déjà à ``env.user`` : c'est à l'appelant de l'avoir
    vérifié. ⚠️ La transaction de l'appelant est COMMISE ici : le fil cherche
    le message en base dès son départ.
    """
    user = env.user
    Session = env["claude.chat.session"]
    Message = env["claude.chat.message"]
    Message.create({
        "session_id": session.id, "role": "user", "content": question,
        # La consigne de départ ne s'affiche pas, comme au bureau.
        "internal": bool(internal),
    })
    # sudo : les champs du tour ne s'écrivent que côté serveur
    # (`TURN_FIELDS`), et la session appartient à cet usager.
    pending = Message.sudo().create({
        # `content` est requis : un point d'attente, remplacé au fil du flux.
        "session_id": session.id, "role": "assistant", "content": "…",
        "state": "pending",
    })

    claude_sid = session.claude_session_id or None
    if claude_sid and session.stream_fail_count >= _BACKGROUND_FAIL_THRESHOLD:
        claude_sid = None

    payload = {
        "session_id": claude_sid,
        "message": question,
        "user_name": user.name,
        "user_id": user.id,
        "user_email": user.email or "",
        "model": settings["model"],
        "max_turns": settings["max_turns"],
        "tenant": settings["tenant"],
    }
    # La fiche de la conversation, à chaque tour, comme au bureau.
    fiche_model = session.res_model if session.res_model and session.res_id else None
    if fiche_model:
        fiche_model, fiche_id = _validated_context_ref(
            env, {"model": session.res_model, "res_id": session.res_id})
    if fiche_model:
        base = env["ir.config_parameter"].sudo().get_param("web.base.url") or ""
        payload["context"] = {
            "model": fiche_model, "res_id": fiche_id,
            "display_name": Session._record_title(fiche_model, fiche_id),
            "view_type": "form",
            "url": "%s/odoo/%s/%s" % (base, fiche_model, fiche_id),
        }
        persona = _resolve_persona_summary(env, fiche_model, fiche_id)
        if persona:
            payload["context"]["persona_summary"] = persona[:2000]
    # La porte de la conversation, relue avec les droits de l'usager.
    door = env["claude.chat.door"]._door_of(session)
    _attach_identity(env, payload, door)
    _attach_person_guidance(env, payload)
    _attach_steering(env, payload, fiche_model, door)

    # La clé d'API n'est pas stockée : le fil la relit au départ.
    reglages = turns.turn_settings(env)
    # Conversation privée, et jeton si la fiche est sensible.
    # Avant `turn_payload` : le jeton voyage dans la charge.
    gen_sensitive.preparer_tour(env, session, pending, payload)
    pending.sudo().write({
        "turn_key": turns.new_turn_key(env.cr.dbname, pending.id),
        "turn_payload": json.dumps(payload),
        "runner_heartbeat": fields.Datetime.now(),
    })
    # Le fil doit démarrer APRÈS l'écriture, sinon il cherche un message que
    # personne ne voit encore.
    env.cr.commit()
    turns.start_runner(
        env.cr.dbname, pending.id, settings["socket"], settings["timeout"],
        max_continue=reglages["auto_continue"],
        wall_seconds=reglages["wall_seconds"], session_was_new=session_was_new,
    )
    return pending


class ClaudeChatController(http.Controller):

    @http.route("/claude-chat/send", type="json", auth="user", methods=["POST"])
    def send_message(self, session_id=None, message="", context=None, internal=False,
                     attachment_ids=None, door_id=None):
        """Send a message to Claude via the bridge service.

        ``door_id`` ne vaut que pour une conversation neuve ; une
        conversation existante garde la porte par laquelle elle a été ouverte.
        """
        settings = _get_settings()

        if not settings["enabled"]:
            return {"error": "Claude AI is disabled. An administrator can enable it in Settings."}

        if not message.strip() and attachment_ids and not internal:
            message = _question_sans_texte()
        if not message.strip():
            return {"error": "Empty message"}
        try:
            pieces, textes = _pieces.pieces_du_tour(
                request.env, [] if internal else (attachment_ids or []))
        except _pj.PieceRefusee as refus:
            return {"error": str(refus), "attachment_ids": refus.ids}

        user = request.env.user

        # Rate limiting: max 30 requests per minute per user
        if not _check_rate_limit(user.id):
            return {"error": "Trop de requetes. Veuillez patienter avant de reessayer."}
        Session = request.env["claude.chat.session"]
        Message = request.env["claude.chat.message"]

        # Resolve the page context ONCE, access-checked, for both the session
        # record and the bridge payload below.
        ctx_model, ctx_res_id = _validated_context_ref(request.env, context)

        # Find or create Odoo session
        if session_id:
            session = Session.browse(int(session_id))
            if not session.exists() or session.user_id != user:
                return {"error": "Session not found"}
            # Une conversation archivée à laquelle on reparle (lien
            # du courriel quotidien, écran resté ouvert) revient dans la liste
            # plutôt que de recevoir des tours invisibles.
            if not session.active:
                session.active = True
            if not internal:
                session._door_take_first_question()
        else:
            vals = {"name": "New Chat", "user_id": user.id}
            if door_id:
                door = request.env["claude.chat.door"]._visible(door_id)
                if not door:
                    return {"error": "Door not found"}
                vals["door_id"] = door.id
            if ctx_model and ctx_res_id:
                vals["res_model"] = ctx_model
                vals["res_id"] = ctx_res_id
            session = Session.create(vals)
        door = request.env["claude.chat.door"]._door_of(session)

        # Save user message
        question = Message.create({
            "session_id": session.id,
            "role": "user",
            "content": message.strip(),
            "internal": bool(internal),
        })

        # Build bridge payload with settings
        bridge_payload = {
            "session_id": session.claude_session_id or None,
            "message": _pj.message_pour_gen(message.strip(), textes),
            "user_name": user.name,
            "user_id": user.id,
            "user_email": user.email or "",
            "model": settings["model"],
            "max_turns": settings["max_turns"],
            "tenant": settings["tenant"],
        }
        if settings["api_key"]:
            bridge_payload["api_key"] = settings["api_key"]

        # Pass Odoo page context if provided. model/res_id travel ONLY when
        # _validated_context_ref cleared them for this caller; the cosmetic
        # fields are always safe to forward.
        if context and isinstance(context, dict):
            bridge_payload["context"] = {
                "display_name": str(context.get("display_name", ""))[:200],
                "view_type": str(context.get("view_type", ""))[:20],
                "url": str(context.get("url", ""))[:500],
            }
            if ctx_model and ctx_res_id:
                bridge_payload["context"]["model"] = ctx_model
                bridge_payload["context"]["res_id"] = ctx_res_id
                persona_summary = _resolve_persona_summary(
                    request.env, ctx_model, ctx_res_id,
                )
                if persona_summary:
                    bridge_payload["context"]["persona_summary"] = persona_summary[:2000]

        _attach_identity(request.env, bridge_payload, door)
        _attach_person_guidance(request.env, bridge_payload)
        _attach_steering(
            request.env, bridge_payload,
            bridge_payload.get("context", {}).get("model"), door,
        )
        # Sans flux, pas de message en cours, donc pas de jeton ;
        # la conversation devient privée quand même.
        gen_sensitive.preparer_tour(request.env, session, None, bridge_payload)

        # Call bridge service via Unix socket
        try:
            data = transport.post(
                settings["socket"], "/chat", bridge_payload,
                settings["timeout"],
            )
        except socket.timeout:
            _logger.error("Bridge service timed out")
            return {"error": "Claude is taking too long to respond. Please try again."}
        except (ConnectionRefusedError, FileNotFoundError):
            _logger.error("Bridge service unreachable at %s", settings["socket"])
            return {"error": "Claude service is unavailable. Please contact your administrator."}
        except Exception:
            _logger.exception("Bridge service error")
            return {"error": "An unexpected error occurred."}

        # Rattachées seulement une fois le pont joint. Avant, un pont muet
        # les laissait rattachées à une question restée sans réponse, et l'écran les
        # rendait comme prêtes : l'envoi suivant recevait « introuvable ».
        _pieces.rattacher(pieces, question)

        # Une conversation qui a reçu la consigne de fermeture peut
        # encore écrire la balise ici ; elle ne s'enregistre jamais, même quand
        # la réponse ne contenait qu'elle.
        verdict = None
        if isinstance(data.get("response"), str):
            propre, verdict = strip_closure(data["response"])
            data["response"] = propre.strip() or "(No response)"

        # Update session with Claude's session ID
        if data.get("session_id") and data["session_id"] != session.claude_session_id:
            session.write({"claude_session_id": data["session_id"]})

        # Auto-title on first exchange: set fallback immediately, then try smart title
        # (never for a private conversation: see _generate_smart_title).
        if session.name == "New Chat" and data.get("response"):
            fallback = message.strip()[:60]
            if len(message.strip()) > 60:
                fallback += "..."
            session.write({"name": fallback})

            # Fire background thread to generate a smart title
            db_name = request.env.cr.dbname
            session_id = session.id
            api_key = settings.get("api_key", "")
            socket_path = settings["socket"]
            user_msg = message.strip()
            asst_resp = data.get("response", "")
            if not session.sudo().gen_private:
                threading.Thread(
                    target=_generate_smart_title,
                    args=(db_name, session_id, fallback, user_msg, asst_resp, api_key, socket_path),
                    daemon=True,
                ).start()

        # Save assistant message
        assistant_msg = Message.create({
            "session_id": session.id,
            "role": "assistant",
            "content": data.get("response", "(No response)"),
            **usage_vals(data),
        })
        # Le chemin sans flux est un tour comme un autre. Sans cette
        # écriture, une conversation tenue ainsi passait à « dort » au bout de
        # deux jours et la liste ne la remontait plus.
        cvals = session._closure_vals(verdict)
        session.sudo().write(cvals)
        # La réponse garde le jugement de son tour.
        mvals = session._closure_message_vals(cvals)
        if mvals:
            assistant_msg.sudo().write(mvals)

        return {
            "session_id": session.id,
            "claude_session_id": data.get("session_id"),
            "response": data.get("response", "(No response)"),
            "message_id": assistant_msg.id,
            "session_name": session.name,
        }

    @http.route("/claude-chat/stream", type="http", auth="user", methods=["POST"],
                csrf=False)
    def stream_message(self, **kw):
        """Start a turn and stream it live.

        The turn is owned by a worker thread (``controllers/turns.py``) that
        writes the answer into a pending message as it comes. This response is
        only its first viewer: if the browser leaves, the thread carries on and
        saves, and the screen comes back through ``/claude-chat/attach``.
        Uses type=http because json routes cannot stream. CSRF is off but a
        custom header (set by our fetch, which a cross-site form cannot set) is
        required on top of auth=user.
        """
        # CSRF-equivalent gate.
        if request.httprequest.headers.get("X-Claude-Stream") != "1":
            return _sse_response([_sse_line("error", {
                "response": "Bad request.", "reason": "cli_error", "interrupted": False,
            })])

        settings = _get_settings()
        try:
            data_in = json.loads(request.httprequest.get_data() or b"{}")
        except Exception:
            data_in = {}
        session_id = data_in.get("session_id")
        message = (data_in.get("message") or "").strip()
        internal = bool(data_in.get("internal"))
        context = data_in.get("context")
        client_token = turns.valid_client_token(data_in.get("client_token"))
        piece_ids = data_in.get("attachment_ids") or []
        door_id = data_in.get("door_id")
        user = request.env.user

        def _err(msg, reason="cli_error"):
            return _sse_response([_sse_line("error", {
                "response": msg, "reason": reason, "interrupted": False,
            })])

        # When streaming is disabled the client falls back to /claude-chat/send.
        if not settings["enabled"] or not settings.get("streaming", True):
            return _err("Le mode streaming est désactivé.", "disabled")
        # Une pièce seule, sans question, est une demande de lecture.
        if not message and piece_ids and not internal:
            message = _question_sans_texte()
        if not message:
            return _err("Message vide.")

        Session = request.env["claude.chat.session"]
        Message = request.env["claude.chat.message"]

        # The same question sent again after a cut (the screen never learned
        # its turn id) finds its turn instead of starting a second one.
        if client_token:
            known = Message.search([
                ("client_token", "=", client_token), ("user_id", "=", user.id),
            ], limit=1)
            if known:
                return self._follow_capped(known)

        if not _check_rate_limit(user.id):
            return _err("Trop de requêtes. Veuillez patienter avant de réessayer.",
                        "rate_limit")

        # Contexte de page résolu UNE fois, contrôle d'accès inclus, pour
        # l'enregistrement de session ET la charge utile passerelle plus bas.
        ctx_model, ctx_res_id = _validated_context_ref(request.env, context)

        # Les pièces sont contrôlées AVANT de toucher quoi que ce soit — ni
        # conversation créée, ni conversation archivée rouverte, ni question sans
        # réponse. Une pièce refusée reste en attente, et l'écran marque les siennes.
        try:
            pieces, textes = _pieces.pieces_du_tour(request.env, [] if internal else piece_ids)
        except _pj.PieceRefusee as refus:
            return _sse_response([_sse_line("error", {
                "response": str(refus), "reason": "attachment", "interrupted": False,
                "attachment_ids": refus.ids,
            })])

        # Find or create the Odoo session (same policy as send_message).
        if session_id:
            session = Session.browse(int(session_id))
            if not session.exists() or session.user_id != user:
                return _err("Session introuvable.")
            # Une conversation archivée à laquelle on reparle (lien
            # du courriel quotidien, écran resté ouvert) revient dans la liste
            # plutôt que de recevoir des tours invisibles.
            if not session.active:
                session.active = True
            # One turn at a time per conversation. On 2026-09-14 two
            # « Continue » typed while the first turn was still running each
            # started a second CLI on the same Claude session, and both saved
            # « (No response) ». The new question follows the running turn.
            running = Message.search([
                ("session_id", "=", session.id), ("role", "=", "assistant"),
                ("state", "=", "pending"),
            ], order="id desc", limit=1)
            if running and not running.sudo().turn_key:
                # A turn from before detached turns can never be re-attached.
                running.sudo().write({"state": "error", "end_reason": "orphan"})
                running = Message.browse()
            if running:
                return self._follow_capped(running, busy=True)

        # La première vraie question d'une conversation ouverte
        # par une porte la titre, comme celle d'une conversation neuve.
        premiere_question = bool(session_id) and not internal \
            and session._door_take_first_question()

        if not session_id:
            vals = {"name": "New Chat", "user_id": user.id}
            if door_id:
                door = request.env["claude.chat.door"]._visible(door_id)
                if not door:
                    return _err("Porte introuvable.")
                vals["door_id"] = door.id
            if ctx_model and ctx_res_id:
                vals["res_model"] = ctx_model
                vals["res_id"] = ctx_res_id
                # La consigne de départ (« Mets-moi en contexte… »)
                # faisait le titre de TOUTES les conversations ouvertes sur une
                # fiche. Le nom de la fiche le fait maintenant.
                if internal:
                    vals["name"] = Session._record_title(ctx_model, ctx_res_id) or "New Chat"
            session = Session.create(vals)

        question = Message.create({
            "session_id": session.id, "role": "user", "content": message,
            "internal": bool(internal),
        })
        _pieces.rattacher(pieces, question)

        # Anti-poison: a Claude thread that keeps failing gets forked, not
        # resumed, so a heavy record stops being "brisé pour ce contexte".
        claude_sid = session.claude_session_id or None
        forked = bool(claude_sid) and session.stream_fail_count >= _STREAM_FAIL_THRESHOLD
        if forked:
            claude_sid = None

        bridge_payload = {
            "session_id": claude_sid,
            # Le TEXTE des pièces suit la question, et passe donc par le
            # masque des noms comme elle. Le message gardé à l'écran reste la question,
            # et `question` la porte seule pour le titre de la conversation.
            "message": _pj.message_pour_gen(message, textes),
            "question": message,
            "user_name": user.name,
            "user_id": user.id,
            "user_email": user.email or "",
            "model": settings["model"],
            "max_turns": settings["max_turns"],
            "tenant": settings["tenant"],
        }
        # model/res_id ne partent QUE si _validated_context_ref les a validés
        # pour cet appelant ; les champs cosmétiques sont toujours sûrs.
        if context and isinstance(context, dict):
            bridge_payload["context"] = {
                "display_name": str(context.get("display_name", ""))[:200],
                "view_type": str(context.get("view_type", ""))[:20],
                "url": str(context.get("url", ""))[:500],
            }
            if ctx_model and ctx_res_id:
                bridge_payload["context"]["model"] = ctx_model
                bridge_payload["context"]["res_id"] = ctx_res_id
                persona_summary = _resolve_persona_summary(
                    request.env, ctx_model, ctx_res_id,
                )
                if persona_summary:
                    bridge_payload["context"]["persona_summary"] = persona_summary[:2000]

        door = request.env["claude.chat.door"]._door_of(session)
        _attach_identity(request.env, bridge_payload, door)
        _attach_person_guidance(request.env, bridge_payload)
        _attach_steering(
            request.env, bridge_payload,
            bridge_payload.get("context", {}).get("model"), door,
        )

        # sudo: turn fields are written by the server only (TURN_FIELDS), and
        # the session was checked against this user above.
        pending = Message.sudo().create({
            # `content` is required: a placeholder, replaced as the turn streams.
            "session_id": session.id, "role": "assistant", "content": "…",
            "state": "pending", "client_token": client_token or False,
        })
        reglages = turns.turn_settings(request.env)
        # Conversation privée, et jeton de tour si la fiche est
        # sensible. Avant `turn_payload` : le jeton voyage dans la charge.
        gen_sensitive.preparer_tour(request.env, session, pending, bridge_payload)
        pending.sudo().write({
            "turn_key": turns.new_turn_key(request.env.cr.dbname, pending.id),
            "turn_payload": json.dumps(bridge_payload),
            "runner_heartbeat": odoo.fields.Datetime.now(),
        })
        # The thread must start AFTER the commit, or it looks for a message
        # nobody can see yet.
        request.env.cr.commit()

        # Le tour part dans tous les cas ; seul l'écran attend une place.
        slot = viewer_slots.acquire(request.env, request.env.cr.dbname)
        listener = turns.Listener() if slot else turns._NullListener()
        turns.start_runner(
            request.env.cr.dbname, pending.id, settings["socket"], settings["timeout"],
            listener=listener, max_continue=reglages["auto_continue"],
            wall_seconds=reglages["wall_seconds"],
            session_was_new=not session_id or premiere_question,
        )
        odoo_session_id = session.id
        turn_id = pending.id
        if not slot:
            return _viewer_full(odoo_session_id, turn_id)

        def _stream():
            yield _sse_line("session", {"odoo_session_id": odoo_session_id})
            yield _sse_line("gen_turn", {"turn_id": turn_id})
            if forked:
                yield _sse_line("notice", {
                    "text": "Nouvelle conversation démarrée : le fil précédent restait bloqué.",
                })
            yield from listener.iterate()

        return _sse_response(viewer_slots.held(slot, _stream()))

    def _follow_capped(self, message, busy=False):
        """``_follow`` sous le plafond des écrans en direct.

        Un tour fini passe sans place : sa réponse part d'un bloc. Un tour en
        cours sans place libre rend la main tout de suite ; si son fil est
        mort, le cron de reprise le relève sans écran.
        """
        if message.sudo().state != "pending":
            return _sse_response(self._follow(message, busy=busy))
        slot = viewer_slots.acquire(request.env, request.env.cr.dbname)
        if not slot:
            return _viewer_full(message.sudo().session_id.id, message.id)
        return _sse_response(viewer_slots.held(slot, self._follow(message, busy=busy)))

    def _follow(self, message, busy=False):
        """Stream a turn that is already running, or its saved result.

        Three cases. The turn is over: its saved content, in one ``final``
        event. Its thread is alive (fresh heartbeat): what the bridge still
        holds for it, replayed from the start, after a ``snapshot`` of what
        earlier automatic resumes wrote. Its thread is dead (worker recycled,
        Odoo restarted): this worker takes it over and streams its own thread.
        """
        env = request.env
        message = message.sudo()
        db_name = env.cr.dbname
        socket_path = env["bf.ai.bridge"].socket_path()
        try:
            timeout = int(env["ir.config_parameter"].sudo().get_param(
                "bf_claude_chat.timeout", str(_DEFAULT_TIMEOUT)))
        except (TypeError, ValueError):
            timeout = _DEFAULT_TIMEOUT
        tenant = env["ir.config_parameter"].sudo().get_param("bf_claude_chat.tenant", "pme")
        message_id = message.id
        session_id = message.session_id.id
        head = [_sse_line("session", {"odoo_session_id": session_id}),
                _sse_line("gen_turn", {"turn_id": message_id})]
        if busy:
            head.append(_sse_line("busy", {"turn_id": message_id}))

        def _final_line(msg):
            return _sse_line("final", {
                "message_id": msg.id,
                "content": msg.content if msg.content != "…" else "",
                "state": msg.state,
                "end_reason": msg.end_reason or "",
                # Comment ce tour est parti. Un tour DÉJÀ fini n'a plus
                # d'événement `masque` à relayer : l'écran le lit ici.
                "masque": msg.masque or "",
                "masque_constate": msg.masque_constate,
                # L'écran qui suivait le tour lit le verdict ici.
                "closure": msg.session_id._closure_payload(),
                "usage": usage_shown(usage_vals({"usage": {
                    "input_tokens": msg.input_tokens,
                    "output_tokens": msg.output_tokens,
                    "cache_read_tokens": msg.cache_read_tokens,
                    "cache_write_tokens": msg.cache_write_tokens,
                    "cost_usd": msg.cost_usd,
                    "duration_ms": msg.duration_ms,
                }}), msg.session_id.user_id._gen_meters_shown()),
            })

        def _snapshot_line(msg):
            try:
                tools = json.loads(msg.tool_log or "[]")
            except ValueError:
                tools = []
            attempt = msg.auto_continue_count or 0
            content = msg.content if msg.content != "…" else ""
            return _sse_line("snapshot", {
                "text": (content or "")[:msg.prefix_len or 0],
                "tools": [t for t in tools if isinstance(t, dict)
                          and t.get("attempt", 0) < attempt],
                "attempt": attempt,
            })

        if message.state != "pending":
            return iter(head + [_final_line(message)])

        STALE = message.STALE_SECONDS
        reglages = turns.turn_settings(env)
        turn_key = message.turn_key
        snapshot = _snapshot_line(message)
        # 🔴 Lu MAINTENANT, pas dans le générateur. Le générateur d'une
        # réponse en flux tourne APRÈS la fermeture du curseur de la requête : y toucher
        # un enregistrement lève, et la réponse s'arrêtait juste après `snapshot` — le
        # suiveur ne recevait plus une seule trame du pont. Même raison que `snapshot`
        # juste au-dessus, et que les curseurs à part des sondages plus bas.
        cadenas_depart = (message.masque or "", message.masque_constate)

        def _take_over():
            # Nobody writes this turn any more: this worker becomes its owner.
            listener = turns.Listener()
            turns.start_runner(
                db_name, message_id, socket_path, timeout, attach=True,
                listener=listener, max_continue=reglages["auto_continue"],
                wall_seconds=reglages["wall_seconds"],
            )
            with Registry(db_name).cursor() as cr:
                fresh = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})[
                    "claude.chat.message"].browse(message_id)
                line = _snapshot_line(fresh)
            yield line
            yield from listener.iterate()

        if turns.claim(db_name, message_id, STALE):
            def _owned():
                yield from head
                yield from _take_over()
            return _owned()

        def _watch():
            # Read-only follower while the owning thread lives: it saves, we
            # show. The moment it stops giving signs of life, we take over.
            yield from head
            yield snapshot
            key = turn_key
            # Le cadenas de cet écran-ci, parti de ce que la base portait
            # DÉJÀ (il se rattache en cours de tour), et qui ne remonte jamais ensuite.
            cadenas_vu = turns.CadenasSuivi(cadenas_depart)
            for _round in range(_WATCH_ROUNDS):
                try:
                    chunks = transport.stream(socket_path, "/chat-attach", {
                        "turn_key": key, "tenant": tenant, "offset": 0}, timeout)
                    # Le suiveur filtre comme le fil, sinon la
                    # balise de fermeture arrive à l'écran qui revient.
                    filtre = ClosureFilter()
                    for frame, events in turns.relay_frames(chunks):
                        yield from turns.cleaned_frames(frame, events, filtre.feed,
                                                        cadenas_vu)
                except Exception:
                    _logger.info("Gen : rattachement au pont interrompu", exc_info=True)
                # The bridge turn is over (or gone): wait for the owner to save
                # it, or to start the automatic resume under a new key.
                for _i in range(_WATCH_POLLS):
                    time.sleep(0.5)
                    with Registry(db_name).cursor() as cr:
                        fresh = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})[
                            "claude.chat.message"].browse(message_id)
                        final = _final_line(fresh) if fresh.state != "pending" else None
                        fresh_key = fresh.turn_key
                        resume = _sse_line("resume", {
                            "attempt": fresh.auto_continue_count,
                            "reason": fresh.end_reason or ""})
                    if final:
                        yield final
                        return
                    if fresh_key != key:
                        key = fresh_key
                        yield resume
                        break
                    if turns.claim(db_name, message_id, STALE):
                        yield from _take_over()
                        return
                else:
                    return  # still pending, same key: let the screen come back

        return _watch()

    @http.route("/claude-chat/attach", type="http", auth="user", methods=["POST"],
                csrf=False)
    def attach_turn(self, **kw):
        """Come back to a turn: after a cut, a page reload, or on another screen."""
        if request.httprequest.headers.get("X-Claude-Stream") != "1":
            return _sse_response([_sse_line("error", {
                "response": "Bad request.", "reason": "cli_error", "interrupted": False,
            })])
        settings = _get_settings()
        if not settings["enabled"]:
            return _sse_response([_sse_line("error", {
                "response": "", "reason": "disabled", "interrupted": False,
            })])
        # Its own bucket: a screen coming back after a cut must not use up the
        # questions of the minute, nor hammer the server while Odoo restarts.
        if not _check_rate_limit(f"attach:{request.env.user.id}"):
            return _sse_response([_sse_line("error", {
                "response": "", "reason": "rate_limit", "interrupted": False,
            })])
        try:
            data_in = json.loads(request.httprequest.get_data() or b"{}")
        except Exception:
            data_in = {}
        Message = request.env["claude.chat.message"]
        message = Message.browse()
        try:
            turn_id = int(data_in.get("turn_id") or 0)
        except (TypeError, ValueError):
            turn_id = 0
        if turn_id:
            message = Message.browse(turn_id).exists()
        elif turns.valid_client_token(data_in.get("client_token")):
            message = Message.search([
                ("client_token", "=", data_in["client_token"]),
                ("user_id", "=", request.env.user.id),
            ], limit=1)
        # sudo: a turn of someone else is invisible to the caller, and reading
        # its session would raise instead of answering « not found ».
        if (not message or message.sudo().role != "assistant"
                or message.sudo().session_id.user_id != request.env.user):
            return _sse_response([_sse_line("error", {
                "response": "", "reason": "not_found", "interrupted": False,
            })])
        return self._follow_capped(message)

    @http.route("/claude-chat/stop", type="json", auth="user", methods=["POST"])
    def stop_turn(self, turn_id):
        """The Stop button. Leaving no longer stops a turn: this does."""
        try:
            turn_id = int(turn_id or 0)
        except (TypeError, ValueError):
            return {"error": "not_found"}
        message = request.env["claude.chat.message"].browse(turn_id).exists()
        if not message or message.sudo().session_id.user_id != request.env.user:
            return {"error": "not_found"}
        if message.state != "pending":
            return {"status": "over"}
        message.sudo().write({"stop_requested": True})
        settings = _get_settings()
        try:
            transport.post(settings["socket"], "/chat-cancel", {
                "turn_key": message.sudo().turn_key, "tenant": settings["tenant"],
            }, 10)
        except Exception:
            # The thread still reads the flag after the bridge's next event.
            _logger.info("Gen : arrêt non transmis au pont", exc_info=True)
        return {"status": "ok"}

    @http.route("/claude-chat/say", type="json", auth="user", methods=["POST"])
    def say_in_turn(self, session_id=None, message=""):
        """Glisser une question dans le tour en cours, au lieu de la refuser.

        Jusqu'ici, une question tapée pendant que Gen travaillait n'était même
        pas enregistrée : le contrôleur rendait le flux du tour en cours et la
        question revenait dans la saisie. Le pont sait
        maintenant l'écrire sur l'entrée du CLI, qui la lit à sa prochaine
        respiration.

        ⚠️ Cette route ne crée AUCUNE ligne de conversation : tant que le CLI
        n'a pas accusé lecture, la question n'est pas entrée dans le tour. Le
        fil de tour l'enregistre sur `queued_seen`, et l'écran la reprend sur
        `queued_lost`.
        """
        texte = (message or "").strip()
        if not texte:
            return {"status": "empty"}
        if len(texte) > 8000:
            return {"status": "too_long"}
        try:
            session_id = int(session_id or 0)
        except (TypeError, ValueError):
            return {"status": "not_found"}
        Message = request.env["claude.chat.message"]
        session = request.env["claude.chat.session"].browse(session_id).exists()
        if not session or session.user_id != request.env.user:
            return {"status": "not_found"}
        en_cours = Message.search([
            ("session_id", "=", session.id), ("role", "=", "assistant"),
            ("state", "=", "pending"),
        ], order="id desc", limit=1)
        cle = en_cours.sudo().turn_key if en_cours else ""
        if not cle:
            # Aucun tour en vol, ou un tour d'avant les tours détachés : à
            # l'écran de reposer la question comme un tour neuf.
            return {"status": "over"}
        settings = _get_settings()
        try:
            transport.post(settings["socket"], "/chat-say", {
                "turn_key": cle, "tenant": settings["tenant"], "message": texte,
            }, 10)
        except Exception as exc:  # noqa: BLE001
            # Le pont refuse (tour fini entre-temps) ou ne répond pas : dans
            # les deux cas la question n'est pas partie, et le dire est la
            # seule réponse honnête.
            _logger.info("Gen : message non glissé dans le tour %s (%s)",
                         en_cours.id, exc)
            return {"status": "over"}
        return {"status": "queued", "turn_id": en_cours.id}

    @http.route("/claude-chat/sessions", type="json", auth="user", methods=["POST"])
    def list_sessions(self, res_model=None, res_id=None, query=None, to_follow=False,
                      archived=False, door_id=None):
        """List the current user's chat sessions, optionally filtered by record context.

        ``to_follow`` garde ce qui attend quelque chose (à fermer,
        t'attend, dort, relancé), et chaque ligne porte son état de fermeture.

        Sur une fiche, TOUT l'historique, archivées comprises, les
        actives d'abord ; ailleurs, les archivées seulement si ``archived`` est
        demandé, et alors elles seules. Chaque ligne dit si elle est archivée
        et si Gen y travaille (``busy``).

        Mobile threads are included: since the app moved to /chat they share the
        same session id, the same tools and the same rights, so a conversation
        started on a phone continues here and the other way round. The `origin`
        field survives as provenance, not as a filter.

        Avec ``door_id``, l'écran d'une porte ne liste que les
        conversations ouvertes par elle, et reçoit ce qu'il affiche de la
        porte (``door``). Une porte à laquelle l'usager n'a pas droit rend
        ``door: False`` et aucune conversation.
        """
        domain = [("user_id", "=", request.env.user.id)]
        door = request.env["claude.chat.door"]
        if door_id:
            door = door._visible(door_id)
            domain.append(("door_id", "=", door.id or -1))
        sur_fiche = bool(res_model and res_id)
        if sur_fiche:
            domain.append(("res_model", "=", str(res_model)[:64]))
            domain.append(("res_id", "=", int(res_id)))
        if query:
            domain += request.env["claude.chat.session"]._search_domain(query)
        Session = request.env["claude.chat.session"]
        order = "list_date desc, id desc"
        if to_follow:
            domain += Session._to_follow_screen_domain()
        elif archived:
            Session = Session.with_context(active_test=False)
            domain.append(("active", "=", False))
        elif sur_fiche:
            Session = Session.with_context(active_test=False)
            order = "active desc, list_date desc, id desc"
        sessions = Session._with_res_labels(Session.search_read(
            domain,
            ["name", "write_date", "list_date", "message_count", "res_model", "res_id",
             "active", "archive_date", "door_id"],
            order=order,
            limit=50,
        ))
        running = Session._running_turns([s["id"] for s in sessions])
        for row in sessions:
            row["busy"] = row["id"] in running
        Session._with_closure(sessions)
        ICP = request.env["ir.config_parameter"].sudo()
        streaming = (
            ICP.get_param("bf_claude_chat.streaming", "True") == "True"
            and ICP.get_param("bf_claude_chat.enabled", "True") == "True"
        )
        return {
            "sessions": sessions,
            "streaming": streaming,
            "auto_brief": settings_auto_brief(ICP),
            "auto_brief_prompt": AUTO_BRIEF_PROMPT,
            "list_mode": Session._list_mode(),
            "closure_enabled": Session._closure_enabled(),
            "door": door._client_info() if door else False,
        }

    @http.route("/claude-chat/door-open", type="json", auth="user", methods=["POST"])
    def door_open(self, door_id=None, new=False):
        """Entrer par une porte.

        Ouvre une conversation de la porte et y lance sa routine de départ,
        en message interne et en arrière-plan, comme le topo d'une fiche :
        l'écran n'a qu'à suivre le tour. Revenir par la porte rouvre la
        conversation de la porte où l'on a parlé depuis moins de 12 h ;
        « Nouvelle conversation » (``new``) ne reprend qu'une ouverture de
        moins de 12 h restée sans question. Les deux rendent ``reused``, sans
        relancer la routine.

        Sans routine, rien ne se crée : ``session_id`` faux, et l'écran ouvre
        une conversation vide de la porte, créée à la première question.
        """
        settings = _get_settings()
        if not settings["enabled"]:
            return {"error": "disabled"}
        door = request.env["claude.chat.door"]._visible(door_id)
        if not door:
            return {"error": "not_found"}
        user = request.env.user
        reuse = door._reusable_opening(user, new=bool(new))
        if reuse:
            return {"session_id": reuse.id, "reused": True}
        prompt = door._startup_text()
        if not prompt:
            return {"session_id": False}
        # Le pont absent, le tour finirait en erreur après une minute
        # d'attente : rien ne part, et l'écran ouvre une conversation vide.
        if not request.env["bf.ai.bridge"].available():
            return {"error": "unavailable"}
        if not _check_rate_limit(user.id):
            return {"error": "rate_limited"}
        session = request.env["claude.chat.session"].create({
            "name": door.name, "user_id": user.id, "door_id": door.id,
        })
        pending = launch_background_turn(
            request.env, session, prompt, settings, internal=True,
        )
        return {"session_id": session.id, "turn_id": pending.id}

    @http.route("/claude-chat/send-to-gen", type="json", auth="user", methods=["POST"])
    def send_to_gen(self, model=None, res_ids=None):
        """« 🪄 Envoyer vers Gen » depuis le bureau.

        Le pendant de « Envoyer à Gen » du téléphone : pour chaque
        fiche, une conversation rattachée, la consigne de départ en message
        interne, et le tour part en arrière-plan. L'écran qui a cliqué
        n'attend rien et la personne continue ce qu'elle faisait.

        Une fiche qui a déjà une conversation ACTIVE de cet usager n'en reçoit
        pas une seconde : on la rend telle quelle (``existing``), sans relancer
        de topo. Une conversation archivée ne compte pas : renvoyer la fiche à
        Gen après l'avoir fermée est une nouvelle demande.

        Rend un résultat par fiche, dans l'ordre reçu ; une fiche refusée
        (introuvable, illisible, plafond de requêtes) ne bloque pas les autres.
        """
        settings = _get_settings()
        if not settings["enabled"]:
            return {"error": "disabled"}
        try:
            ids = list(dict.fromkeys(int(i) for i in (res_ids or []) if int(i) > 0))
        except (TypeError, ValueError):
            return {"error": "bad_request"}
        if not model or not ids:
            return {"error": "bad_request"}
        plafond = _send_to_gen_max(request.env)
        if len(ids) > plafond:
            return {"error": "too_many", "max": plafond}
        # Le pont absent, chaque tour finirait en erreur après une minute
        # d'attente, et l'avis aurait annoncé « Envoyé ». Rien ne part.
        if not request.env["bf.ai.bridge"].available():
            return {"error": "unavailable"}

        user = request.env.user
        Session = request.env["claude.chat.session"]
        results = []
        for res_id in ids:
            # Même contrôle d'accès que le panneau et le téléphone : droits,
            # règles d'enregistrement et sociétés de l'APPELANT.
            ctx_model, ctx_res_id = _validated_context_ref(
                request.env, {"model": model, "res_id": res_id})
            if not ctx_model:
                results.append({"res_id": res_id, "error": "not_found"})
                continue
            existing = Session.search([
                ("user_id", "=", user.id), ("origin", "in", ("web", "mobile")),
                ("res_model", "=", ctx_model), ("res_id", "=", ctx_res_id),
            ], order="id desc", limit=1)
            if existing:
                results.append({"res_id": res_id, "session_id": existing.id,
                                "name": existing.name, "existing": True})
                continue
            if not _check_rate_limit(user.id):
                results.append({"res_id": res_id, "error": "rate_limited"})
                continue
            # Chaque fiche est commise par `launch_background_turn` : une
            # erreur imprévue sur la k-ième ne doit ni perdre le compte rendu
            # des k-1 premières (déjà parties), ni laisser la k-ième à moitié
            # écrite.
            try:
                session = Session.create({
                    "name": Session._record_title(ctx_model, ctx_res_id) or "New Chat",
                    "user_id": user.id,
                    "res_model": ctx_model,
                    "res_id": ctx_res_id,
                })
                pending = launch_background_turn(
                    request.env, session, AUTO_BRIEF_PROMPT, settings,
                    internal=True, session_was_new=True,
                )
            except Exception:  # noqa: BLE001 - rapporté par fiche
                _logger.exception("send-to-gen : %s %s", ctx_model, ctx_res_id)
                request.env.cr.rollback()
                results.append({"res_id": res_id, "error": "failed"})
                continue
            results.append({"res_id": res_id, "session_id": session.id,
                            "turn_id": pending.id, "name": session.name})
        return {"results": results}

    @http.route("/claude-chat/closure-answer", type="json", auth="user", methods=["POST"])
    def closure_answer(self, session_id, answer):
        """« Archiver » ou « Pas encore » sur la proposition de Gen."""
        session = request.env["claude.chat.session"]._own(session_id)
        if not session:
            return {"error": "Session not found"}
        if not session._closure_answer(str(answer or "")):
            return {"error": "invalid_answer"}
        return {"status": "ok", **session._closure_payload()}

    @http.route("/claude-chat/restore-session", type="json", auth="user", methods=["POST"])
    def restore_session(self, session_id):
        """« Annuler » dans les 5 s qui suivent un archivage."""
        session = request.env["claude.chat.session"].with_context(
            active_test=False)._own(session_id)
        if not session:
            return {"error": "Session not found"}
        session.write({"active": True})
        return {"status": "ok"}

    @http.route("/claude-chat/link-answer", type="json", auth="user", methods=["POST"])
    def link_answer(self, session_id, accept=False):
        """Rattacher la conversation à la tâche proposée, ou non."""
        session = request.env["claude.chat.session"]._own(session_id)
        if not session:
            return {"error": "Session not found"}
        lie = session._link_answer(bool(accept))
        return {"status": "ok", "linked": lie, "res_model": session.res_model or False,
                "res_id": session.res_id or False}

    @http.route("/claude-chat/list-mode", type="json", auth="user", methods=["POST"])
    def set_list_mode(self, mode):
        """Le titre ou l'élément associé, mémorisé sur l'usager."""
        retenu = request.env["claude.chat.session"]._set_list_mode(mode)
        if not retenu:
            return {"error": "invalid_mode"}
        return {"list_mode": retenu}

    @http.route("/claude-chat/messages", type="json", auth="user", methods=["POST"])
    def get_messages(self, session_id):
        """Get all messages for a session.

        Cherchée parmi les SIENNES, archivées comprises (une fiche
        montre tout son historique). Lire celle d'un autre levait une erreur
        d'accès, qui disait qu'elle existe.
        """
        session = request.env["claude.chat.session"].with_context(
            active_test=False)._own(session_id)
        if not session:
            return {"error": "Session not found"}

        # La consommation de chaque tour, pour que l'étiquette sous
        # une réponse survive au rechargement (elle ne venait que du flux).
        messages = request.env["claude.chat.message"].search_read(
            [("session_id", "=", session.id), ("internal", "=", False)],
            ["role", "content", "create_date", "state", "end_reason", "followup",
             "input_tokens", "output_tokens", "cache_read_tokens",
             "cache_write_tokens", "net_tokens", "total_tokens", "cost_usd",
             # Le cadenas survit au rechargement, comme la consommation.
             "duration_ms", "masque", "masque_constate"],
            order="create_date asc, id asc",
        )
        # Rien de ce que la personne a choisi de masquer, ou que la
        # configuration lui cache, ne part vers l'écran.
        montrees = request.env.user._gen_meters_shown()
        for row in messages:
            row.update(usage_shown(row, montrees))
        # Les pièces d'une question, pour la puce sous sa bulle.
        jointes = _pieces.pieces_des_messages(
            request.env, [m["id"] for m in messages if m["role"] == "user"])
        for row in messages:
            if row["id"] in jointes:
                row["attachments"] = jointes[row["id"]]
        # Au bureau, cette route ne sert qu'à OUVRIR une
        # conversation à l'écran. Le téléphone ne la montrera plus à lire,
        # jusqu'au dernier message FINI : une réponse encore en cours sera « à
        # lire » si l'on part avant la fin (la fin d'un tour suivi la marque).
        vu = next((m["id"] for m in reversed(messages) if m.get("state") != "pending"), None)
        if vu:
            session._mark_seen(vu)
        return {"messages": messages, "session_name": session.name,
                "active": session.active,
                "archive_date": fields.Datetime.to_string(session.archive_date) or False,
                "totals": session._usage_totals_shown(request.env.user._gen_meters_shown()),
                **session._closure_payload()}

    @http.route("/claude-chat/usage", type="json", auth="user", methods=["POST"])
    def plan_usage(self, fresh=False, session_id=False):
        """Le forfait qui paie les tours de ce locataire, et ce
        que la conversation affichée a consommé (↻ relit les deux)."""
        result = plan_usage(request.env, bool(fresh))
        montrees = request.env.user._gen_meters_shown()
        if request.env.user._is_internal():
            result["meters"] = montrees
            result["meters_allowed"] = sorted(request.env.user._gen_meters_allowed())
        session = request.env["claude.chat.session"].with_context(
            active_test=False)._own(session_id) if session_id else None
        if session:
            result.update(session_id=session.id,
                          totals=session._usage_totals_shown(montrees))
        return result

    @http.route("/claude-chat/meters", type="json", auth="user", methods=["POST"])
    def set_meters(self, meters=None):
        """Les compteurs que la personne choisit d'afficher."""
        if not isinstance(meters, list):
            return {"error": "invalid"}
        return {"meters": request.env.user._set_gen_meters(
            [m for m in meters if isinstance(m, str)])}

    @http.route("/claude-chat/badge", type="json", auth="user", methods=["POST"])
    def badge(self, res_model=False, res_id=False):
        """Le nombre sur l'icône de Gen, en haut de l'écran."""
        return request.env["claude.chat.session"]._badge_count(res_model, res_id)

    @http.route("/claude-chat/seen", type="json", auth="user", methods=["POST"])
    def mark_seen(self, session_id, message_id=None):
        """Un tour suivi à l'écran jusqu'au bout vaut lecture."""
        session = request.env["claude.chat.session"].search(
            [("id", "=", int(session_id or 0)), ("user_id", "=", request.env.user.id)], limit=1)
        if not session:
            return {"error": "Session not found"}
        session._mark_seen(int(message_id) if message_id else None)
        return {"ok": True}

    @http.route("/claude-chat/rename-session", type="json", auth="user", methods=["POST"])
    def rename_session(self, session_id, name=""):
        """Rename a chat session (archivée comprise)."""
        session = request.env["claude.chat.session"].with_context(
            active_test=False)._own(session_id)
        if not session:
            return {"error": "Session not found"}

        # Un nom donné à la main n'est plus jamais réécrit.
        clean_name = session._rename_by_hand(name)
        if not clean_name:
            return {"error": "Name cannot be empty"}
        return {"status": "ok", "name": clean_name}

    @http.route("/claude-chat/delete-session", type="json", auth="user", methods=["POST"])
    def delete_session(self, session_id, source="list"):
        """Archive a chat session.

        ``source`` dit d'où vient le geste (la liste, ou le
        bandeau « Archiver ? »), pour comparer après coup aux propositions.
        """
        session = request.env["claude.chat.session"]._own(session_id)
        if not session:
            return {"error": "Session not found"}
        source = source if source in ("list", "banner") else "list"
        session.with_context(gen_archive_source=source).write({"active": False})
        return {"status": "ok"}

    @http.route("/claude-chat/search-tasks", type="json", auth="user", methods=["POST"])
    def search_tasks(self, query=""):
        """Search project tasks by name."""
        Task = request.env["project.task"]
        results = Task.name_search(query, limit=10)
        return {"tasks": [{"id": r[0], "name": r[1]} for r in results]}

    @http.route("/claude-chat/share-to-task", type="json", auth="user", methods=["POST"])
    def share_to_task(self, session_id, task_id):
        """Post a conversation to a task's chatter as an internal note."""
        user = request.env.user
        session = request.env["claude.chat.session"].browse(int(session_id))
        if not session.exists() or session.user_id != user:
            return {"error": "Session not found"}

        task = request.env["project.task"].browse(int(task_id))
        if not task.exists():
            return {"error": "Task not found"}

        messages = request.env["claude.chat.message"].search(
            [("session_id", "=", session.id)],
            order="create_date asc, id asc",
        )
        if not messages:
            return {"error": "No messages to share"}

        # Build HTML body — escape user content, sanitize assistant content
        title = _html.escape(_re.sub(r"<[^>]+>", "", session.name or "Chat"))
        body = (
            f'<div style="font-family:sans-serif;max-width:700px">'
            f'<h3 style="margin:0 0 12px">Claude Chat: {title}</h3>'
        )
        for msg in messages:
            if msg.role == "user":
                content = _html.escape(msg.content or "")
                body += (
                    f'<div style="text-align:right;margin:8px 0">'
                    f'<span style="display:inline-block;background:#714bea;color:white;'
                    f'padding:6px 12px;border-radius:12px;max-width:80%;text-align:left">'
                    f'{content}</span></div>'
                )
            else:
                content = _markdown_to_html(msg.content or "")
                body += (
                    f'<div style="text-align:left;margin:8px 0">'
                    f'<div style="display:inline-block;background:#f4f4f5;color:#333;'
                    f'padding:6px 12px;border-radius:12px;max-width:80%;text-align:left">'
                    f'{content}</div></div>'
                )
        body += "</div>"

        task.message_post(
            body=body,
            subtype_xmlid="mail.mt_note",
            body_is_html=True,
        )
        return {"status": "ok", "task_name": task.name}
