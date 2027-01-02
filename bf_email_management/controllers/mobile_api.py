"""Mobile API for the email module — consumed by the Odoo Inbox Android app.

A plain REST/JSON contract under ``/bf_email_management/mobile/v1/``, not
Odoo's ``call_kw`` JSON-RPC: the app is a third party, and pinning it to the
ORM's wire format would make every model rename a breaking client change.

Authentication is bearer-token, and the token can only be obtained by
completing a real Odoo web login:

  1. ``GET  /auth/start``   — opened in a browser tab (``auth="user"``, so
     password / Authentik SSO / TOTP all apply), shows the consent page.
  2. ``POST /auth/consent`` — « Allow » redirects to the app's deep link with
     a single-use code.
  3. ``POST /auth/exchange`` — swaps the code for the durable bearer token.
  4. Every later call carries ``Authorization: Bearer <token>``.

There is no password route here — see bf_email_mobile_device.py for why.

Each authenticated call runs as the device's user (``request.update_env``),
so the per-owner ir.rules on bf.email apply unchanged; the model layer
additionally refuses rows owned by somebody else, which matters because
``group_email_admin`` can read every mailbox in the ORM.

The app also talks to ``bf_sms_archive``'s API on the same instance. The two
are deliberately independent — separate tokens, separate registrations — and
``GET /ping`` is how the app finds out whether this half is installed at all.
"""
import functools
import json
import logging
import re
import urllib.parse

import pytz
from markupsafe import Markup
from werkzeug.utils import redirect as wz_redirect

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from ..models.bf_email_mobile import TOO_LARGE, UPLOAD_SINGLE_MAX
from ..models.bf_email_mobile_device import WEB_TICKET_SECONDS
from ..models.push_transport import (
    parse_push_keys,
    safe_push_endpoint,
    webpush_available,
)

_logger = logging.getLogger(__name__)

# ── Péremption locale : le coupe-circuit qui n'a besoin de personne ──────
#
# 🔴 Un jeton refusé rend 401, et l'application efface alors
# tout ce qu'elle garde. Mais le 401 n'arrive qu'au PROCHAIN appel : un
# téléphone en mode avion, ou une application jamais rouverte, garde ses
# données indéfiniment. C'est le seul cas que ni le 401 ni un message poussé ne
# couvrent, et c'est précisément celui d'un téléphone qui part avec la personne.
#
# Le serveur annonce donc un délai, et l'application s'efface d'elle-même au
# bout de ce délai SANS contact authentifié réussi. Le compteur ne se remet à
# zéro que sur une réponse authentifiée : `/ping` est public, le relire ne
# prouve rien et ne doit rien rallonger.
#
# ⚠️ La clé est PARTAGÉE par les cinq surfaces mobiles de la maison et
# recopiée dans chacune plutôt que mise en commun : aucun de ces modules ne
# dépend des autres, et le coffre de tokens surtout pas. Une valeur, cinq
# lecteurs, zéro dépendance.
CLE_PEREMPTION = "bf_mobile.wipe_after_days"
PEREMPTION_DEFAUT = 30


def _peremption_locale(env):
    """Jours sans contact authentifié au bout desquels l'app s'efface.

    Rend 0 quand la garde est volontairement désarmée.

    🔴 Clé ABSENTE n'est PAS zéro. Un paramètre jamais posé doit rendre le
    défaut, sinon la garde serait désarmée partout où personne n'a rien
    configuré, c'est-à-dire partout. L'état qu'on obtient sans rien faire doit
    être l'état sûr.
    """
    brut = env["ir.config_parameter"].sudo().get_param(CLE_PEREMPTION)
    if brut is None or brut is False or str(brut).strip() == "":
        return PEREMPTION_DEFAUT
    try:
        jours = int(str(brut).strip())
    except (TypeError, ValueError):
        _logger.warning(
            "Péremption locale : %r n'est pas un nombre de jours, "
            "le défaut de %s s'applique.", brut, PEREMPTION_DEFAUT)
        return PEREMPTION_DEFAUT
    return max(jours, 0)


BASE = "/bf_email_management/mobile/v1"
# La page qui échange un ticket du poste contre une session web.
WEB_SESSION_PATH = "/bf_email_management/web_session"
# Où cette page a le droit de renvoyer : Symbifox lui-même, jamais ailleurs.
# Un chemin qui commence par /odoo, sans « // » ni barre oblique inverse
# (un navigateur lit « /odoo\x » et « //x » comme un autre site).
WEB_SESSION_NEXT = re.compile(r"/odoo(?:[/?#][A-Za-z0-9_\-./?=&%#,:]*)?")
WEB_SESSION_NEXT_DEFAULT = "/odoo/bf-email"
# Les pages d'extension qui ont le droit de poster le ticket : Thunderbird
# (et Firefox) d'abord, Chromium pour une extension de navigateur à venir.
ORIGINES_EXTENSION = ("moz-extension://", "chrome-extension://")
API_VERSION = 1
REDIRECT_SCHEMES_PARAM = "bf_email_management.mobile_redirect_schemes"
DEFAULT_REDIRECT_SCHEMES = "odooinbox://"
# Attachments are streamed straight out of raw_rfc822 / ir.attachment. Past
# this size the phone should not be the download path at all.
ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, default=str),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _body(**kw):
    """Parsed request body.

    The app posts JSON. A form-encoded POST is already drained into ``kw`` by
    the dispatcher before the handler runs, leaving the raw stream empty — so
    falling back to ``kw`` turns "wrong Content-Type" into a working request
    instead of a silently empty dict and a confusing "missing_parameters".
    """
    raw = request.httprequest.get_data(as_text=True)
    if not raw:
        return dict(kw)
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return dict(kw)
    return parsed if isinstance(parsed, dict) else dict(kw)


def _flag(value):
    return str(value).lower() in ("1", "true", "yes")


def _flag_exige(value):
    """Un booléen qu'on ne devine pas (``/flag``).

    Le booléen JSON, ou sa chaîne quand le corps arrive form-encodé (chemin
    supporté, voir `_body`). Absent, nul ou autre chose : rendu tel quel, et
    le modèle le refuse. `_flag` rendrait False, et un client qui oublie le
    paramètre RETIRERAIT l'étoile au lieu d'échouer.
    """
    if isinstance(value, bool):
        return value
    texte = str(value).strip().lower() if isinstance(value, str) else None
    if texte in ("1", "true", "yes"):
        return True
    if texte in ("0", "false", "no"):
        return False
    return value


def _grouped(source):
    """Le repli en conversations, tel que l'app l'affiche en ce moment.

    Absent par défaut = replié, comme ``/threads`` : un client plus ancien qui
    n'envoie pas le drapeau garde le comportement contre lequel il a été
    écrit. Le booléen JSON ``false`` et la chaîne ``"0"`` disent la même chose,
    l'app n'ayant pas à savoir par quel encodage le paramètre voyage.
    """
    value = source.get("grouped", True)
    if isinstance(value, bool):
        return value
    return str(value).lower() not in ("0", "false", "no")


def _allowed_redirect(redirect):
    """True when the redirect target is one of this instance's app schemes.

    Without it ``/auth/start`` is an open redirect that hands a live exchange
    code to whatever URL the caller names.
    """
    schemes = (request.env["ir.config_parameter"].sudo().get_param(
        REDIRECT_SCHEMES_PARAM) or DEFAULT_REDIRECT_SCHEMES)
    allowed = tuple(s.strip() for s in schemes.split(",") if s.strip())
    return bool(redirect) and bool(allowed) and redirect.startswith(allowed)


def _mode_code(kw):
    """Appariement SANS redirection : le code s'affiche, la personne le recopie.

    🔴 Pourquoi un mode plutôt qu'un schéma de plus dans la liste blanche :
    l'origine d'une extension Gecko (``moz-extension://<uuid>``) est tirée au
    hasard PAR PROFIL, donc impossible à inscrire ; et autoriser
    « moz-extension:// » en entier remettrait un code vivant à n'importe quelle
    extension installée dans le même profil, c'est-à-dire exactement le trou que
    l'audit S-M1 a fermé côté téléphone. Ici rien ne redirige : il n'y a aucune
    cible à détourner, et le code ne vaut rien sans le vérificateur PKCE que le
    demandeur n'a jamais envoyé.

    ⚠️ Le mode gagne sur ``redirect`` : les deux ensemble n'ouvrent pas de
    redirection, le paramètre est simplement ignoré.
    """
    return str(kw.get("mode") or "").strip().lower() == "code"


