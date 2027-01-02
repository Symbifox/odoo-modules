"""Réveil par push — le PBX prévient Odoo, Odoo réveille le combiné.

Le problème que ça règle : l'app mobile est un vrai poste SIP, mais son
enregistrement meurt avec son processus. App balayée, ou téléphone redémarré,
et ``Dial(PJSIP/<poste>)`` ne trouve plus aucun contact pour elle — l'appel
n'atteint jamais le combiné, sans le moindre message d'erreur.

Le chemin, dans l'ordre :

1. le plan de numérotation (contexte ``[wake-sip]``) appelle cette route AVANT
   de composer, sur une jambe ``Local/`` parallèle — le poste du navigateur et
   le cellulaire, eux, sonnent tout de suite et ne sont pas retardés ;
2. ici, on pousse ``{"type": "call"}`` aux appareils de l'utilisateur du poste ;
3. l'app se réveille, s'enregistre, et un NOUVEAU contact apparaît sur l'AOR ;
4. le plan de numérotation le voit, et compose CE contact-là.

⚠️ Cette route est sur le chemin critique d'un appel entrant : le correspondant
attend pendant qu'elle répond. Tout y est borné (envois en parallèle, délais
courts) et rien n'y lève : une panne de push doit coûter une sonnerie manquée,
jamais un appel qui n'aboutit pas.
"""

import base64
import hashlib
import hmac
import re
import logging
import time
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

import requests

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.bf_sms_archive.controllers.mobile_api import _json
from ..models.voicemail import VOICEMAIL_MAX_BYTES
from odoo.addons.bf_sms_archive.models.push_transport import (
    NTFY_BASE_PARAM, NTFY_TOKEN_PARAM, TTL_APPEL, ntfy_auth_allowed,
    push_request, safe_push_endpoint,
)

_logger = logging.getLogger(__name__)

BASE = "/bf_softphone/pbx/v1"

# Jeton partagé avec le PBX. Fail closed : sans jeton configuré, la route refuse
# tout — un secret vide ne doit pas devenir un laissez-passer.
TOKEN_PARAM = "bf_softphone.pbx_wake_token"

# ⚠️ Interrupteur PROPRE au réveil, et c'est délibéré.
#
# `bf_sms_archive.push_enabled` peut être à « 0 » : on coupe le push pour
# cesser d'annoncer chaque texto et chaque courriel. Le raisonnement ne
# s'étend pas au téléphone.
# Un texto qui attend le réveil ne coûte rien ; un appel qu'on ne peut pas
# décrocher est manqué pour de bon — et « faire sonner le téléphone » n'est pas
# du bruit de notification, c'est le sujet du lot.
#
# D'où deux interrupteurs plutôt qu'un. Celui-ci est allumé par défaut ; le
# poser à « 0 » suffit à rendre le réveil inerte sans rallumer les textos.
WAKE_PARAM = "bf_softphone.wake_enabled"

# 🔴 Comment on LIT ce drapeau, et pourquoi ça a coûté une ligne d'affaires.
#
# `fields.Boolean(config_parameter=...)` sur `res.config.settings` stocke la
# CHAÎNE « True » / « False », jamais « 1 ». Un lecteur qui compare à « 1 »
# bascule donc au premier enregistrement de la page des réglages — sans erreur,
# sans avertissement, sans trace.
#
# Vécu en production : une sauvegarde de cette page a créé `wake_enabled` =
# « True », `_push` est sorti à zéro sur CHAQUE appel entrant, et la ligne
# d'affaires est tombée sur son filet de sécurité pendant plus d'une semaine.
# Le plan de numérotation lisait « {"ok": true, "sent": 0} » et n'avait aucune
# raison de s'en plaindre : la route répondait parfaitement, elle ne poussait
# simplement rien.
#
# ⚠️ Un drapeau de configuration se lit donc TOLÉRANT — jamais par égalité
# exacte.
_VRAI = frozenset({"1", "true", "vrai", "yes", "oui", "on", "t", "y"})


def _truthy(valeur, defaut=False):
    """Vrai/faux d'un `ir.config_parameter`, quelle que soit son écriture.

    ⚠️ `get_param` rend `False` — et non le défaut — quand la clé est ABSENTE :
    c'est pourquoi le défaut se pose ici, et pas dans l'appel. Décocher la case
    supprimait autrefois la rangée, ce qui rendait l'interrupteur incapable de
    dire « non » ; `res_config_settings` écrit désormais « 0 » explicitement.
    """
    if valeur is None or valeur is False or valeur == "":
        return defaut
    return str(valeur).strip().lower() in _VRAI


# Un appareil qu'on n'a pas vu depuis ce délai ne sert plus qu'à faire attendre
# le correspondant. Les endpoints morts finissent purgés par le 404/410 du
# transport, mais ça n'arrive qu'à l'envoi suivant : ici on ne les attend pas.
DEVICE_STALE_DAYS = 30
MAX_DEVICES = 3

# Délais serrés, assumés : la fenêtre de sonnerie entière fait une dizaine de
# secondes. Mieux vaut un push perdu qu'un plan de numérotation qui poireaute.
PUSH_TIMEOUT = 3.0

# Étranglement par poste. Un appel légitime réveille une fois ; une boucle de
# réessai du PBX, elle, martèlerait ntfy. { extension: [horodatages] }
_HITS = {}
_HIT_MAX = 20
_HIT_WINDOW = 300.0


def _throttled(ext):
    now = time.time()
    hits = [t for t in _HITS.get(ext, []) if now - t < _HIT_WINDOW]
    hits.append(now)
    _HITS[ext] = hits
    return len(hits) > _HIT_MAX


def _authorised(token):
    expected = request.env["ir.config_parameter"].sudo().get_param(TOKEN_PARAM) or ""
    if not expected:
        _logger.warning("Réveil push : %s n'est pas configuré, appel refusé.", TOKEN_PARAM)
        return False
    # En octets : ``compare_digest`` lève TypeError sur des str non ASCII (500).
    return hmac.compare_digest(str(token or "").encode(), str(expected).encode())


# Ce qu'il faut pour pousser à un appareil, lu d'avance : les fils d'envoi n'ont
# pas le droit de toucher à l'ORM. Les clés WebPush sont vides pour une app
# d'avant le chiffrement.
Cible = namedtuple("Cible", ["endpoint", "p256dh", "auth"])


def cibles(env, user):
    """Les appareils à réveiller pour ``user``, du plus frais au moins, en
    ``Cible`` (endpoint et clés WebPush).

    ⚠️ UNE seule définition, et c'est délibéré : la sonde canari
    (`res.users.softphone_wake_selftest`) doit interroger EXACTEMENT les mêmes
    appareils que le vrai réveil. Une copie de ces dix lignes dériverait au
    premier correctif, et la sonde rendrait vert sur un chemin que la production
    n'emprunte plus.

    On lit les appareils directement plutôt que par
    ``sms.archive.unifiedpush._devices`` : ce dernier porte l'interrupteur des
    TEXTOS, qui ne gouverne pas la sonnerie (voir WAKE_PARAM).
    """
    devices = env["sms.archive.mobile.device"].sudo().search([
        ("user_id", "=", user.id), ("active", "=", True),
        ("push_endpoint", "!=", False),
    ])
    if not devices:
        # Vaut la peine d'être dit : un poste SIP sans appareil inscrit ne
        # sonnera JAMAIS app fermée, et rien d'autre ne le signale.
        _logger.warning(
            "Réveil push : %s a un poste SIP mais aucun appareil avec "
            "endpoint UnifiedPush — le combiné restera muet.", user.login)
        return []
    recents = devices.filtered(
        lambda d: d.last_seen and (
            fields.Datetime.now() - d.last_seen).days <= DEVICE_STALE_DAYS)
    # Repli : si aucun appareil n'a de last_seen récent, on essaie quand même
    # les plus frais. Un poste qui ne sonne jamais est pire qu'un push perdu.
    choisis = (recents or devices)[:MAX_DEVICES]
    return [Cible(d.push_endpoint, d.push_p256dh or None, d.push_auth or None)
            for d in choisis if d.push_endpoint]