# ── Pairing consent page (S-M1) ───────────────────────────────────────────────
# Duplicated in ``bf_sms_archive`` rather than shared: the two modules install
# independently of each other.
_CONSENT_HEADERS = [
    ("Content-Type", "text/html; charset=utf-8"),
    # Never inside a frame: a third-party page framing it transparently would
    # get « Allow » tapped blind (clickjacking).
    ("X-Frame-Options", "DENY"),
    # ⚠️ No `form-action`: Chrome also applies it to the REDIRECT that follows
    # the form submission, and the bounce to the app scheme would be blocked
    # without a word.
    ("Content-Security-Policy",
     "frame-ancestors 'none'; default-src 'none'; style-src 'unsafe-inline'"),
    # The page carries the session's CSRF token.
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
]

_CONSENT_STYLE = Markup(
    "body{margin:0;background:#f4f5f7;color:#1f2328;"
    "font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}"
    "main{max-width:26rem;margin:0 auto;padding:2rem 1.25rem}"
    "h1{font-size:1.35rem;line-height:1.3;margin:0 0 1.25rem}"
    "dl{background:#fff;border:1px solid #d8dce1;border-radius:.5rem;"
    "padding:.25rem 1rem;margin:0 0 1.25rem}"
    "dt{font-size:.8rem;color:#57606a;margin-top:.75rem}"
    "dd{margin:0 0 .75rem;overflow-wrap:anywhere}"
    "small{color:#57606a}"
    "p{margin:0 0 1.5rem;color:#3d444d}"
    ".warn{background:#fff8c5;border:1px solid #d4a72c;border-radius:.5rem;"
    "padding:.75rem 1rem;color:#1f2328}"
    "button{display:block;width:100%;font:inherit;font-weight:600;"
    "padding:.8rem;border-radius:.5rem;margin-bottom:.75rem;cursor:pointer}"
    ".yes{background:#1f2328;color:#fff;border:1px solid #1f2328}"
    ".no{background:#fff;color:#1f2328;border:1px solid #8c959f}"
)


PAIR_PATH = "/bf_email_management/pair"
PAIR_SESSION_KEY = "bf_email_pair_failures"


def _pair_page(title, body):
    """Une page de l'approbation web, dans la forme de la page
    de consentement : sans JavaScript, lisible au téléphone, rien de secret."""
    page = Markup(
        '<!DOCTYPE html><html lang="%(lang)s"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>'
        '<meta name="robots" content="noindex"/>'
        "<title>Symbifox</title><style>%(style)s"
        "input{display:block;box-sizing:border-box;width:100%%;font:inherit;"
        "font-size:1.4rem;letter-spacing:.15em;text-transform:uppercase;"
        "padding:.7rem;border:1px solid #8c959f;border-radius:.5rem;margin:0 0 1rem}"
        "</style></head><body><main><h1>%(title)s</h1>%(body)s</main></body></html>"
    ) % {
        "lang": (request.env.lang or "en_US").split("_")[0],
        "style": _CONSENT_STYLE,
        "title": title,
        "body": body,
    }
    return request.make_response(page, headers=_CONSENT_HEADERS)


def _pair_form(message=None):
    env = request.env
    avis = Markup("")
    if message:
        avis = Markup('<p class="warn" role="alert">%s</p>') % message
    return _pair_page(env._("Approve a new device"), Markup(
        "%(avis)s<p>%(intro)s</p>"
        '<form method="post" action="%(action)s">'
        '<input type="hidden" name="csrf_token" value="%(csrf)s"/>'
        '<input name="user_code" autocomplete="off" autocapitalize="characters" '
        'spellcheck="false" placeholder="XXXX-XXXX" required="required" '
        'aria-label="%(label)s"/>'
        '<button class="yes" type="submit">%(go)s</button></form>'
    ) % {
        "avis": avis,
        "intro": env._("Type the code shown on the device you are adding."),
        "action": PAIR_PATH,
        "csrf": request.csrf_token(),
        "label": env._("Code"),
        "go": env._("Continue"),
    })


def _pair_details(demande):
    env = request.env
    user = env.user
    d = demande._details()
    return _pair_page(env._("Add this device to your account?"), Markup(
        "<dl><dt>%(l_account)s</dt><dd>%(name)s<br/><small>%(login)s</small></dd>"
        "<dt>%(l_device)s</dt><dd>%(device)s</dd>"
        "<dt>%(l_ip)s</dt><dd>%(ip)s</dd>"
        "<dt>%(l_code)s</dt><dd>%(code)s</dd></dl>"
        '<p class="warn" role="alert">%(warn)s</p>'
        '<form method="post" action="%(action)s">'
        '<input type="hidden" name="csrf_token" value="%(csrf)s"/>'
        '<input type="hidden" name="user_code" value="%(code)s"/>'
        '<button class="yes" type="submit" name="decision" value="allow">%(allow)s</button>'
        '<button class="no" type="submit" name="decision" value="deny">%(deny)s</button>'
        "</form>"
    ) % {
        "l_account": env._("Account"),
        "name": user.name or "",
        "login": user.login or "",
        "l_device": env._("Device"),
        "device": d["device_name"] or env._("(unnamed)"),
        "l_ip": env._("Requested from IP address"),
        "ip": d["ip"] or "?",
        "l_code": env._("Code"),
        "code": d["user_code"],
        # 🔴 Même rempart que la page de consentement en mode code : rien
        # n'empêche quelqu'un de demander « approuve ce code pour moi ».
        "warn": env._(
            "Only approve this if you yourself are adding this device right now "
            "and it shows this exact code. Never approve a code someone sent "
            "you: whoever holds that device will read your email."),
        "action": PAIR_PATH,
        "csrf": request.csrf_token(),
        "allow": env._("Approve"),
        "deny": env._("Refuse"),
    })


def _bounce(ask, **params):
    """Back to the app's deep link, ``state`` always attached.

    303 after the consent page's POST, so the browser does not resubmit the
    form.
    """
    if not ask["redirect"]:
        # Mode code : il n'y a nulle part où rebondir, la réponse est une page.
        return _code_page(ask, **params)
    redirect = ask["redirect"]
    sep = "&" if "?" in redirect else "?"
    query = urllib.parse.urlencode({**params, "state": ask["state"]})
    code = 303 if request.httprequest.method == "POST" else 302
    return wz_redirect(f"{redirect}{sep}{query}", code=code)


def _consent_page(ask):
    """The page telling the person what they are about to allow.

    No JavaScript, readable on a phone, in the user's language. Nothing secret
    on it: no token, no code. Every value that came from the URL is escaped
    (``Markup`` escapes what it interpolates).
    """
    env = request.env
    user = env.user
    hidden = Markup("").join(
        Markup('<input type="hidden" name="%s" value="%s"/>') % (name, ask[name])
        for name in ("mode", "redirect", "state", "code_challenge",
                     "code_challenge_method", "device_name"))
    device = Markup("")
    if ask["device_name"]:
        device = Markup("<dt>%s</dt><dd>%s</dd>") % (
            env._("Device"), ask["device_name"])
    page = Markup(
        '<!DOCTYPE html><html lang="%(lang)s"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>'
        '<meta name="robots" content="noindex"/>'
        "<title>Symbifox Mobile</title><style>%(style)s</style></head>"
        "<body><main><h1>%(title)s</h1>"
        "<dl><dt>%(l_account)s</dt><dd>%(name)s<br/><small>%(login)s</small></dd>"
        "%(device)s"
        "<dt>%(l_access)s</dt><dd>%(access)s</dd></dl>"
        "%(notice)s"
        '<form method="post" action="%(action)s">'
        '<input type="hidden" name="csrf_token" value="%(csrf)s"/>%(hidden)s'
        '<button class="yes" type="submit" name="decision" value="allow">%(allow)s</button>'
        '<button class="no" type="submit" name="decision" value="deny">%(deny)s</button>'
        "</form></main></body></html>"
    ) % {
        "lang": (env.lang or "en_US").split("_")[0],
        "style": _CONSENT_STYLE,
        # Le titre nomme ce qui demande. « Symbifox Mobile » sur la page
        # qu'un Thunderbird a ouverte ferait douter la personne au moment
        # précis où on lui demande de faire confiance.
        "title": (env._("A Symbifox client wants to access your account")
                  if ask.get("mode") == "code"
                  else env._("Symbifox Mobile wants to access your account")),
        "l_account": env._("Account"),
        "name": user.name or "",
        "login": user.login or "",
        "device": device,
        "l_access": env._("Access requested"),
        "access": env._("Your email"),
        # 🔴 En mode code, n'importe qui peut fabriquer ce lien avec SON propre
        # défi PKCE, l'envoyer à quelqu'un, puis lui demander de recopier le
        # code affiché : celui qui détient le vérificateur reçoit alors un
        # jeton sur la boîte d'autrui. PKCE et CSRF n'y peuvent rien, la
        # personne autorise elle-même. Seul l'avertissement s'interpose, au
        # moment où elle décide. La phrase du téléphone ne vaut pas ici : elle
        # parle d'une application sur le téléphone.
        "notice": (Markup('<p class="warn" role="alert">%s</p>') % env._(
                       "Only allow this if you yourself just opened the app you "
                       "are connecting. Never allow it, and never copy the code "
                       "shown next, because someone asked you to: whoever gets "
                       "that code can read your email.")
                   if ask.get("mode") == "code"
                   else Markup("<p>%s</p>") % env._(
                       "Only allow this if you just started signing in from the "
                       "app on your phone.")),
        "action": f"{BASE}/auth/consent",
        "csrf": request.csrf_token(),
        "hidden": hidden,
        "allow": env._("Allow"),
        "deny": env._("Deny"),
    }
    return request.make_response(page, headers=_CONSENT_HEADERS)