class BfSoftphonePbxApi(http.Controller):

    @http.route(f"{BASE}/wake", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def wake(self, **kw):
        """Réveille les appareils du poste ``ext``.

        Champs (form-urlencoded, ce que ``CURL()`` d'Asterisk envoie par
        défaut) : ``token``, ``ext``, et facultativement ``from`` (l'afficheur
        réel du correspondant) et ``call_id``.
        """
        if not _authorised(kw.get("token")):
            return _json({"error": "forbidden"}, 403)

        ext = (kw.get("ext") or "").strip()
        if not ext or not ext.isalnum():
            return _json({"error": "bad_ext"}, 400)
        if _throttled(ext):
            _logger.warning("Réveil push : poste %s étranglé.", ext)
            return _json({"ok": True, "sent": 0, "throttled": True})

        user = request.env["res.users"].sudo().search(
            [("sip_extension", "=", ext), ("sip_enabled", "=", True),
             ("active", "=", True)], limit=1)
        if not user:
            # Pas une erreur : un poste sans utilisateur Odoo (le 1099 de test,
            # un poste de démo) n'a simplement personne à réveiller.
            return _json({"ok": True, "sent": 0})

        payload = self._payload(kw, ext)
        sent = self._push(user, payload)
        return _json({"ok": True, "sent": sent})

    # ── Interne ───────────────────────────────────────────────────────

    def _payload(self, kw, ext):
        numero = (kw.get("from") or "").strip()[:32]
        return {
            "type": "call",
            "ext": ext,
            "peer": numero,
            "name": self._nom(numero),
            # Sert à l'app pour ne pas empiler deux notifications sur le même
            # appel quand le PBX réveille deux fois (jambe qui rappelle).
            "call_id": (kw.get("call_id") or "")[:64] or ext,
        }

    def _nom(self, numero):
        """Le nom du correspondant, s'il est connu — sinon rien.

        Même source que le journal d'appels : le NOM vit sur le fil, pas sur
        l'appel. ⚠️ ``active_test=False`` : un fil archivé reste le porteur du
        numéro, et sans ça un correspondant connu ressort anonyme.
        """
        if not numero:
            return ""
        Thread = request.env["sms.archive.thread"].sudo()
        norm = Thread.normalize_phone(numero) or numero
        fil = Thread.with_context(active_test=False).search(
            [("phone_normalized", "=", norm)], limit=1)
        if not fil:
            return ""
        return fil.contact_name or (fil.partner_id.name if fil.partner_id else "")

    def _push(self, user, payload):
        """Pousse aux appareils de ``user``, tous en même temps.

        ⚠️ En parallèle et non en série, parce que le correspondant attend :
        quatre appareils enregistrés dont trois périmés, envoyés l'un après
        l'autre, c'est quatre délais d'attente bout à bout dans une fenêtre de
        sonnerie qui en fait dix. On paie le plus lent, pas la somme.

        ⚠️ Aucun accès ORM dans les fils : l'environnement Odoo n'est pas
        partageable entre threads. Tout ce qu'il faut (endpoints, clés WebPush,
        jeton, hôte ntfy) est lu ici, avant de partir.

        🔴 Ce transport n'avait d'abord AUCUNE des gardes des deux autres : le
        jeton de publication ntfy, secret serveur, partait vers l'hôte de
        n'importe quel endpoint inscrit, les redirections étaient suivies et
        l'endpoint n'était jamais revérifié à l'envoi. Ce sont maintenant les
        mêmes règles, tirées des mêmes fonctions de ``bf_sms_archive``.

        Chiffré en WebPush pour un appareil qui a remis ses clés, avec un TTL
        court : un réveil qui arrive après le raccroché ne sert à rien.
        """
        ICP = request.env["ir.config_parameter"].sudo()
        # ⚠️ Lecture TOLÉRANTE, pas une égalité : voir _truthy ci-dessus. Le
        # défaut est vrai — un appel manqué coûte plus cher qu'un push inutile.
        if not _truthy(ICP.get_param(WAKE_PARAM), defaut=True):
            return 0
        destinations = cibles(request.env, user)
        if not destinations:
            return 0
        jeton = ICP.get_param(NTFY_TOKEN_PARAM)
        base_ntfy = ICP.get_param(NTFY_BASE_PARAM)

        def _post(cible):
            try:
                # Revérifié à l'envoi : un nom peut avoir été repointé vers une
                # adresse interne depuis l'inscription. Pure (une
                # résolution DNS), donc permise dans le fil, et en parallèle.
                # ⚠️ Écarté sans être purgé : une résolution ratée sur le chemin
                # d'un appel ne doit pas désinscrire le téléphone. Le transport
                # des textos purge, lui, à son prochain envoi.
                if not safe_push_endpoint(cible.endpoint):
                    _logger.warning("Réveil push : endpoint non public, écarté.")
                    return False
                corps, entetes = push_request(
                    payload, cible.p256dh, cible.auth, ttl=TTL_APPEL)
                # Le jeton ne part que vers NOTRE ntfy.
                if jeton and ntfy_auth_allowed(cible.endpoint, base_ntfy):
                    entetes["Authorization"] = "Bearer %s" % jeton
                resp = requests.post(
                    cible.endpoint, data=corps, headers=entetes,
                    timeout=PUSH_TIMEOUT,
                    # Un 30x enverrait ce POST, jeton compris, là où rien n'a
                    # été vérifié. Et un 30x n'est pas une remise : `< 300`.
                    allow_redirects=False)
                return resp.status_code < 300
            except Exception:
                _logger.warning("Réveil push : envoi échoué.", exc_info=True)
                return False

        with ThreadPoolExecutor(max_workers=len(destinations)) as pool:
            return sum(1 for ok in pool.map(_post, destinations) if ok)


# ── Messagerie vocale ─────────────────────────────────────────
#
# Trois routes, toutes derrière le même jeton que le réveil :
#
# * POST greeting : le plan de numérotation demande, juste avant la boîte,
#   l'adresse de l'annonce du poste. Réponse en texte brut (ce que CURL()
#   d'Asterisk rend tel quel) : l'adresse, ou rien s'il n'y a pas d'annonce.
#   « Rien » fait jouer l'annonce par défaut d'Asterisk : une panne d'Odoo
#   coûte l'annonce personnelle, jamais le message.
# * GET greeting/<poste>/<signature>.wav : le fichier lui-même, que
#   Playback() télécharge et garde en cache. La signature (HMAC du jeton sur
#   le poste et l'empreinte du contenu) remplace le jeton dans l'adresse :
#   elle ne vaut que pour CETTE annonce, et une nouvelle annonce change
#   d'adresse, donc le cache du PBX n'a jamais rien à purger.
# * POST voicemail : le script de l'hôte du PBX pousse un message.

GREETING_CACHE_S = 30 * 24 * 3600


def _plain(body, status=200):
    return request.make_response(
        body, headers=[("Content-Type", "text/plain; charset=utf-8"),
                       ("Cache-Control", "no-store")], status=status)


def greeting_signature(token, ext, sha):
    return hmac.new(str(token).encode(), ("%s:%s" % (ext, sha)).encode(),
                    hashlib.sha256).hexdigest()[:32]


def _greeting_user(ext):
    return request.env["res.users"].sudo().search(
        [("sip_extension", "=", ext), ("active", "=", True),
         ("softphone_greeting_sha", "!=", False)], limit=1)


class BfSoftphoneVoicemailApi(http.Controller):

    @http.route(f"{BASE}/greeting", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def greeting_lookup(self, **kw):
        """Adresse de l'annonce du poste ``ext``, ou une réponse vide."""
        if not _authorised(kw.get("token")):
            return _plain("", 403)
        ext = (kw.get("ext") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{1,16}", ext):
            return _plain("", 400)
        user = _greeting_user(ext)
        if not user:
            return _plain("")
        ICP = request.env["ir.config_parameter"].sudo()
        base = (ICP.get_param("bf_softphone.greeting_base_url")
                or ICP.get_param("web.base.url") or "").rstrip("/")
        sig = greeting_signature(ICP.get_param(TOKEN_PARAM), ext,
                                 user.softphone_greeting_sha)
        return _plain("%s%s/greeting/%s/%s.wav" % (base, BASE, ext, sig))

    @http.route(f"{BASE}/greeting/<string:ext>/<string:sig>.wav", type="http",
                auth="public", methods=["GET"], csrf=False, save_session=False)
    def greeting_file(self, ext, sig, **kw):
        token = request.env["ir.config_parameter"].sudo().get_param(TOKEN_PARAM) or ""
        # Forme vérifiée AVANT toute comparaison : une signature non ASCII
        # levait un 500 là où les autres rendaient 404 (oracle des postes).
        user = (_greeting_user(ext) if token and re.fullmatch(r"[A-Za-z0-9]{1,16}", ext)
                and re.fullmatch(r"[0-9a-f]{32}", sig) else None)
        if not user or not hmac.compare_digest(
                str(sig), greeting_signature(token, ext, user.softphone_greeting_sha)):
            return request.not_found()
        data = base64.b64decode(user.softphone_greeting or b"")
        return request.make_response(data, headers=[
            ("Content-Type", "audio/wav"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "public, max-age=%d, immutable" % GREETING_CACHE_S),
            ("ETag", '"%s"' % user.softphone_greeting_sha[:32]),
        ])

    @http.route(f"{BASE}/voicemail", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def voicemail(self, **kw):
        """Reçoit un message de la boîte du PBX (multipart : champs + ``audio``)."""
        if not _authorised(kw.get("token")):
            return _json({"error": "forbidden"}, 403)
        fichier = kw.get("audio")
        audio = None
        if fichier is not None and hasattr(fichier, "read"):
            audio = fichier.read(VOICEMAIL_MAX_BYTES + 1)
        try:
            record, created = request.env["bf.softphone.voicemail"].sudo()._pbx_ingest(
                mailbox=kw.get("mailbox"), msg_id=kw.get("msg_id"),
                origtime=kw.get("origtime"), callerid=kw.get("callerid") or "",
                duration=kw.get("duration") or 0, folder=kw.get("folder") or "INBOX",
                audio=base64.b64encode(audio) if audio else None)
        except UserError as exc:
            return _json({"error": str(exc)}, 400)
        return _json({"ok": True, "id": record.id, "created": created})


class BfSoftphoneGreetingMe(http.Controller):

    @http.route("/bf_softphone/greeting/me", type="http", auth="user",
                methods=["GET"], save_session=False)
    def greeting_me(self, **kw):
        """L'annonce de l'usager connecté, pour la réécouter dans le panneau."""
        me = request.env.user
        if not me.has_group("bf_softphone.group_softphone_user"):
            return request.not_found()
        data = base64.b64decode(me.sudo().softphone_greeting or b"")
        if not data:
            return request.not_found()
        return request.make_response(data, headers=[
            ("Content-Type", "audio/wav"), ("Cache-Control", "private, no-cache")])


class BfSoftphoneDndApi(http.Controller):
    """Ne pas déranger : le PBX demande, à chaque appel
    entrant d'un poste, s'il doit sonner, sonner sans bruit ou passer à la
    messagerie. Voir ``models/res_users_dnd.py``.

    ⚠️ La réponse est du texte nu que le dialplan compare tel quel. Tout ce qui
    n'est pas une décision claire rend ``ring`` : un Odoo qui se trompe ne doit
    pas faire perdre d'appel, au pire il dérange."""

    @http.route(f"{BASE}/dnd", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def dnd(self, **kw):
        if not _authorised(kw.get("token")):
            return _plain("ring", 403)
        ext = (kw.get("ext") or "").strip()
        origin = (kw.get("origin") or "").strip()
        if not re.fullmatch(r"[0-9]{2,8}", ext) or origin not in ("external", "internal"):
            return _plain("ring", 400)
        try:
            user = request.env["res.users"].sudo().search(
                [("sip_extension", "=", ext), ("active", "=", True), ("share", "=", False)],
                limit=1)
            action = user._softphone_dnd_action(origin) if user else "ring"
        except Exception:
            _logger.exception("Ne pas déranger : décision impossible pour le poste %s.", ext)
            action = "ring"
        if action != "ring":
            _logger.info("Ne pas déranger : poste %s, appel %s -> %s.", ext, origin, action)
        return _plain(action)


_ENTREES = ("block", "closed", "voicemail", "silent", "ring")


def hold_music_signature(token, company_id, sha):
    return hmac.new(str(token).encode(), ("hold:%s:%s" % (company_id, sha)).encode(),
                    hashlib.sha256).hexdigest()[:32]


def closed_signature(token, company_id, sha):
    return hmac.new(str(token).encode(), ("closed:%s:%s" % (company_id, sha)).encode(),
                    hashlib.sha256).hexdigest()[:32]


def _poste(ext):
    return request.env["res.users"].sudo().search(
        [("sip_extension", "=", ext), ("active", "=", True), ("share", "=", False)], limit=1)


class BfSoftphoneLineApi(http.Controller):
    """Ligne d'affaires : UNE question par appel entrant.
    Voir ``models/phone_line.py``. Même règle que la route ``/dnd`` : tout ce
    qui n'est pas une décision claire rend ``ring``."""

    @http.route(f"{BASE}/inbound", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def inbound(self, **kw):
        if not _authorised(kw.get("token")):
            return _plain("ring", 403)
        ext = (kw.get("ext") or "").strip()
        origin = (kw.get("origin") or "").strip()
        caller = (kw.get("caller") or "").strip()[:64]
        if not re.fullmatch(r"[0-9]{2,8}", ext) or origin not in ("external", "internal"):
            return _plain("ring", 400)
        try:
            user = _poste(ext)
            action = user._softphone_inbound_action(origin, caller) if user else "ring"
        except Exception:
            _logger.exception("Ligne d'affaires : décision impossible pour le poste %s.", ext)
            action = "ring"
        if action not in _ENTREES:
            action = "ring"
        if action != "ring":
            # Le numéro n'est pas journalisé : 4 derniers chiffres seulement.
            _logger.info("Ligne d'affaires : poste %s, appel %s (…%s) -> %s.",
                         ext, origin, re.sub(r"\D", "", caller)[-4:], action)
        return _plain(action)

    @http.route(f"{BASE}/closed", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def closed_lookup(self, **kw):
        """Adresse de l'annonce de fermeture de la société du poste, ou rien."""
        if not _authorised(kw.get("token")):
            return _plain("", 403)
        ext = (kw.get("ext") or "").strip()
        if not re.fullmatch(r"[0-9]{2,8}", ext):
            return _plain("", 400)
        user = _poste(ext)
        company = user.company_id if user else None
        if not company or not company.softphone_closed_greeting_sha:
            return _plain("")
        ICP = request.env["ir.config_parameter"].sudo()
        base = (ICP.get_param("bf_softphone.greeting_base_url")
                or ICP.get_param("web.base.url") or "").rstrip("/")
        sig = closed_signature(ICP.get_param(TOKEN_PARAM), company.id,
                               company.softphone_closed_greeting_sha)
        return _plain("%s%s/closed/%d/%s.wav" % (base, BASE, company.id, sig))

    @http.route(f"{BASE}/hold_music", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    def hold_music_lookup(self, **kw):
        """Musique d'attente de la société du poste : « <sha> <adresse> »,
        ou rien. Le script de l'hôte compare l'empreinte et ne tire qu'au changement."""
        if not _authorised(kw.get("token")):
            return _plain("", 403)
        ext = (kw.get("ext") or "").strip()
        if not re.fullmatch(r"[0-9]{2,8}", ext):
            return _plain("", 400)
        user = _poste(ext)
        company = user.company_id if user else None
        if not company or not company.softphone_hold_music_sha:
            return _plain("")
        ICP = request.env["ir.config_parameter"].sudo()
        base = (ICP.get_param("bf_softphone.greeting_base_url")
                or ICP.get_param("web.base.url") or "").rstrip("/")
        sha = company.softphone_hold_music_sha
        sig = hold_music_signature(ICP.get_param(TOKEN_PARAM), company.id, sha)
        return _plain("%s %s%s/hold_music/%d/%s.wav" % (sha, base, BASE, company.id, sig))

    @http.route(f"{BASE}/hold_music/<int:company_id>/<string:sig>.wav", type="http",
                auth="public", methods=["GET"], csrf=False, save_session=False)
    def hold_music_file(self, company_id, sig, **kw):
        token = request.env["ir.config_parameter"].sudo().get_param(TOKEN_PARAM) or ""
        company = request.env["res.company"].sudo().browse(company_id).exists()
        sha = company.softphone_hold_music_sha if company else False
        if (not token or not sha or not re.fullmatch(r"[0-9a-f]{32}", sig or "")
                or not hmac.compare_digest(str(sig), hold_music_signature(token, company_id, sha))):
            return request.not_found()
        data = base64.b64decode(company.softphone_hold_music or b"")
        return request.make_response(data, headers=[
            ("Content-Type", "audio/wav"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
        ])

    @http.route(f"{BASE}/closed/<int:company_id>/<string:sig>.wav", type="http",
                auth="public", methods=["GET"], csrf=False, save_session=False)
    def closed_file(self, company_id, sig, **kw):
        token = request.env["ir.config_parameter"].sudo().get_param(TOKEN_PARAM) or ""
        company = request.env["res.company"].sudo().browse(company_id).exists()
        sha = company.softphone_closed_greeting_sha if company else False
        if (not token or not sha or not re.fullmatch(r"[0-9a-f]{32}", sig or "")
                or not hmac.compare_digest(str(sig), closed_signature(token, company_id, sha))):
            return request.not_found()
        data = base64.b64decode(company.softphone_closed_greeting or b"")
        return request.make_response(data, headers=[
            ("Content-Type", "audio/wav"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "public, max-age=%d, immutable" % GREETING_CACHE_S),
            ("ETag", '"%s"' % sha[:32]),
        ])