def _code_page(ask, **params):
    """Le code d'appariement, affiché pour être recopié (mode code).

    La page remplace le rebond vers le lien profond quand il n'y a pas de lien
    profond. Elle porte le nom de l'appareil demandeur : c'est ce qui permet de
    reconnaître qu'on apparie bien SON client de courriel. Mêmes en-têtes que la
    page de consentement, donc ni cadre, ni cache, ni référent.
    """
    env = request.env
    code = params.get("code") or ""
    erreur = params.get("error") or ""
    raisons = {
        "no_access": env._("This account is not an internal user."),
        "no_mailbox": env._("This account has no active mailbox to show."),
        "pkce_required": env._("The client did not send a valid PKCE challenge."),
        "access_denied": env._("Pairing refused."),
        "reauth_required": env._(
            "This session was opened by a device's token: sign in with your password "
            "to pair a new device."),
    }
    corps = Markup("<dt>%s</dt><dd><strong>%s</strong></dd>") % (
        env._("Pairing code"), code) if code else Markup("<dt>%s</dt><dd>%s</dd>") % (
        env._("Not paired"), raisons.get(erreur, erreur or env._("Unknown refusal")))
    device = Markup("")
    if ask.get("device_name"):
        device = Markup("<dt>%s</dt><dd>%s</dd>") % (env._("Device"), ask["device_name"])
    page = Markup(
        '<!DOCTYPE html><html lang="%(lang)s"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>'
        '<meta name="robots" content="noindex"/>'
        "<title>Symbifox</title><style>%(style)s</style></head>"
        "<body><main><h1>%(title)s</h1><dl>%(device)s%(corps)s</dl>"
        "<p>%(notice)s</p>%(warn)s</main></body></html>"
    ) % {
        "lang": (env.lang or "en_US").split("_")[0],
        "style": _CONSENT_STYLE,
        "title": env._("Pairing") if code else env._("Nothing was paired"),
        "device": device,
        "corps": corps,
        # Le délai et l'unicité viennent du modèle (`_issue_pending`) : les
        # écrire ici évite la question « combien de temps ai-je ? ».
        "notice": (env._("Copy this code into the client that asked for it. It is "
                         "good for three minutes and works once.") if code
                   else env._("You can close this page.")),
        # Même avertissement que la page de consentement, là où le code se lit :
        # « le client qui l'a demandé » peut être celui qui a fabriqué le lien.
        "warn": (Markup('<p class="warn" role="alert">%s</p>') % env._(
                     "Copy it only into the app you yourself just opened to "
                     "connect it. Never give it to someone who asks for it.")
                 if code else Markup("")),
    }
    return request.make_response(page, headers=_CONSENT_HEADERS)


def _authed(fn):
    """Resolve the bearer token, switch the env to its user, or 401."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kw):
        header = request.httprequest.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else None
        device = request.env["bf.email.mobile.device"]._resolve(token)
        if not device:
            return _json({"error": "unauthorized"}, 401)
        # 🔴 la route est `auth="public"` et l'app n'envoie pas de langue ;
        # sans la sienne, chaque `_()` rendu au téléphone sortait dans la source
        # anglaise pour un usager francophone.
        request.update_env(user=device.user_id.id, context=dict(
            request.env.context, lang=device.user_id.lang or request.env.lang))
        response = _dispatch(self, fn, device, *args, **kw)
        # 🔴 Le battement APRÈS la route, jamais avant. Il valide sur
        # son propre curseur ; écrit avant, il modifiait la ligne d'appareil
        # sous l'instantané déjà pris par ``_resolve``, et la route qui la
        # réécrivait ensuite (le quota d'envoi, /logout, /register_push)
        # tombait en 40001 au vidage : un rejeu complet de la requête, mesuré
        # à l'essai sur chaque premier envoi après une minute de silence.
        # Le vidage d'abord : une route qui a écrit la ligne la tient alors
        # verrouillée, et le battement (SKIP LOCKED) passe son tour au lieu de
        # valider par-dessus elle.
        request.env.flush_all()
        # Le battement est fait au mieux, et il passe après les effets
        # externes de la route (le message déjà déplacé côté IMAP, l'avis
        # parti). Une panne du sien (pool de connexions épuisé, par exemple)
        # ne doit pas changer une route réussie en 500 annulé : on la note et
        # on rend la réponse. Le vidage ci-dessus reste hors de cette garde,
        # son 40001 doit remonter tel quel pour qu'Odoo rejoue.
        try:
            device._touch_last_seen()
        except Exception as exc:
            _logger.warning("Mobile mail API: battement non écrit (%s)",
                            type(exc).__name__)
        return response
    return wrapper


def _dispatch(self, fn, device, *args, **kw):
    """Appelle la route et traduit ses erreurs en réponses JSON."""
    try:
        return fn(self, device, *args, **kw)
    except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
        # ⚠️ Pas à nous. Sur un conflit d'écriture, Odoo rejoue la requête
        # entière (``service.model.retrying``, jusqu'à cinq fois) — mais
        # seulement si l'exception lui parvient. L'attraper ci-dessous en
        # « unexpected error » changeait un conflit d'une milliseconde en
        # 500 définitif, et l'app annulait le geste.
        raise
    # 🔴 Un refus ANNULE la transaction. Rendre une réponse ici
    # est un retour normal pour Odoo, qui valide alors ce qui a été écrit
    # avant l'erreur : le jeton anti-doublon de l'envoi (réservé avant les
    # gardes), les fiches contact créées pour les destinataires, les pièces
    # jointes déjà rattachées. Le téléphone, qui rejouait avec le même
    # jeton après avoir corrigé, recevait « doublon » et affichait « envoyé »
    # alors que rien n'était parti.
    except (UserError, AccessError) as exc:
        request.env.cr.rollback()
        return _json({"error": str(exc)}, 400)
    except (TypeError, ValueError) as exc:
        # Almost always a malformed parameter (a string where an int was
        # expected, a bad thread key). That is the caller's mistake, so it
        # gets a 400 — a 500 would tell the app to retry forever.
        request.env.cr.rollback()
        _logger.info("Mobile mail API: bad request — %s", exc)
        return _json({"error": "bad_request"}, 400)
    except Exception:
        request.env.cr.rollback()
        _logger.exception("Mobile mail API: unexpected error")
        return _json({"error": "server_error"}, 500)


def _org_tz():
    """Le fuseau de l'organisation, pour l'horloge de Symbifox Mobile.

    Celui de ``bf_timezone.default_tz`` (lu tel quel : ce module n'en dépend
    pas), sinon celui de la fiche de la société. Un nom que pytz ne connaît pas
    rend "" : l'appli n'affiche alors rien plutôt qu'une heure fausse.
    """
    env = request.env
    tz = (env["ir.config_parameter"].sudo().get_param("bf_timezone.default_tz") or "").strip()
    if not tz:
        tz = (env.company.partner_id.tz or "").strip()
    return tz if tz in pytz.all_timezones_set else ""

class BfEmailMobileApi(http.Controller):

    # ── Discovery ─────────────────────────────────────────────────────
    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        """Capability probe. The app hits this on both module APIs to decide
        which tabs to show, before anyone has logged in."""
        module = request.env["ir.module.module"].sudo().search(
            [("name", "=", "bf_email_management")], limit=1)
        return _json({
            "ok": True,
            "module": "bf_email_management",
            # Le délai de péremption locale : voir `_peremption_locale`.
            "wipe_after_days": _peremption_locale(request.env),
            "api": API_VERSION,
            "version": module.installed_version or "",
            # Public on purpose: the app themes its instance and login screens
            # before anyone has signed in. Colours and a company name are not
            # a disclosure — the domain already says whose server this is.
            "branding": request.env["bf.email"].sudo()._mobile_branding(),
            # L'appariement approuvé depuis un autre appareil.
            "pairing_approval": request.env["bf.email.pairing.request"]._enabled(),
        })

    # ── Auth (web-login capture) ──────────────────────────────────────
    #
    # 🔴 Two steps since the audit of 2026-09-08 (S-M1). The GET used to issue
    # the pairing code and bounce straight to the app scheme: a third-party app
    # on the phone declaring that scheme could open the URL in the browser where
    # the person is already signed in and pair a device without them seeing
    # anything. PKCE cannot help, since that very app made the challenge. The
    # GET now shows what is being asked; only an « Allow » POST, CSRF token
    # included, issues the code.
    @http.route(f"{BASE}/auth/start", type="http", auth="user", methods=["GET"],
                csrf=False)
    def auth_start(self, **kw):
        """Validate the pairing request and render the consent page.

        No code is issued here. Failures come back through the deep link as
        ``?error=…`` rather than as an HTML page. The app chains this against
        both module APIs in one browser session; a dead-end error page on the
        first leg would strand the whole login instead of just disabling one
        tab.
        """
        error, ask = self._pairing_request(kw)
        if error is not None:
            return error
        return _consent_page(ask)

    @http.route(f"{BASE}/auth/consent", type="http", auth="user",
                methods=["POST"], csrf=True)
    def auth_consent(self, **kw):
        """The consent page's answer. ``csrf=True``: without the session's
        token, Odoo refuses the POST before calling us.

        ⚠️ Everything is RE-VALIDATED: hidden fields come from the browser, so
        from anyone. The user comes from the session, never from the form.
        """
        error, ask = self._pairing_request(kw)
        if error is not None:
            return error
        if kw.get("decision") != "allow":
            _logger.info("Mobile mail API: pairing denied by %s on the consent "
                         "page", request.env.user.login)
            return _bounce(ask, error="access_denied")
        code = request.env["bf.email.mobile.device"]._issue_pending(
            request.env.user.id, name=ask["device_name"],
            challenge=ask["code_challenge"])
        return _bounce(ask, code=code)

    def _pairing_request(self, kw):
        """Validate a pairing request: ``(error response, None)`` or
        ``(None, request)``. ONE definition for the GET and the POST, or the
        consent page would end up accepting what the start page refuses."""
        mode = "code" if _mode_code(kw) else ""
        redirect = "" if mode else (kw.get("redirect") or "")
        if not mode and not _allowed_redirect(redirect):
            return request.make_response(
                request.env._("Redirect not allowed."), status=400,
                headers=[("Content-Type", "text/plain; charset=utf-8")]), None
        ask = {
            "mode": mode,
            "redirect": redirect,
            "state": kw.get("state") or "",
            "code_challenge": (kw.get("code_challenge") or "").strip(),
            "code_challenge_method": (kw.get("code_challenge_method") or "S256").upper(),
            "device_name": (kw.get("device_name") or "").strip()[:80],
        }

        user = request.env.user
        # No dedicated group on this module: bf.email is owner-scoped and open
        # to every internal user. What actually decides whether the app is
        # useful is owning a mailbox.
        if not user.has_group("base.group_user"):
            return _bounce(ask, error="no_access"), None
        # Une session ouverte par le
        # jeton d'un poste n'apparie pas de nouvel appareil. Sinon un jeton volé
        # se donnait, par ce chemin-ci, un héritier sans lignée qui échappait à
        # la chaîne refusée, au plafond et à la révocation en cascade.
        if request.session.get("bf_email_device_id"):
            return _bounce(ask, error="reauth_required"), None
        has_account = request.env["bf.email.account"].sudo().search_count([
            ("user_id", "=", user.id), ("active", "=", True)])
        if not has_account:
            return _bounce(ask, error="no_mailbox"), None

        # PKCE is mandatory. A custom app scheme is not exclusive on Android:
        # without a challenge, a code intercepted by another app would be
        # traded for a bearer token on the person's mailbox.
        #
        # No grace period, deliberately: devices already paired
        # keep their token and never come back through the exchange. Only a NEW
        # login started from a pre-lot APK breaks, and it breaks loudly, here,
        # with a readable reason.
        if not ask["code_challenge"] or ask["code_challenge_method"] != "S256":
            _logger.info(
                "Mobile mail API: pairing refused, PKCE challenge missing or "
                "method %s not accepted", ask["code_challenge_method"])
            return _bounce(ask, error="pkce_required"), None
        return None, ask

    @http.route(f"{BASE}/auth/exchange", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def auth_exchange(self, **kw):
        data = _body(**kw)
        device = request.env["bf.email.mobile.device"]._exchange(
            (data.get("code") or "").strip(),
            (data.get("code_verifier") or "").strip())
        if not device:
            return _json({"error": "invalid_or_expired_code"}, 401)
        # Handed out once, then sealed: only the hash stays in the database.
        jeton = device.sudo().device_token
        device._seal()
        request.update_env(user=device.user_id.id, context=dict(
            request.env.context, lang=device.user_id.lang or request.env.lang))
        return _json({
            "token": jeton,
            "user_id": device.user_id.id,
            "config": request.env["bf.email"].get_mobile_config(),
        })

    # ── Auth (approved from another device) ─────────────
    #
    # Le poste neuf demande un code court et l'affiche ; un appareil déjà
    # apparié (ou une session web ouverte) l'approuve ; le poste neuf, qui
    # interroge avec son secret long, reçoit le jeton. Toutes les bornes sont
    # dans ``bf.email.pairing.request``.
    @http.route(f"{BASE}/auth/device/start", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def auth_device_start(self, **kw):
        data = _body(**kw)
        erreur, reponse = request.env["bf.email.pairing.request"]._start(
            data.get("device_name"), data.get("platform"),
            request.httprequest.remote_addr)
        if erreur == "disabled":
            return _json({"error": "disabled"}, 403)
        if erreur:
            return _json({"error": erreur}, 429)
        return _json(reponse)

    @http.route(f"{BASE}/auth/device/cancel", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def auth_device_cancel(self, **kw):
        """Le poste neuf renonce (« Annuler », nouvelle demande, page fermée) :
        sa place se libère sans attendre dix minutes. Même réponse dans tous
        les cas : rien à apprendre ici."""
        request.env["bf.email.pairing.request"]._annuler(
            _body(**kw).get("device_code"))
        return _json({"ok": True})

    @http.route(f"{BASE}/auth/device/poll", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def auth_device_poll(self, **kw):
        data = _body(**kw)
        statut, appareil = request.env["bf.email.pairing.request"]._poll(
            data.get("device_code"))
        if statut == "disabled":
            return _json({"error": "disabled"}, 403)
        if statut != "approved":
            return _json({"status": statut})
        jeton = appareil.sudo().device_token
        appareil._seal()
        request.update_env(user=appareil.user_id.id, context=dict(
            request.env.context, lang=appareil.user_id.lang or request.env.lang))
        return _json({
            "status": "approved",
            "token": jeton,
            "user_id": appareil.user_id.id,
            "config": request.env["bf.email"].get_mobile_config(),
        })

    @http.route(f"{BASE}/auth/device/lookup", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def auth_device_lookup(self, device, **kw):
        erreur, demande = self._demande_par_code(device, _body(**kw))
        if erreur is not None:
            return erreur
        return _json(demande._details())

    @http.route(f"{BASE}/auth/device/approve", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def auth_device_approve(self, device, **kw):
        data = _body(**kw)
        # Une décision absente ou mal écrite n'est ni un oui ni un non.
        if data.get("decision") not in ("allow", "deny"):
            return _json({"error": "bad_request"}, 400)
        erreur, demande = self._demande_par_code(device, data)
        if erreur is not None:
            return erreur
        approuver = data.get("decision") == "allow"
        if approuver and not demande._eligible(request.env.user):
            return _json({"error": "no_mailbox"}, 403)
        issue = demande._decider(request.env.user, approuver, approver_device=device)
        if issue is False:
            return _json({"error": "not_found"}, 404)
        if issue is not True:
            # « chain_refused » ou « approval_limit » : la demande reste en
            # attente, une autre personne ou un autre appareil peut l'approuver.
            return _json({"error": issue}, 403)
        return _json({"ok": True, "decision": "allow" if approuver else "deny",
                      "device_name": demande.device_name or ""})

    @http.route(PAIR_PATH, type="http", auth="user", methods=["GET", "POST"],
                csrf=True)
    def pair_web(self, **kw):
        """Approuver depuis une session web ouverte. Le code se TAPE : un lien
        qui le porterait tout rempli ferait de « clique et approuve » une
        hameçonnade d'un seul geste. ``csrf=True`` couvre le POST."""
        env = request.env
        Req = env["bf.email.pairing.request"]
        if not Req._enabled():
            return _pair_page(env._("Approve a new device"), Markup("<p>%s</p>") % env._(
                "This feature is turned off on this instance."))
        # Un usager portail n'a pas de boîte : il ne cherche ni ne refuse rien.
        if env.user.share:
            return _pair_page(env._("Approve a new device"), Markup("<p>%s</p>") % env._(
                "Your account has no mailbox in Symbifox."))
        if request.httprequest.method != "POST":
            return _pair_form()
        # Une session ouverte par le jeton d'un poste approuve AU NOM de ce
        # poste : la trace le nomme, et les bornes de l'appareil s'appliquent
        # (pas de chaîne, deux approbations par jour).
        cle_poste = request.session.get("bf_email_device_id")
        approbateur = env["bf.email.mobile.device"].sudo().browse(cle_poste or [])
        approbateur = approbateur.exists().filtered("active")
        # La session porte un poste qui n'est plus actif : elle n'approuve
        # rien, ni au nom du poste, ni « en web » sur le plafond de la personne.
        if cle_poste and not approbateur:
            return _pair_form(env._(
                "This session was opened by a device that is no longer paired. "
                "Sign in with your password."))
        # Les essais manqués se comptent dans la session : cinq en dix minutes.
        maintenant = fields.Datetime.now().timestamp()
        echecs = [t for t in request.session.get(PAIR_SESSION_KEY, [])
                  if maintenant - t < 600]
        if len(echecs) >= 5:
            return _pair_form(env._("Too many attempts. Try again in ten minutes."))
        demande = Req._par_code(kw.get("user_code"))
        if not demande:
            request.session[PAIR_SESSION_KEY] = echecs + [maintenant]
            return _pair_form(env._("This code is unknown or has expired."))
        decision = kw.get("decision")
        if decision not in ("allow", "deny"):
            return _pair_details(demande)
        approuver = decision == "allow"
        if approuver and not Req._eligible(env.user):
            return _pair_form(env._("Your account has no mailbox in Symbifox."))
        issue = demande._decider(env.user, approuver, approver_device=approbateur or None)
        if issue is False:
            return _pair_form(env._("This code is unknown or has expired."))
        if issue == "chain_refused":
            return _pair_form(env._(
                "This session was opened by a device that was itself approved this "
                "way: it cannot approve another one. Sign in with your password."))
        if issue == "approval_limit":
            return _pair_form(env._(
                "You have already approved two devices in the last 24 hours. "
                "Try again tomorrow, or pair this device with its code."))
        return _pair_page(env._("Approve a new device"), Markup("<p>%s</p>") % (
            env._("Device approved. It finishes connecting on its own within a few "
                  "seconds.") if approuver else env._("Request refused.")))

    def _demande_par_code(self, device, data):
        """La demande que vise ``user_code``, ou la réponse d'erreur. Un code
        inconnu compte contre l'appareil qui l'essaie."""
        Req = request.env["bf.email.pairing.request"]
        if not Req._enabled():
            return _json({"error": "disabled"}, 403), None
        if Req._essais_epuises(device):
            return _json({"error": "too_many_attempts"}, 429), None
        demande = Req._par_code(data.get("user_code"))
        if not demande:
            Req._noter_echec(device)
            return _json({"error": "not_found"}, 404), None
        return None, demande

    @http.route(f"{BASE}/logout", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def logout(self, device, **kw):
        device.sudo().write({"active": False, "push_endpoint": False})
        return _json({"ok": True})

    # ── Bootstrap ─────────────────────────────────────────────────────
    @http.route(f"{BASE}/config", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def config(self, device, **kw):
        data = request.env["bf.email"].get_mobile_config()
        data["org_tz"] = _org_tz()
        return _json(data)

    # ── Reading ───────────────────────────────────────────────────────
    @http.route(f"{BASE}/threads", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def threads(self, device, **kw):
        return _json(request.env["bf.email"].get_mobile_threads(
            filter_name=kw.get("filter") or "inbox",
            search=kw.get("search") or None,
            account_id=int(kw["account_id"]) if kw.get("account_id") else None,
            offset=int(kw.get("offset") or 0),
            limit=int(kw.get("limit") or 25),
            # Default on: folding is what makes this a mail app rather than a
            # message log, so an old client that never sends the flag keeps
            # the behaviour it was written against.
            grouped=kw.get("grouped", "1") not in ("0", "false", "False"),
        ))

    @http.route(f"{BASE}/conversation", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def conversation(self, device, **kw):
        if not kw.get("thread_key"):
            return _json({"error": "missing_thread_key"}, 400)
        return _json(request.env["bf.email"].get_mobile_conversation(
            kw["thread_key"], load_images=_flag(kw.get("load_images"))))

    @http.route(f"{BASE}/message", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def message(self, device, **kw):
        if not kw.get("id"):
            return _json({"error": "missing_id"}, 400)
        return _json(request.env["bf.email"].get_mobile_message(
            int(kw["id"]), load_images=_flag(kw.get("load_images"))))

    @http.route(f"{BASE}/images/allow", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def images_allow(self, device, **kw):
        """« Toujours afficher les images » de cet expéditeur."""
        data = _body(**kw)
        if not data.get("email_id") or data.get("kind") not in ("sender", "domain"):
            return _json({"error": "missing_parameters"}, 400)
        return _json(request.env["bf.email"].mobile_allow_remote_images(
            data["email_id"], data["kind"]))

    @http.route(f"{BASE}/images/forget", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def images_forget(self, device, **kw):
        """Retire l'expéditeur et son domaine des images autorisées."""
        data = _body(**kw)
        if not data.get("email_id"):
            return _json({"error": "missing_parameters"}, 400)
        return _json(request.env["bf.email"].mobile_forget_remote_images(
            data["email_id"]))

    @http.route(f"{BASE}/attachment", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def attachment(self, device, **kw):
        """Stream one attachment.

        Indexed by position in the message's own attachment list, never by
        ir.attachment id: the id space is global, and a device that could name
        an arbitrary one would be reading the whole filestore.
        """
        if not kw.get("email_id") or kw.get("idx") is None:
            return _json({"error": "missing_parameters"}, 400)
        record = request.env["bf.email"].browse(int(kw["email_id"])).exists()
        if not record or record.user_id.id != request.env.uid:
            return _json({"error": "not_found"}, 404)
        found = record._mobile_attachment_bytes(
            int(kw["idx"]), max_bytes=ATTACHMENT_MAX_BYTES)
        if found is TOO_LARGE:
            return _json({"error": "too_large"}, 413)
        if not found:
            return _json({"error": "not_found"}, 404)
        name, mimetype, payload = found
        return request.make_response(payload, headers=[
            ("Content-Type", mimetype),
            ("Content-Length", str(len(payload))),
            ("Content-Disposition",
             "attachment; filename*=UTF-8''%s" % urllib.parse.quote(name)),
            # Attachment bytes must not sit in a shared proxy cache.
            ("Cache-Control", "private, max-age=0, no-store"),
        ])

    # ── Compteurs ─────────────────────────────────────────────────────
    @http.route(f"{BASE}/counts", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def counts(self, device, **kw):
        """Les seuls totaux, relus à part de la liste.

        ⚠️ Cette route existe parce que l'app n'avait AUCUN moyen de rafraîchir
        ses pastilles : elles ne descendaient qu'à l'ouverture de l'écran et
        dans la réponse d'une mutation faite depuis le téléphone. Un courriel
        qui arrivait, un ménage fait au navigateur, ou simplement OUVRIR un fil
        — qui marque lu côté serveur — laissaient « Non lus · 5 » au-dessus
        d'une liste qui n'avait plus rien à lire. Tirer pour rafraîchir n'y
        changeait rien. Répondre les totaux sans la page de courriels rend le
        rafraîchissement assez léger pour être fait à chaque relecture.
        """
        return _json({"counts": request.env["bf.email"]._mobile_counts(
            grouped=_grouped(kw))})

    # ── Triage ────────────────────────────────────────────────────────
    @http.route(f"{BASE}/mark_read", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def mark_read(self, device, **kw):
        data = _body(**kw)
        counts = request.env["bf.email"].mobile_mark_read(
            data.get("email_ids"), grouped=_grouped(data))
        return _json({"ok": True, "counts": counts})

    @http.route(f"{BASE}/handle", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def handle(self, device, **kw):
        data = _body(**kw)
        counts = request.env["bf.email"].mobile_set_handled(
            # 🔴 `_flag` et non `bool` : voir /report. Form-encodé,
            # `handled=false` valait `True` — et c'est par ici que l'appli
            # ANNULE un signalement (`action_unhandle`) : le geste d'annulation
            # rangeait de nouveau au lieu de défaire.
            data.get("email_ids"), handled=_flag(data.get("handled", True)),
            grouped=_grouped(data))
        return _json({"ok": True, "counts": counts})

    @http.route(f"{BASE}/noise", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def noise(self, device, **kw):
        """« Bruit ». ``noise=false`` défait : ce n'est pas du bruit."""
        data = _body(**kw)
        Email = request.env["bf.email"]
        if _flag(data.get("noise", True)):
            counts = Email.mobile_mark_noise(
                data.get("email_ids"), grouped=_grouped(data))
        else:
            counts = Email.mobile_unmark_noise(
                data.get("email_ids"), grouped=_grouped(data))
        return _json({"ok": True, "counts": counts})

    @http.route(f"{BASE}/trash", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def trash(self, device, **kw):
        """« Supprimer » : la corbeille IMAP, refusée sur un courriel
        classé. « Annuler » repasse par `/handle` à faux : le seul identifiant
        envoyé suffit (le serveur retrouve le fil jeté), `trashed_ids` aussi."""
        data = _body(**kw)
        result = request.env["bf.email"].mobile_trash(
            data.get("email_ids"), grouped=_grouped(data))
        return _json({"ok": True, **result})

    @http.route(f"{BASE}/flag", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def flag(self, device, **kw):
        """L'étoile. ``flagged`` booléen JSON, exigé : voir
        ``mobile_set_flagged``. Rend l'étoile de chaque message après le geste."""
        data = _body(**kw)
        flagged = request.env["bf.email"].mobile_set_flagged(
            data.get("email_ids"), _flag_exige(data.get("flagged")))
        return _json({"ok": True, "flagged": flagged})

    @http.route(f"{BASE}/snooze", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def snooze(self, device, **kw):
        data = _body(**kw)
        counts = request.env["bf.email"].mobile_snooze(
            data.get("email_ids"), data.get("until_ms"),
            grouped=_grouped(data))
        return _json({"ok": True, "counts": counts})

    @http.route(f"{BASE}/attachment/upload", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def attachment_upload(self, device, **kw):
        """Stage one outbound file, returning the id a send can reference.

        Multipart rather than base64-in-JSON: phone attachments are photos and
        PDFs, and base64 would inflate every one of them by a third over a
        mobile link.

        The returned id is only usable by this device, for this user, once —
        see ``_mobile_claim_uploads``.
        """
        upload = request.httprequest.files.get("file")
        if upload is None:
            return _json({"error": "missing_file"}, 400)
        content = upload.read(UPLOAD_SINGLE_MAX + 1)
        if not content:
            return _json({"error": "empty_file"}, 400)
        if len(content) > UPLOAD_SINGLE_MAX:
            return _json({"error": "too_large"}, 413)
        return _json(request.env["bf.email"].mobile_stage_upload(
            device,
            filename=upload.filename,
            content=content,
            mimetype=upload.mimetype,
        ))

    # ── Sending ───────────────────────────────────────────────────────
    @http.route(f"{BASE}/reply", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def reply(self, device, **kw):
        data = _body(**kw)
        if not data.get("email_id"):
            return _json({"error": "missing_email_id"}, 400)
        record = request.env["bf.email"].browse(int(data["email_id"])).exists()
        if not record or record.user_id.id != request.env.uid:
            return _json({"error": "not_found"}, 404)
        return _json(record.mobile_reply(
            mode=data.get("mode") or "reply",
            body=data.get("body") or "",
            to=data.get("to"),
            cc=data.get("cc"),
            device=device,
            attachment_ids=data.get("attachment_ids"),
            client_token=data.get("client_token"),
            body_is_html=bool(data.get("body_is_html")),
            bcc=data.get("bcc"),
            subject=data.get("subject"),
            identity_id=data.get("identity_id"),
            scheduled_ms=data.get("scheduled_ms"),
        ))

    @http.route(f"{BASE}/reply/prepare", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def reply_prepare(self, device, **kw):
        """Ce qu'une réponse enverrait : destinataires, objet, adresse.

        En lecture seule, et sans créer de fiche contact : ouvrir un composeur
        n'est pas envoyer.
        """
        try:
            email_id = int(kw.get("email_id") or 0)
        except (TypeError, ValueError):
            email_id = 0
        if not email_id:
            return _json({"error": "missing_email_id"}, 400)
        record = request.env["bf.email"].browse(email_id).exists()
        if not record or record.user_id.id != request.env.uid:
            return _json({"error": "not_found"}, 404)
        return _json(record.mobile_reply_prepare(mode=kw.get("mode") or "reply"))

    @http.route(f"{BASE}/compose", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def compose(self, device, **kw):
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_compose(
            to=data.get("to"),
            subject=data.get("subject"),
            body=data.get("body") or "",
            cc=data.get("cc"),
            res_model=data.get("res_model"),
            res_id=data.get("res_id"),
            device=device,
            attachment_ids=data.get("attachment_ids"),
            client_token=data.get("client_token"),
            body_is_html=bool(data.get("body_is_html")),
            bcc=data.get("bcc"),
            identity_id=data.get("identity_id"),
            scheduled_ms=data.get("scheduled_ms"),
        ))

    # ── Envois programmés ────────────────────────────────────
    @http.route(f"{BASE}/scheduled", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def scheduled(self, device, **kw):
        return _json(request.env["bf.email"].mobile_scheduled(
            offset=int(kw.get("offset") or 0),
            limit=int(kw.get("limit") or 25),
        ))

    @http.route(f"{BASE}/scheduled/unschedule", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def scheduled_unschedule(self, device, **kw):
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_unschedule(data.get("id")))

    # ── Brouillons du poste ──────────────────────────────────
    # Le téléphone garde les siens dans un fichier local ; ces routes servent
    # l'AUTRE pile, celle qu'« Enregistrer comme brouillon » pose au poste.
    # Seuls les vrais brouillons remontent : un envoi différé part de lui-même
    # à sa date, et une note interne ne sort jamais par courriel.

    @http.route(f"{BASE}/drafts", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def drafts(self, device, **kw):
        return _json(request.env["bf.email"].mobile_drafts(
            offset=int(kw.get("offset") or 0),
            limit=int(kw.get("limit") or 25),
            search=kw.get("search"),
        ))

    @http.route(f"{BASE}/draft", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def draft(self, device, **kw):
        return _json(request.env["bf.email"].mobile_draft(kw.get("id")))

    @http.route(f"{BASE}/draft/save", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def draft_save(self, device, **kw):
        """Réécrire un brouillon du poste.

        ⚠️ Écriture PARTIELLE : une clé absente du corps de la requête n'est
        pas touchée. ``data.get`` rendrait ``None`` aussi bien pour « efface
        l'objet » que pour « je ne parle pas de l'objet » ; le test
        d'appartenance distingue les deux, et c'est ce qui permet à l'app de
        n'envoyer que ce que la personne a modifié.
        """
        data = _body(**kw)
        result = request.env["bf.email"].mobile_draft_save(
            draft_id=data.get("id"),
            device=device,
            base_version=data.get("version"),
            subject=data.get("subject") if "subject" in data else None,
            body=data.get("body") if "body" in data else None,
            body_is_html=bool(data.get("body_is_html")),
            to=data.get("to") if "to" in data else None,
            attachment_ids=(data.get("attachment_ids")
                            if "attachment_ids" in data else None),
            # 🔴 `_flag` et non la valeur brute, et c'est la DEUXIÈME fois dans ce
            # fichier : `_body` retombe sur `kw` quand le Content-Type est mauvais —
            # chemin SUPPORTÉ et documenté — et tout arrive alors en CHAÎNE.
            # `bool("false")` vaut True, donc décocher aurait RECOCHÉ la case, puis
            # fait refuser la sauvegarde à quelqu'un qui venait de la décocher.
            # `/handle` et `/report` ont payé exactement ça, et le
            # module porte deux essais de non-régression pour ce défaut.
            # ⚠️ `is not None` et non `in data` : un client qui sérialise un booléen
            # nul émet `"citation_attendue": null`, et `_flag(None)` rendrait False —
            # la porte se lèverait TOUTE SEULE sur un brouillon posé par l'intégration
            # qui rédige, sur un dossier client. Ici, l'échec va du côté sûr.
            citation_attendue=(_flag(data["citation_attendue"])
                               if data.get("citation_attendue") is not None
                               else None),
        )
        # 200 et non 409, comme le doublon d'envoi juste au-dessus : le client
        # lit l'issue dans la charge utile, et `ApiClient` ne remonte d'un
        # statut d'erreur que la clé `error`. Un 409 ferait donc perdre à
        # l'app la version du serveur qu'on prend soin de lui rendre.
        return _json(result)

    @http.route(f"{BASE}/draft/send", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def draft_send(self, device, **kw):
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_draft_send(
            draft_id=data.get("id"), base_version=data.get("version")))

    @http.route(f"{BASE}/draft/delete", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def draft_delete(self, device, **kw):
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_draft_delete(
            draft_id=data.get("id")))

    # ── Odoo-side actions ─────────────────────────────────────────────
    @http.route(f"{BASE}/contacts", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def contacts(self, device, **kw):
        """Address-book completion for the composer's To/Cc fields.

        ``groups=1`` ajoute les groupes de destinataires, chacun portant ses
        membres dépliés. Le drapeau est explicite pour que le
        client 2.37, qui attend une adresse par entrée, ne change pas de
        comportement sans mise à jour.
        """
        return _json(request.env["bf.email"].mobile_search_contacts(
            kw.get("q") or "", limit=int(kw.get("limit") or 20),
            include_groups=str(kw.get("groups") or "") in ("1", "true", "True")))

    @http.route(f"{BASE}/records", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authed
    def records(self, device, **kw):
        return _json(request.env["bf.email"].mobile_search_records(
            kw.get("model") or "", kw.get("q") or "",
            limit=int(kw.get("limit") or 20)))

    @http.route(f"{BASE}/route", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def route(self, device, **kw):
        data = _body(**kw)
        if not (data.get("email_id") and data.get("res_model")
                and data.get("res_id")):
            return _json({"error": "missing_parameters"}, 400)
        record = request.env["bf.email"].browse(int(data["email_id"])).exists()
        if not record or record.user_id.id != request.env.uid:
            return _json({"error": "not_found"}, 404)
        return _json(record.mobile_route(data["res_model"], int(data["res_id"])))

    @http.route(f"{BASE}/spawn", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def spawn(self, device, **kw):
        data = _body(**kw)
        if not (data.get("email_id") and data.get("kind")):
            return _json({"error": "missing_parameters"}, 400)
        record = request.env["bf.email"].browse(int(data["email_id"])).exists()
        if not record or record.user_id.id != request.env.uid:
            return _json({"error": "not_found"}, 404)
        return _json(record.mobile_spawn(data["kind"]))

    # ── Extension Thunderbird ────────────────────────────────
    @http.route(f"{BASE}/extension/open", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_open(self, device, **kw):
        """Le courriel affiché dans un client de courriel, et son contexte.

        🔴 Un seul aller-retour pour trois blocs (le courriel, le contexte
        client, les réglages du moment). Trois routes feraient trois allers-
        retours EN SÉRIE, et depuis un poste lointain chacun peut coûter plus de
        200 ms : le panneau s'ouvrirait en deux tiers de seconde de
        latence pure, pour rien.

        L'en-tête ``Message-ID`` est la clé, jamais l'UID IMAP : l'archivage le
        laisse périmé derrière lui, et le miroir du module le sait déjà.

        ⛔ Ne marque PAS le courriel lu, contrairement à ``/message`` : le
        panneau s'ouvre sur un clic, pas sur l'affichage, et c'est le drapeau
        ``Seen`` d'IMAP qui porte déjà la lecture. Marquer ici rendrait « lu » un
        courriel dont on a seulement regardé le dossier client.
        """
        # `str()` et non la valeur brute : un paramètre répété ou mal formé
        # ferait lever `AttributeError` ici, que le décorateur ne traduit pas en
        # 400 mais en 500, c'est-à-dire « réessaie indéfiniment ».
        header = str(kw.get("header") or "")
        # ⚠️ « <> » n'est pas un en-tête : sans ce contrôle il tombait en 404,
        # et le client aurait lu « ce courriel n'est pas dans Symbifox » sur ce
        # qui est une requête fautive.
        if not "".join(header.split()).strip("<>"):
            return _json({"error": "missing_header"}, 400)
        data = request.env["bf.email"].extension_open(header)
        if not data:
            # 404 et non 200 avec un corps vide : le panneau doit pouvoir dire
            # « ce courriel n'est pas dans Symbifox » sans deviner.
            return _json({"error": "not_found"}, 404)
        return _json(data)

    @http.route(f"{BASE}/extension/identities", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_identities(self, device, **kw):
        """Les identités d'envoi et leur signature, pour le poste.

        Route séparée de ``/extension/open`` à dessein : celle-là s'appelle à
        CHAQUE courriel affiché, celle-ci une fois au démarrage du client. Les
        coller ensemble ferait voyager huit kilo-octets de signature à chaque
        ouverture du panneau, pour une donnée qui ne change pas de la journée.
        """
        return _json(request.env["bf.email"].extension_identities())

    @http.route(f"{BASE}/extension/resolve", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_resolve(self, device, **kw):
        """Apparier plusieurs Message-ID d'un coup, sans leur contexte client.

        POST et non GET bien que ce soit une lecture : elle prend une LISTE,
        comme /handle et /snooze, et une liste en paramètres d'URL se tronque
        sans le dire. Un Message-ID fait souvent cent caractères ; vingt d'un
        coup dépassent ce que des serveurs mandataires acceptent en ligne de
        requête.

        ⛔ Ne marque rien comme lu, ne change rien.
        """
        data = _body(**kw)
        entetes = data.get("headers")
        if not isinstance(entetes, list):
            return _json({"error": "missing_headers"}, 400)
        return _json(request.env["bf.email"].extension_resolve(entetes))

    # ── Extension de navigateur ──────────────────────────────────────
    @http.route(f"{BASE}/extension/arrivals", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_arrivals(self, device, **kw):
        """Ce qui fait surface depuis le plancher, filtré comme l'avis d'Odoo.

        Lecture seule : rien n'est marqué lu, rien n'est annoncé ailleurs.
        ``open`` est la liste des avis encore affichés sur le poste, pour
        savoir lesquels retirer (lus, traités ou reportés ailleurs).
        """
        resultat = request.env["bf.email"].extension_arrivals(
            since=kw.get("since"), open_ids=kw.get("open"), top=kw.get("top"))
        # L'origine de l'extension : le cadre du panneau latéral ne s'ouvre
        # qu'à elle (models/bf_email_cadre_navigateur.py, 80.0).
        resultat["frame"] = device._navigateur_declarer_origine(kw.get("ext"))
        return _json(resultat)

    @http.route(f"{BASE}/extension/rows", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_rows(self, device, **kw):
        """Le détail des seules lignes que le poste n'a pas encore annoncées."""
        return _json(request.env["bf.email"].extension_rows(
            kw.get("ids"), detail=kw.get("detail")))

    @http.route(f"{BASE}/extension/seen", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_seen(self, device, **kw):
        """« Vu » : retirer aussi l'avis des onglets Odoo, sans rien écrire."""
        data = _body(**kw)
        return _json(request.env["bf.email"].extension_seen(
            data.get("email_ids")))

    @http.route(f"{BASE}/extension/snooze", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_snooze(self, device, **kw):
        """« Reporter » : la durée réglée sur le compte, comme l'avis d'Odoo."""
        data = _body(**kw)
        return _json(request.env["bf.email"].extension_snooze(
            data.get("email_id")))

    # ── Réglages du poste, d'un poste à l'autre ──────────────
    @http.route(f"{BASE}/extension/settings", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_settings(self, device, **kw):
        return _json(request.env["bf.email"].extension_settings())

    @http.route(f"{BASE}/extension/settings", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_settings_save(self, device, **kw):
        data = _body(**kw)
        try:
            return _json(request.env["bf.email"].extension_settings_save(
                data.get("settings")))
        except ValueError as exc:
            return _json({"error": str(exc)}, 400)

    # ── Agendas et contacts de l'instance ───────────────────
    @http.route(f"{BASE}/extension/dav", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_dav(self, device, **kw):
        """Adresses, agendas et carnets de la personne, et si CE poste a déjà
        sa clé. 404 ``dav_absent`` sans bf_dav_server. Ne rend jamais la clé."""
        etat = device._bf_dav_etat()
        if etat is None:
            return _json({"error": "dav_absent"}, 404)
        return _json(etat)

    @http.route(f"{BASE}/extension/dav/key", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_dav_key(self, device, **kw):
        """La clé ``dav`` de ce poste, en clair, une seule fois.

        409 ``key_exists`` quand il en a déjà une, sauf ``replace: true`` : la
        remplacer coupe le client qui s'en sert, l'extension le fait confirmer.
        🔴 ``no-store`` : la réponse porte un secret, aucun cache ne la garde.
        """
        if not device._bf_dav_disponible(request.env):
            return _json({"error": "dav_absent"}, 404)
        data = _body(**kw)
        rendu = device._bf_dav_emettre(remplacer=data.get("replace") is True)
        if rendu is None:
            return _json({"error": "key_exists"}, 409)
        reponse = _json(rendu)
        reponse.headers["Cache-Control"] = "no-store"
        return reponse

    # ── Icône de la société, pour la barre de Thunderbird ────
    @http.route(f"{BASE}/extension/icon", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_icon(self, device, **kw):
        """``{png, source}`` : l'icône carrée de la société de la personne.
        404 quand elle n'a ni favicon ni logo à elle : l'extension garde alors
        le renard Symbifox, au lieu d'afficher l'icône d'Odoo."""
        icone = request.env["bf.email"].extension_icon()
        if not icone:
            return _json({"error": "no_icon"}, 404)
        return _json(icone)

    # ── Classer dans toute fiche à chatter ───────────────────
    @http.route(f"{BASE}/extension/targets", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    @_authed
    def extension_targets(self, device, **kw):
        """La recherche de l'assistant web « Lier à un dossier » : nom,
        numéro, raccourci (``task:22299``), URL Odoo collée. ``model`` filtre."""
        if "bf.chatter.target" not in request.env:
            return _json({"error": "not_available"}, 404)
        try:
            return _json(request.env["bf.email"].extension_targets(
                kw.get("q") or "", model=kw.get("model") or None,
                limit=kw.get("limit") or 8))
        except ValueError as exc:
            return _json({"error": str(exc)}, 400)

    # ── Session web depuis le jeton ──────────────────────────
    @http.route(f"{BASE}/extension/web_session", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def extension_web_session(self, device, **kw):
        """Un ticket d'une minute, à usage unique, que le poste poste aussitôt
        à ``WEB_SESSION_PATH`` pour ouvrir Symbifox sans se reconnecter.

        403 ``disabled`` quand l'instance ne le permet pas : le poste ouvre
        alors la page de connexion ordinaire, il ne reste pas sur une erreur.
        """
        if not request.env["bf.email.mobile.device"]._web_session_enabled():
            return _json({"error": "disabled"}, 403)
        return _json({
            "ticket": device._issue_web_ticket(),
            "path": WEB_SESSION_PATH,
            "expires_in": WEB_TICKET_SECONDS,
        })

    # ── Pourriel ─────────────────────────────────────────────
    @http.route(f"{BASE}/report/options", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def report_options(self, device, **kw):
        """Ce que la feuille « Signaler » peut offrir sur ces courriels.

        POST et non GET bien qu'elle ne change rien : elle prend une LISTE
        d'identifiants, comme /handle et /snooze, et une liste en paramètres
        d'URL se tronque sans le dire.
        """
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_report_options(
            data.get("email_ids")))

    @http.route(f"{BASE}/report", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authed
    def report(self, device, **kw):
        data = _body(**kw)
        return _json(request.env["bf.email"].mobile_report(
            data.get("email_ids"),
            kind=data.get("kind") or "spam",
            # 🔴 `_flag`, pas `bool` : `_body` retombe volontairement sur `kw`
            # quand le Content-Type est mauvais, et toute valeur est alors une
            # CHAÎNE. `block_sender=false` en form-encodé donnait `True` et
            # créait une règle de boîte que la personne avait décochée — et
            # qu'`action_unhandle` ne retire pas.
            block_sender=_flag(data.get("block_sender")),
            authority_ids=data.get("authority_ids") or [],
            # Comme /mark_read, /handle et /snooze : les pastilles rendues
            # comptent ce que la vue de l'appli AFFICHE.
            grouped=_grouped(data),
        ))

    # ── Push ──────────────────────────────────────────────────────────
    @http.route(f"{BASE}/register_push", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authed
    def register_push(self, device, **kw):
        """Store the device's UnifiedPush endpoint.

        The server POSTs to this URL on every inbound message, so an endpoint
        resolving to a private address would make the cron a blind-SSRF sink.

        Body: ``{endpoint, app_version, p256dh, auth}``. The two WebPush
        subscription keys are OPTIONAL: absent (app ≤ 2.41.0), any stored keys
        are cleared and the device is served in the clear; present but invalid,
        400 ``invalid_push_keys`` rather than a subscription that would never
        receive anything readable.

        The answer says what the server will do: ``webpush`` (keys stored) and
        ``webpush_types``, the message types it will from now on always
        encrypt for this device. The app rejects an unencrypted message of
        those types and accepts the others as they come.
        """
        data = _body(**kw)
        endpoint = (data.get("endpoint") or "").strip()
        if not safe_push_endpoint(endpoint):
            return _json({"error": "invalid_endpoint"}, 400)
        try:
            p256dh, auth = parse_push_keys(data.get("p256dh"), data.get("auth"))
        except ValueError:
            return _json({"error": "invalid_push_keys"}, 400)
        if p256dh and not webpush_available():
            # Valid keys, a server that cannot encrypt: say so rather than
            # promise an encryption that will not happen.
            _logger.warning(
                "Mobile mail API: WebPush keys ignored (device %s), http_ece or "
                "cryptography missing from the image.", device.id)
            p256dh = auth = False
        device.sudo().write({
            "push_endpoint": endpoint,
            "push_p256dh": p256dh,
            "push_auth": auth,
            "app_version": data.get("app_version") or device.app_version,
        })
        webpush = bool(p256dh and auth)
        return _json({
            "ok": True,
            "webpush": webpush,
            "webpush_types": (request.env["bf.email.unifiedpush"]._webpush_types()
                              if webpush else []),
        })


def _web_session_next(valeur):
    """Le chemin de retour s'il est sûr, sinon la boîte."""
    valeur = str(valeur or "").strip()
    brut = valeur.lower()
    # « .. » et ses formes encodées : le préfixe /odoo doit confiner, et
    # « /odoo/../web/… » en sortirait.
    if (WEB_SESSION_NEXT.fullmatch(valeur) and "//" not in valeur
            and "\\" not in valeur and ".." not in valeur
            and not any(e in brut for e in ("%2e", "%2f", "%5c"))):
        return valeur
    return WEB_SESSION_NEXT_DEFAULT


class BfEmailWebSession(http.Controller):

    @http.route(WEB_SESSION_PATH, type="http", auth="public",
                methods=["POST"], csrf=False, sitemap=False)
    def web_session(self, ticket=None, next=None, **kw):
        """Échanger le ticket du poste contre une session web.

        POST et non GET : le ticket ne passe ni dans le journal du proxy, ni
        dans l'historique, ni dans un en-tête Referer. ``csrf=False`` parce que
        le formulaire vient de la page de l'extension, qui n'a pas de jeton
        CSRF d'Odoo ; c'est le ticket qui fait foi.

        🔴 Une session DÉJÀ ouverte pour une autre personne n'est jamais
        remplacée : sans cette règle, un collègue qui ferait poster son propre
        ticket par le navigateur d'un autre le déconnecterait et le ferait
        travailler dans son compte à lui. On renvoie simplement à la page
        demandée, sous la session qui était là.

        Tout refus (réglage éteint, ticket inconnu, périmé, déjà servi, poste
        révoqué) mène à la page de connexion ordinaire : la personne se
        connecte comme avant, rien ne reste sur un écran d'erreur.
        """
        cible = _web_session_next(next)
        Device = request.env["bf.email.mobile.device"]
        # 🔴 Seule une page d'EXTENSION poste ici. Chrome et Edge n'envoient pas le témoin de session
        # (SameSite Lax par défaut) sur un POST venu d'un autre site : la garde
        # « session d'autrui » ci-dessous ne voyait alors personne, et un site
        # qui postait le ticket d'un collègue connectait la victime dans le
        # compte de ce collègue. Exiger l'origine d'une extension ferme ce
        # chemin, et toute connexion forcée depuis un site tiers. Sans en-tête
        # Origin ou avec « null » : refusé aussi, au pire la page de connexion.
        origine = request.httprequest.headers.get("Origin", "")
        if not origine.startswith(ORIGINES_EXTENSION):
            _logger.warning("bf.email : échange de ticket refusé, origine %r.", origine[:80])
            return request.redirect(
                "/web/login?redirect=%s" % urllib.parse.quote(cible), local=True)
        if not Device._web_session_enabled():
            return request.redirect(
                "/web/login?redirect=%s" % urllib.parse.quote(cible), local=True)
        device = Device._redeem_web_ticket(str(ticket or ""))
        if not device:
            _logger.info("bf.email : ticket de session web refusé (%s).",
                         request.httprequest.remote_addr)
            return request.redirect(
                "/web/login?redirect=%s" % urllib.parse.quote(cible), local=True)
        session = request.session
        uid = device.user_id.id
        if session.uid and session.uid != uid:
            _logger.warning(
                "bf.email : ticket du poste %s (usager %s) présenté dans une "
                "session déjà ouverte pour l'usager %s ; session gardée.",
                device.id, uid, session.uid)
            return request.redirect(cible, local=True)
        if session.uid != uid:
            # Ce que fait ``Session.authenticate`` une fois le mot de passe et
            # le second facteur passés : ``finalize`` pose usager, base,
            # contexte et jeton de session, et fait tourner l'identifiant de
            # session à l'enregistrement (aucune fixation possible).
            session.pre_login = device.user_id.login
            session.pre_uid = uid
            session.finalize(request.env)
            # La session meurt avec le poste : voir ir.http
            # (`_authenticate_explicit`, bf_email_cadre_navigateur.py).
            session["bf_email_device_id"] = device.id
            request.update_env(user=uid)
            request.env["res.users"].browse(uid)._update_last_login()
            device._note_web_session()
            _logger.info(
                "bf.email : session web ouverte par le jeton du poste %s "
                "(usager %s, %s).", device.id, uid,
                request.httprequest.remote_addr)
        return request.redirect(cible, local=True)
