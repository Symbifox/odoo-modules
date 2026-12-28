import hmac
import logging
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import pytz
from dateutil.parser import isoparse
from dateutil.relativedelta import relativedelta
from werkzeug.exceptions import BadRequest

from odoo.exceptions import ValidationError
from odoo.http import Controller, request, route
from odoo.tools import email_normalize
from odoo.tools.mail import single_email_re

from ..models._meeting_link import (
    PROBLEME_HOTE, meeting_link_hosts, meeting_link_problem)
from ..models.recording_notice import REFUSAL_DECISIONS, normalize_decision

_logger = logging.getLogger(__name__)


def _bf_public_email(email):
    """Adresse saisie sur une page publique, normalisée, ou « » si douteuse.

    🔴 La recherche du contact se faisait par `=ilike` sur l'adresse
    brute : `%` et `_` y valent des jokers, et « %@client.com » trouvait le
    premier contact du domaine. On n'accepte qu'UNE adresse bien formée, et on
    cherche ensuite par égalité sur `email_normalized`, comme le cœur d'Odoo.
    """
    email = (email or "").strip()
    if not email or not single_email_re.match(email):
        return ""
    return email_normalize(email, strict=True) or ""

# Cap distinct tracked IPs so a flood of source IPs cannot grow the per-process
# limiter dicts without bound (same guard as bf_meeting).
_MAX_TRACKED_IPS = 10000

# --- Limitation de débit : UN seul mécanisme -------------------------------
#
# Il y en avait quatre : trois limiteurs écrits à la main (jetons,
# réservations, consultation de consentement) plus le seau nommé du lot
# d'ouverture, tous répétant le même motif verrou + liste d'horodatages. Le
# commentaire d'alors disait de laisser les trois en place — refactoriser des
# chemins publics vivants pour la seule élégance échange un risque réel contre
# un gain nul. C'était juste, mais ils avaient DIVERGÉ : seul le limiteur de
# jetons abandonnait les IP inactives, les deux autres attendaient le seuil de
# 10 000 pour tout vider d'un coup, ce qui remet à zéro le compteur de tout le
# monde — y compris celui qu'on est en train de plafonner.
#
# Les trois fonctions gardent leur nom et leur sémantique exacte; seul le
# stockage est mis en commun. `proxy_mode` est actif dans ce déploiement :
# `_client_ip()` lit le pair de socket déjà réécrit par ProxyFix et ne parse
# JAMAIS les en-têtes lui-même, sinon un client ferait tourner son propre seau
# à chaque requête.
_TOKEN_FAIL_MAX = 10  # max failed attempts
_TOKEN_FAIL_WINDOW = 300  # per 5 minutes
_BOOK_MAX = 5        # max bookings
_BOOK_WINDOW = 600   # per 10 minutes / IP

_bucket_lock = threading.Lock()
_bucket_data = defaultdict(list)  # (seau, IP) -> [horodatages]
_bucket_window = {}  # seau -> fenêtre la plus longue vue, pour l'élagage


def _borner_seaux(maintenant):
    """Tenir `_bucket_data` sous `_MAX_TRACKED_IPS` clés sans relâcher un bloqué.

    ⚠️ Il y avait ici un `clear()` : passé 10 000 clés, tout le monde repartait
    à zéro, y compris la source qu'on était en train de plafonner. Faire
    défiler assez d'adresses suffisait à effacer son propre blocage.
    On retire d'abord les clés échues (fenêtre de LEUR seau) ; si le flot est
    frais, celles qui pèsent le moins. Une clé bloquée a atteint son plafond :
    elle sort en dernier. Appelée sous `_bucket_lock`.
    """
    if len(_bucket_data) <= _MAX_TRACKED_IPS:
        return
    for ident in [i for i, v in _bucket_data.items()
                  if not v or v[-1] <= maintenant - _bucket_window.get(i[0], 0)]:
        del _bucket_data[ident]
    if len(_bucket_data) > _MAX_TRACKED_IPS:
        cible = _MAX_TRACKED_IPS * 9 // 10
        ordre = sorted(_bucket_data,
                       key=lambda i: (len(_bucket_data[i]), _bucket_data[i][-1]))
        for ident in ordre[:len(_bucket_data) - cible]:
            del _bucket_data[ident]


def bf_rate_limit(bucket, max_hits, window, key=None, consume=True):
    """Rend True si la requête passe. Consomme un jeton quand `consume`.

    ⚠️ Les deux sémantiques du module sont bien distinctes, et les confondre
    est un défaut fonctionnel, pas un détail :

    * **Consommer** (`consume=True`, défaut) convient quand chaque appel EST
      l'action à plafonner : créer une réservation, enregistrer un vote.
      C'est le comportement de `_check_book_rate_limit`.
    * **Vérifier seulement** (`consume=False`) convient au contrôle d'un jeton,
      où seuls les ÉCHECS doivent compter. Consommer à chaque lecture de page
      enfermerait dehors la personne légitime qui recharge son propre lien,
      alors qu'elle n'a rien fait de mal. C'est la raison d'être du couple
      `_check_token_rate_limit` / `_record_token_failure` du module, repris ici.

    :param bucket: nom du seau, propre à l'appelant (« poll_vote »…)
    :param max_hits: nombre de requêtes autorisées dans la fenêtre
    :param window: largeur de la fenêtre, en secondes
    :param key: clé de regroupement. Par défaut l'IP cliente ; passer un jeton
        de participant regroupe par personne plutôt que par adresse, ce qui
        vaut mieux quand plusieurs personnes partagent une sortie réseau.
    :param consume: compter cet appel, ou se contenter de vérifier
    :return: True si la requête est acceptée, False sinon
    """
    ident = (bucket, key or _client_ip())
    now = time.monotonic()
    with _bucket_lock:
        # Same bound as the three named limiters, and it matters more here:
        # the key is (bucket, IP), so a distinct-IP flood grows this dict
        # once per bucket it touches.
        _bucket_window[bucket] = max(window, _bucket_window.get(bucket, 0))
        _borner_seaux(now)
        cutoff = now - window
        hits = [t for t in _bucket_data[ident] if t > cutoff]
        if len(hits) >= max_hits:
            _bucket_data[ident] = hits
            return False
        if consume:
            hits.append(now)
        if hits:
            _bucket_data[ident] = hits
        else:
            _bucket_data.pop(ident, None)  # bound memory: drop idle keys
        return True


def bf_rate_limit_record(bucket, window, key=None):
    """Compte un ÉCHEC dans un seau nommé, sans rien décider.

    Pendant de `bf_rate_limit(..., consume=False)` : on vérifie avant, on
    n'inscrit qu'après un échec avéré.
    """
    ident = (bucket, key or _client_ip())
    now = time.monotonic()
    with _bucket_lock:
        _bucket_window[bucket] = max(window, _bucket_window.get(bucket, 0))
        _borner_seaux(now)
        cutoff = now - window
        hits = [t for t in _bucket_data[ident] if t > cutoff]
        hits.append(now)
        _bucket_data[ident] = hits


def _client_ip():
    """Best-effort client IP for rate limiting — socket peer only.

    proxy_mode = True is set in this deployment, so werkzeug's ProxyFix has
    already rewritten ``remote_addr`` to the real client from a trusted number of
    proxy hops. We must NOT parse X-Forwarded-For / X-Real-IP ourselves: they are
    attacker-controlled when the endpoint is reached directly, which would let a
    client rotate its rate-limit / consent-lookup bucket per request. Mirrors
    bf_meeting.
    """
    try:
        return request.httprequest.remote_addr or "unknown"
    except Exception:
        return "unknown"


def _check_token_rate_limit():
    """Return True if IP is within rate limits for token validation.

    ⚠️ Vérifie SANS consommer : seuls les échecs comptent
    (`_record_token_failure`). Compter chaque lecture de page enfermerait
    dehors la personne légitime qui recharge son propre lien.
    """
    return bf_rate_limit(
        "token_fail", _TOKEN_FAIL_MAX, _TOKEN_FAIL_WINDOW, consume=False)


def _record_token_failure():
    """Record a failed token validation attempt for rate limiting."""
    bf_rate_limit_record("token_fail", _TOKEN_FAIL_WINDOW)


def _check_book_rate_limit():
    """Return True and record the hit if this IP may create another booking.

    Caps unauthenticated booking creation (and the intake-ack email it triggers)
    to _BOOK_MAX per _BOOK_WINDOW so the form can't be looped into a partner/
    booking spam or a mail-bomb aimed at an attacker-chosen address.
    """
    return bf_rate_limit("book", _BOOK_MAX, _BOOK_WINDOW)


# Last-resort default when the site cannot name its own (a dummy LangData).
_BF_DEFAULT_LANG = "fr_CA"

# 🔴 The browser's Accept-Language no longer decides anything here. The
# rule: when in doubt, or with nothing to go on, the
# site speaks its default language. Only two things carry a deliberate choice -
# the URL prefix (an English link followed) and the `frontend_lang` cookie (the
# language selector, or an English page already visited). The header used to be
# the fallback behind them, and it is what sent a Montreal prospect with an
# English browser through a whole booking in English: a bare
# `GET /appointment` answered 303 to `/en/appointment`. Many French speakers run
# an English browser; the header says nothing reliable about the reader.


def _apply_locale_from_request():
    """Switch request env lang for prefix-less booking links. Idempotent.

    The public pages (landing, type detail, intake POST) carry the language in
    the URL: `/en/appointment/...` is English, the prefix-less `/appointment/...`
    is the fr_CA default. Odoo's website middleware already resolves that
    correctly into the request context, so we leave it untouched here.

    Earlier this function applied an Accept-Language fallback to *every* route,
    which let an English browser (`Accept-Language: en-CA`) override the French
    URL and defeated the language toggle: after switching to Français the page
    stayed English because the browser still advertised English. The URL prefix
    must win on the public pages.

    The booking pages reached from confirmation/cancel emails
    (`/appointment/b/<id>/<token>/...`) are prefix-less, so the URL gives no
    language hint. There - and only there - the `frontend_lang` cookie set by
    the language toggle decides, and the site's default language stands behind
    it. The browser's Accept-Language does not.

    Falls back to the site's own default language when the resolved one is not
    published here (e.g. a mono-lingual tenant shipping fr_CA only - setting
    en_CA would 400), which is what makes this inert on a single-language site.
    """
    # Public pages: the URL prefix is authoritative. Leave the context lang
    # exactly as the website middleware resolved it from the URL.
    if "/appointment/b/" not in (request.httprequest.path or ""):
        return
    # A language named by the URL still wins here: `/en/appointment/b/...`
    # resolves to en_CA and nothing below may undo it. Not readable from the
    # path - Odoo strips the prefix before routing - so the resolved context
    # lang is the only reliable tell, same guard as the two helpers below.
    if _url_carries_lang():
        return
    # Prefix-less email-link page: the URL says nothing, and on this tenant the
    # default language cannot say anything either - Odoo answers
    # `/fr/appointment/b/...` with a 303 back to the bare path. So the
    # `frontend_lang` cookie the language toggle sets is the ONLY carrier a
    # deliberate choice has on these pages, and it is read FIRST, exactly as
    # `_visitor_lang()` and `_maybe_redirect_to_visitor_lang()` already do.
    # Reading Accept-Language alone made Francais unreachable here for anyone
    # on an English browser: the toggle set the cookie, the page came back in
    # English, and it looked like the menu snapped back by itself (reported by a prospect on 2026-11-16). The other direction was never
    # ours: when the resolved lang is NOT the default, Odoo puts it in the URL
    # by redirecting, and the prefix then speaks for itself.
    current = request.env.context.get("lang")
    # Each term is validated against the languages the SITE publishes, and the
    # last one is the site's own default: a mono-lingual tenant (one that
    # ships fr_CA only) ends up asking for the language it already serves, so the
    # whole block is inert there - asking for an absent language would 400, and
    # serving one the site does not publish strands the visitor on a page whose
    # selector cannot get them out.
    lang = _lang_cookie() or _site_default_lang()
    if current != lang:
        request.update_context(lang=lang)


def _installed_lang(code):
    """Return the active res.lang for `code`, or an empty recordset."""
    if not code:
        return request.env["res.lang"].sudo().browse()
    return request.env["res.lang"].sudo().search(
        [("code", "=", code), ("active", "=", True)], limit=1
    )


def _site_default_lang():
    """The language a prefix-less URL resolves to HERE, as Odoo computes it.

    `ir.http._get_default_lang()` is what the website middleware itself uses to
    resolve a request, and `website` overrides it to return the current site's
    `default_lang_id`. Asking Odoo is the only way to be right on a tenant whose
    default is not fr_CA: hardcoding fr_CA there inverted the order below - the
    URL prefix stopped winning, and a prefix-less page could redirect to itself.

    No `try` around the call, deliberately: `http_routing._match()` already ran
    it for THIS request, before dispatch, to resolve `request.lang`. A guard here
    could only catch what has already succeeded - dead code, the way a guard
    around a `del` that cannot raise is dead code. The `or` covers the one real
    case, a dummy LangData whose `code` is False.
    """
    return request.env["ir.http"]._get_default_lang().code or _BF_DEFAULT_LANG


def _frontend_lang(code):
    """`code` resolved against the languages THIS SITE publishes, or None.

    `ir.http.get_nearest_lang()` is Odoo's own answer: it validates against
    `res.lang._get_frontend()` - the site's `language_ids`, not the globally
    active languages - and it returns the nearest sibling (fr_BE -> fr_CA).
    Validating against global `res.lang.active` instead served English on a site
    that publishes French only, where the selector offers no way back out.

    It never reaches SQL - `_get_frontend()` is a cached dict and a missing key
    yields a dummy - so no forged cookie can get to psycopg2 through here. Odoo
    runs the raw `frontend_lang` cookie through this very call in `_match()`,
    which is also why no `try` is needed: it has already run for this request.
    """
    return request.env["ir.http"].get_nearest_lang(code) or None


def _lang_cookie():
    """The `frontend_lang` cookie, if it names a lang this site publishes.

    ⚠️ The cookie is visitor-supplied text and it must never reach SQL as it
    comes: a NUL byte in it made `res.lang.search([("code", "=", ...)])` raise
    « A string literal cannot contain NUL (0x00) characters » and answered 500 on
    six public routes, no valid token needed. An unreadable cookie is simply an
    absent one - no trace, no error page.
    """
    try:
        cookie = request.httprequest.cookies.get("frontend_lang")
    except Exception:
        return None
    if not cookie or "\x00" in cookie:
        return None
    return _frontend_lang(cookie)


def _url_carries_lang():
    """True when the URL named a language other than this site's default.

    ⚠️ Not readable from the path: Odoo strips the `/en/` prefix before
    routing, so `request.httprequest.path` is already `/appointment/...` on an
    English URL. What survives is the resolved context lang - a prefix-less URL
    always resolves to the SITE default, so anything else means the URL said so.
    """
    defaut = _site_default_lang()
    return (request.env.context.get("lang") or defaut) != defaut


def _visitor_lang():
    """Best guess at the visitor's own language, for stamping a new contact.

    In order of trust: a language named by the URL, then the `frontend_lang`
    cookie the toggle sets, then the site's default language - never the
    browser's Accept-Language.

    This exists because the booking form used to create contacts with no `lang`
    at all, so they silently inherited the request context - fr_CA on the
    prefix-less URL. That single omission then decided the language of every
    appointment email, since all of them render with
    `lang = {{ object.partner_id.lang }}`, and it outlived the booking: the
    contact stayed French for good.

    The intake form posts to a hardcoded prefix-less action, so on that request
    the URL says nothing and the cookie carries the truth - Odoo sets
    `frontend_lang` on the very page the form was served from.

    Returns a lang code this site publishes, or the site's default language.
    """
    if _url_carries_lang():
        return request.env.context["lang"]
    cookie = _lang_cookie()
    if cookie:
        return cookie
    # Nothing named a language: the contact is born in the site's own, and the
    # browser header is not asked (a contact used to be born en_CA from an
    # English browser and had to be corrected by hand).
    return _site_default_lang()


def _redirect_to_booker_lang(booking_sudo):
    """Send the booker to their contact's language on an email link, or None.

    The links in booking emails carry no language prefix, and they are often
    opened on a phone or in a mail app's built-in browser, with no
    `frontend_lang` cookie. Since the browser header no longer decides,
    so such a visitor would land on the site's default language - while the
    server KNOWS the booker speaks English: their contact says so. That is not
    the "doubt" the rule is about: the contact's language is explicit.

    So, for a GET on a prefix-less token page, with no cookie: when the booker's
    contact language is published by this site and is not the default, redirect
    to the same page under its prefix. The prefix then carries the language for
    the rest of the visit, and Odoo sets the matching cookie itself. A cookie
    (the selector, or an earlier visit) always wins, as everywhere else in this module.

    Booker routes only (calendar, confirmation, cancellation): guests and
    attendees open their own links, and the booker's language is not theirs.
    """
    if request.httprequest.method != "GET":
        return None
    if _url_carries_lang() or _lang_cookie():
        return None
    booker = booking_sudo.partner_id or booking_sudo.partner_ids[:1]
    wanted = _frontend_lang(booker.lang) if booker else None
    if not wanted or wanted == _site_default_lang():
        return None
    lang = _installed_lang(wanted)
    if not lang or not lang.url_code:
        return None
    query = request.httprequest.query_string.decode()
    target = "/%s%s" % (lang.url_code, request.httprequest.path or "/")
    if query:
        target = "%s?%s" % (target, query)
    return request.redirect(target)


def _msg(fr, en):
    """Pick the visitor's language for a message the controller writes itself.

    The public templates carry their own `'EN' if _en else 'FR'` ternaries, but
    the validation errors the booking POST redirects with were French strings,
    full stop. An English booker who left a field empty was answered in French
    on an otherwise English page.
    """
    return en if _visitor_lang().startswith("en") else fr


def _maybe_redirect_to_visitor_lang():
    """Send a returning visitor back to the language they chose, or return None.

    Only for GET, and only on a URL that named no language of its own. An
    explicit choice always wins - that is what the 2026-05-20 regression was
    about, where an English `Accept-Language` header overrode a deliberate
    switch to Français and made the toggle unusable. So a URL with a language
    is left alone, and on a prefix-less one the `frontend_lang` cookie outranks
    the header: a visitor who toggled to Français keeps Français, while one who
    toggled to English is sent back to English instead of being stranded on the
    default page every time they return.

    Redirecting rather than merely swapping the context lang is what makes the
    choice stick: the language then lives in the URL, so every link on the page
    carries it and the next request needs no negotiation.

    ⚠️ The anti-loop guard cannot read the path - Odoo strips the `/en/` prefix
    before routing, so `request.httprequest.path` is already `/appointment/...`
    on an English URL, and matching on it sent `/en/appointment` to itself,
    forever. The resolved context lang is what survives, hence
    `_url_carries_lang()`.
    """
    if request.httprequest.method != "GET":
        return None
    if _url_carries_lang():
        return None
    # Both carriers are resolved against the languages the SITE publishes:
    # sending a visitor to `/en/...` on a site that publishes French only
    # answered 404, since Odoo does not route a language the site does not
    # offer (measured on the single-language site of the 27727 bench).
    # The cookie alone: the browser header no longer sends anyone to `/en/...`
    # - a bare `GET /appointment` from an English browser used to be
    # answered 303 here, before Odoo itself even had its say.
    wanted = _lang_cookie()
    # The SITE's default, not a hardcoded fr_CA: on a tenant defaulting to
    # English, pushing the default language into the URL made Odoo strip the
    # now-redundant prefix straight back off, and the two bounced forever.
    if not wanted or wanted == _site_default_lang():
        return None
    lang = _installed_lang(wanted)
    if not lang or not lang.url_code:
        return None
    query = request.httprequest.query_string.decode()
    target = "/%s%s" % (lang.url_code, request.httprequest.path or "/")
    if query:
        target = "%s?%s" % (target, query)
    return request.redirect(target)


# Security headers applied to every public /appointment* response. CSP is
# permissive on inline styles because Odoo emits inline t-att-style on widgets;
# scripts and frames are locked down. frame-ancestors 'none' + X-Frame-Options
# DENY together protect against clickjacking on legacy browsers.
_APPOINTMENT_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: https:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _heure_postee(valeur):
    """L'heure postée par une bulle du calendrier, en UTC naïf.

    `None` quand la valeur ne se lit pas comme une date ISO.
    """
    try:
        instant = isoparse(valeur)
    except (ValueError, TypeError):
        return None
    if instant.tzinfo:
        instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
    return instant


def _apply_security_headers(response):
    """Add CSP + X-Frame-Options + nosniff to a response object. No-op on redirects."""
    try:
        headers = response.headers
    except AttributeError:
        return response
    headers["Content-Security-Policy"] = _APPOINTMENT_CSP
    headers["X-Frame-Options"] = "DENY"
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Pages à jeton : rien à indexer ni à suivre, elles portent le
    # titre de la rencontre et les liens d'action. L'accueil et les pages de
    # type passent aussi par ici et doivent rester indexables : on ne marque
    # que les URL à jeton, reconnues comme le fait `_apply_locale_from_request`.
    if "/appointment/b/" in (request.httprequest.path or ""):
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


# Pragmatic location validation: refuse strings that are too short, lack any
# letters, or are a single short token. Rejects "abc", "123", "x", "..." while
# accepting "12, rue Exemple", "Bureau du fond", "Café du Coin".
_LOCATION_MIN_LEN = 5
_LOCATION_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")


def _validate_location_format(value):
    """Return True when the location looks like a real lieu/adresse."""
    if not value or len(value) < _LOCATION_MIN_LEN:
        return False
    if not _LOCATION_RE.search(value):
        return False
    return True


# Rate limit for the consent-check AJAX endpoint. Per CRTC + CAI guidance, we
# never reveal whether an email is in our DB unless rate-limited; this caps
# enumeration to ~30 lookups / 5 min per IP. Same data store as token rate
# limit, but a separate counter so a slow-typing booker is not penalized.
_CONSENT_LOOKUP_MAX = 30
_CONSENT_LOOKUP_WINDOW = 300


def _check_consent_lookup_rate_limit():
    """Seau distinct de celui des réservations : un réservant qui tape
    lentement ne doit pas se faire plafonner sa réservation."""
    return bf_rate_limit(
        "consent_lookup", _CONSENT_LOOKUP_MAX, _CONSENT_LOOKUP_WINDOW)


def _lookup_active_consent(env, partner, purpose_code, current_notice_id):
    """Return the active privacy.consent record for (partner, purpose) or False.

    Kept as a module-level helper because several routes read like this, but
    the logic itself now lives on ``res.partner._bf_active_consent`` so the
    booking model can consult it without importing a controller.
    """
    if not partner or not purpose_code:
        return False
    return partner._bf_active_consent(purpose_code, current_notice_id)


_BF_MIENS = "bf_appointment_mine"


def _bf_marquer_mien(booking):
    """Ce navigateur vient de CRÉER ce rendez-vous (formulaire `/book`).

    Seule preuve, avec la connexion, que le visiteur de la page est la personne
    qui réserve : le jeton du rendez-vous circule chez des tiers (.ics, page de
    rencontre, portail). Posé à la création seulement, jamais au déplacement,
    que l'.ics ouvre à tous. Les 20 derniers, dans la session.
    """
    miens = [i for i in (request.session.get(_BF_MIENS) or []) if i != booking.id]
    request.session[_BF_MIENS] = (miens + [booking.id])[-20:]


def _bf_recording_choice(kwargs):
    """Le choix d'enregistrement reçu d'une page en mode « avis », normalisé
    (espaces, majuscules) et remis dans `kwargs`.

    Vide : pas de refus. Sinon un refus, avec ou sans son choix. Toute autre
    valeur est une requête mal faite : 400, AVANT de créer quoi que ce soit.
    Un refus mal écrit qui passerait pour « pas de refus » serait un refus
    perdu.
    """
    choix = normalize_decision(kwargs.get("bf_recording_choice"))
    if choix and choix not in REFUSAL_DECISIONS:
        raise BadRequest("Unknown recording choice.")
    kwargs["bf_recording_choice"] = choix
    return choix


def _bf_consent_valeurs(booking_sudo):
    """Ce que le bloc des consentements montre, et à qui.

    * `bf_consent_bloc` : le type touche à un consentement et la personne qui
      réserve est sans ambiguïté. Ne dit RIEN de ce qu'elle a au dossier : un
      tiers voit le même bloc qu'il y ait un consentement ou non.
    * `bf_consent_moi` : le visiteur est prouvé être cette personne (connecté à
      son compte, ou ce navigateur a créé le rendez-vous). Lui seul voit les
      états, dates et versions.
    * `bf_consent_connecte` : prouvé PAR SA CONNEXION ; « Gérer mes
      consentements » exige un compte.
    * `bf_recording_lien_courriel` : les courriels de la réservation portent
      le lien personnel de refus ; sinon la page ne renvoie pas au courriel.
    """
    booker = booking_sudo._bf_consent_booker()
    bloc = bool(booker and booking_sudo._bf_consent_purposes())
    connecte = bool(bloc and not request.env.user._is_public()
                    and request.env.user.partner_id == booker)
    session = bool(bloc and booking_sudo.id in (request.session.get(_BF_MIENS) or []))
    return {
        "bf_consent_bloc": bloc,
        "bf_consent_moi": connecte or session,
        "bf_consent_connecte": connecte,
        "bf_recording_lien_courriel": booking_sudo._bf_recording_mail_has_refusal_link(),
    }


class AppointmentController(Controller):

    @route(
        "/appointment",
        type="http",
        auth="public",
        website=True,
        sitemap=True,
    )
    def appointment_landing(self, **kwargs):
        """Public landing page listing all public booking types."""
        _apply_locale_from_request()
        redirect = _maybe_redirect_to_visitor_lang()
        if redirect:
            return redirect
        BookingType = request.env["resource.booking.type"].sudo()
        types = BookingType.search(
            [("is_public", "=", True), ("listed_on_landing", "=", True)],
            order="sequence, name",
        )
        response = request.render(
            "bf_appointment.appointment_landing",
            {"booking_types": types},
        )
        return _apply_security_headers(response)

    @route(
        "/appointment/_consent_check",
        type="json",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def appointment_consent_check(self, email=None, slug=None, **kwargs):
        """Return the active-consent state for a given email under both
        purposes (recording, marketing) on the given booking type's notices.

        Lets the public intake form silently hide consent checkboxes when
        the booker has already granted (product UX rule). Always
        returns 200 + a uniform shape to avoid email enumeration via
        timing or status code differences.

        La réponse ne porte plus la DATE du consentement. Une
        route publique n'a pas à dire à qui tape une adresse quand cette
        personne a consenti ; l'indicateur suffit à cacher la case.
        """
        out = {
            "recording": {"active": False},
            "marketing": {"active": False},
        }
        if not _check_consent_lookup_rate_limit():
            _logger.info("Consent lookup rate limit hit for IP %s", _client_ip())
            return out
        email = _bf_public_email(email)
        if not email:
            return out
        Partner = request.env["res.partner"].sudo()
        partner = Partner.search([("email_normalized", "=", email)], limit=1)
        if not partner:
            return out
        booking_type = self._get_type_by_slug((slug or "").strip())
        rec_notice_id = (booking_type.recording_notice_id.id
                         if booking_type and booking_type.recording_notice_id else False)
        mkt_notice_id = (booking_type.newsletter_notice_id.id
                         if booking_type and booking_type.newsletter_notice_id else False)
        rec = _lookup_active_consent(request.env, partner, "recording", rec_notice_id)
        mkt = _lookup_active_consent(request.env, partner, "marketing", mkt_notice_id)
        if rec:
            out["recording"] = {"active": True}
        if mkt:
            out["marketing"] = {"active": True}
        return out

    @route(
        "/appointment/<string:slug>",
        type="http",
        auth="public",
        website=True,
        sitemap=True,
    )
    def appointment_type_page(self, slug, **kwargs):
        """Detail page for a specific booking type with intake form."""
        _apply_locale_from_request()
        redirect = _maybe_redirect_to_visitor_lang()
        if redirect:
            return redirect
        booking_type = self._get_type_by_slug(slug)
        if not booking_type:
            return request.redirect("/appointment")
        response = request.render(
            "bf_appointment.appointment_type_page",
            {"booking_type": booking_type, "error": kwargs.get("error"),
             "notice": kwargs.get("notice")},
        )
        return _apply_security_headers(response)

    @route(
        "/appointment/<string:slug>/book",
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def appointment_book(self, slug, **kwargs):
        """Create a pending booking from the intake form."""
        _apply_locale_from_request()
        booking_type = self._get_type_by_slug(slug)
        if not booking_type:
            return request.redirect("/appointment")
        # Honeypot spam check
        if kwargs.get("website_url"):
            _logger.info("Honeypot triggered on appointment form")
            return request.redirect("/appointment")
        _bf_recording_choice(kwargs)
        # Per-IP throttle: cap booking creation / intake-ack emails.
        if not _check_book_rate_limit():
            return request.redirect(
                f"/appointment/{slug}?error="
                + quote_plus(_msg(
                    "Trop de demandes. Veuillez réessayer dans quelques minutes.",
                    "Too many requests. Please try again in a few minutes.",
                ))
            )
        name = (kwargs.get("name") or "").strip()
        email = (kwargs.get("email") or "").strip()
        phone = (kwargs.get("phone") or "").strip()
        company = (kwargs.get("company") or "").strip()
        tz = (kwargs.get("tz") or "").strip()
        duration_str = (kwargs.get("duration") or "").strip()
        location_input = (kwargs.get("location") or "").strip()
        # Validate required fields
        if not name or not email:
            return request.redirect(
                f"/appointment/{slug}?error={quote_plus(_msg('Veuillez remplir tous les champs obligatoires.', 'Please fill in every required field.'))}"
            )
        # 18.0.3.2.0: l'organisation est obligatoire quand le type le
        # demande. Le navigateur l'exige déjà (`required`) ; le serveur ne s'en
        # remet pas à lui.
        if (booking_type.collect_company and booking_type.company_required
                and not company):
            return request.redirect(
                f"/appointment/{slug}?error={quote_plus(_msg('Veuillez indiquer votre organisation.', 'Please give your organization.'))}"
            )
        # Pas de case de consentement à la réservation : organiser la rencontre
        # demandée est la fin même de la collecte (finalité « Prise de rendez-vous »,
        # requires_consent=False) ; la page porte une mention d'information.
        # If in-person without fixed location, the booker must provide one
        if booking_type.is_in_person and not booking_type.location and not location_input:
            return request.redirect(
                f"/appointment/{slug}?error={quote_plus(_msg('Veuillez indiquer un lieu de rencontre.', 'Please give a meeting location.'))}"
            )
        # Validate the format of a booker-provided location: short or
        # letter-less strings ("abc", "123", "...") slip past the empty check
        # but are useless for the organizer.
        if location_input and not _validate_location_format(location_input):
            return request.redirect(
                f"/appointment/{slug}?error={quote_plus(_msg('Veuillez fournir une adresse ou un lieu reconnaissable.', 'Please give a recognisable address or place.'))}"
            )
        # Validation stricte : une seule adresse, sans joker.
        email_norm = _bf_public_email(email)
        if not email_norm:
            return request.redirect(
                f"/appointment/{slug}?error={quote_plus(_msg('Adresse courriel invalide.', 'Invalid email address.'))}"
            )
        # Validate timezone. Reject "UTC" alongside invalid zones: the browser
        # tz field can fall back to "UTC" when detection fails, and persisting
        # it on the contact below makes every later render show the raw UTC
        # instant instead of the booker's local time. A Québec-facing booker is
        # never truly UTC, so blank it and let the display calendar drive.
        if tz and (tz == "UTC" or tz not in pytz.all_timezones_set):
            tz = ""
        # 18.0.3.2.0 : un lien de rencontre saisi mais inutilisable est
        # refusé ICI, avec son motif. L'écarter en silence donnerait à la personne
        # notre lien de visio alors qu'elle croit avoir imposé le sien.
        # 🔴 Et un lien bien formé ne suffit pas : il repart sous notre bouton
        # « Rejoindre la réunion », à l'adresse tapée et aux invités. Seuls les
        # hôtes d'un service de visioconférence permis passent
        # (`meeting_link_hosts`), sinon ce formulaire public relaierait
        # n'importe quel lien sous la marque de la maison.
        hotes_permis = meeting_link_hosts(request.env)
        for field in booking_type.intake_field_ids.filtered("is_meeting_link"):
            raw = (kwargs.get(f"intake_{field.id}") or "").strip()
            probleme = meeting_link_problem(raw, hotes_permis) if raw else ""
            if probleme:
                if probleme == PROBLEME_HOTE:
                    fr = (f"Le champ « {field.name} » accepte seulement le lien d'un "
                          "service de visioconférence reconnu (Teams, Zoom, Webex, "
                          "Google Meet). Laissez-le vide pour recevoir notre lien.")
                    en = (f'The field "{field.name}" only accepts a link from a '
                          "recognized video meeting service (Teams, Zoom, Webex, "
                          "Google Meet). Leave it empty to receive our link.")
                else:
                    fr = (f"Le champ « {field.name} » attend un lien complet, qui "
                          "commence par https://. Laissez-le vide si vous n'en avez pas.")
                    en = (f'The field "{field.name}" expects a full link starting '
                          "with https://. Leave it empty if you have none.")
                return request.redirect(
                    f"/appointment/{slug}?error={quote_plus(_msg(fr, en))}"
                )
        # Validate required intake fields. We re-run _validate_intake_value so
        # a tampered select/email/phone (non-empty but invalid) is treated as
        # missing rather than silently dropped downstream.
        for field in booking_type.intake_field_ids.filtered("required"):
            key = f"intake_{field.id}"
            raw = (kwargs.get(key) or "").strip()
            if not raw or not self._validate_intake_value(field, raw):
                # Les deux libellés sont montés AVANT l'interpolation : imbriquer
                # une f-string entre guillemets doubles dans une f-string entre
                # guillemets doubles n'est légal qu'à partir de Python 3.12
                # (PEP 701). Odoo 18 se déclare compatible à partir de 3.10, et
                # ce fichier ne s'importait pas sous 3.10 ni 3.11.
                fr = f"Le champ « {field.name} » est obligatoire."
                en = f'The field "{field.name}" is required.'
                return request.redirect(
                    f"/appointment/{slug}?error={quote_plus(_msg(fr, en))}"
                )
        # Find or create partner
        Partner = request.env["res.partner"].sudo()
        partner = Partner.search([("email_normalized", "=", email_norm)], limit=1)
        # La fiche existait-elle avant ce formulaire ? Un refus de
        # l'enregistrement ne s'écrit au registre que pour une fiche que cette
        # réservation crée ; une adresse archivée compte comme connue.
        partner_created = not partner and not Partner.with_context(
            active_test=False).search_count([("email_normalized", "=", email_norm)])
        if not partner:
            partner_vals = {
                "name": name,
                "email": email,
                "phone": phone or False,
            }
            # Optional organization captured on the form: stored as the
            # individual contact's company name so the organizer can see
            # which organization the invitee represents.
            if company and booking_type.collect_company:
                partner_vals["company_name"] = company
            if tz:
                partner_vals["tz"] = tz
            # Stamp the visitor's own language on the contact. Left unset, the
            # contact inherits the request context - fr_CA on the prefix-less
            # URL - and since every appointment template renders with
            # `lang = {{ object.partner_id.lang }}`, an English-speaking booker
            # gets French mail for this booking and every one after it.
            partner_vals["lang"] = _visitor_lang()
            partner = Partner.create(partner_vals)
        else:
            # Update name if currently set to the email (auto-created contacts)
            if not partner.name or partner.name.strip().lower() == partner.email.strip().lower():
                partner.name = name
            if phone and not partner.phone:
                partner.phone = phone
            # Fill the company name only when the contact has none on file,
            # to avoid clobbering a value an internal user may have curated.
            if company and booking_type.collect_company and not partner.company_name:
                partner.company_name = company
            # Capture the browser-detected TZ on the partner if missing.
            # We never overwrite an existing tz: a user who manually picked
            # a different TZ in their res.users profile (e.g. a colleague
            # travelling) shouldn't have it blasted by the booking form.
            if tz and not partner.tz:
                partner.tz = tz

        # Recording consent (Loi 25 art. 12 + 14): required for types where
        # the meeting report is part of the service offering. Exempted only
        # when the partner already has an active consent on file for the
        # same notice (no re-prompt). Types where recording is not part of
        # the deal (Sync 2FA, support) bypass this entirely via
        # requires_recording_consent=False.
        recording_active = False
        # En mode « avis », la page informe et offre de refuser.
        # Il n'y a plus de case, donc plus rien à exiger ici.
        mode_avis = bool(booking_type._bf_recording_notice_version())
        if booking_type.requires_recording_consent and not mode_avis:
            existing_rec = _lookup_active_consent(
                request.env, partner, "recording",
                booking_type.recording_notice_id.id if booking_type.recording_notice_id else False,
            )
            recording_active = bool(existing_rec)
            checkbox_recording = bool(kwargs.get("bf_consent_recording"))
            if not recording_active and not checkbox_recording:
                fallback_email = (
                    (booking_type.company_id and booking_type.company_id.email)
                    or request.env.company.email
                    or "service@example.com"
                )
                msg = _msg(
                    "Le compte rendu fait partie du service pour ce type de "
                    "rencontre. Veuillez accepter l'enregistrement et la "
                    f"transcription, ou nous écrire à {fallback_email} "
                    "pour un format alternatif.",
                    "The written record is part of the service for this "
                    "meeting type. Please accept the recording and "
                    f"transcription, or write to us at {fallback_email} "
                    "for an alternative format.",
                )
                return request.redirect(
                    f"/appointment/{slug}?error={quote_plus(msg)}"
                )
        # Find a real user for organizer (first resource's user or admin)
        organizer_user = (
            booking_type.combination_rel_ids[:1]
            .combination_id.resource_ids[:1]
            .filtered(lambda r: r.resource_type == "user")
            .user_id
        )
        if not organizer_user:
            organizer_user = request.env.ref("base.user_admin").sudo()
        # Create pending booking, suppress ALL notifications
        Booking = request.env["resource.booking"].sudo().with_context(
            no_mail_to_attendees=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            tracking_disable=True,
            mail_notrack=True,
        )
        # 🔴 Le nom de la réservation (agenda, courriels, qui partent
        # à l'adresse) nomme l'organisation de la fiche retrouvée par
        # l'adresse TAPÉE. Rien ne prouve que la personne possède cette
        # adresse, et le navigateur part aussitôt vers la page du créneau avec
        # le jeton : les pages à jeton et la salle Talk affichent donc un
        # titre bâti sur ce qu'elle a tapé seulement, jamais sur la fiche.
        qui_tape = company if (company and booking_type.collect_company) else name
        booking_vals = {
            "type_id": booking_type.id,
            "partner_ids": [(6, 0, [partner.id])],
            "name": Booking._bf_build_title(
                booking_type,
                partner=partner,
                booker_name=name,
                lang=partner.lang or organizer_user.lang,
            ),
            # La langue du VISITEUR, pas celle de la fiche : un titre public en
            # anglais sous une page en français dirait que l'adresse tapée est
            # au carnet, et dans quelle langue. Ce POST n'a pas de
            # préfixe de langue, d'où `_visitor_lang()` (URL, témoin, navigateur).
            # Le nom de l'agenda, lui, garde la langue de la fiche.
            "bf_public_title": Booking._bf_build_title(
                booking_type,
                partner=None,
                booker_name=qui_tape,
                lang=_visitor_lang(),
            ),
            "user_id": organizer_user.id,
        }
        # Booker-provided location overrides type's blank location for in-person types
        if location_input:
            booking_vals["location"] = location_input
        # Apply custom duration if provided and valid
        if duration_str and booking_type.duration_options:
            try:
                duration_hours = float(duration_str)
                valid_durations = [
                    c[0] for c in booking_type.get_duration_choices()
                ]
                if duration_hours in valid_durations:
                    booking_vals["duration"] = duration_hours
            except (ValueError, TypeError):
                pass
        # Le fuseau détecté par le navigateur suit la réservation, et pas
        # seulement la fiche du contact : c'est lui qui pilotera la grille de
        # créneaux, la page de confirmation, les courriels et le .ics.
        if tz:
            booking_vals["bf_visitor_tz"] = tz
        # Une personne peut détenir un lien personnel actif pour ce type et
        # réserver quand même par la page publique : les deux liens voyagent
        # dans le même courriel, celui du bouton et celui de la signature. On
        # lui renvoie alors son lien au lieu d'ouvrir une réservation
        # neuve — sinon le titre écrit par l'organisateur disparaît, et le lien
        # laissé derrière produit une seconde rencontre au premier clic tardif
        # (cf. `_bf_find_onetime_to_reuse`).
        reprise = Booking._bf_find_onetime_to_reuse(booking_type, partner)
        if reprise:
            # 🔴 Le lien personnel vaut jeton, et la correspondance
            # ne tient qu'à l'adresse saisie : rediriger dessus le livrait à
            # quiconque connaissait l'adresse. On ne touche pas à la
            # réservation (titre, réponses, invités restent ceux du lien) et
            # on envoie son lien à l'adresse au dossier ; l'écran dit
            # seulement d'aller voir sa boîte.
            _logger.info(
                "Réservation %s : lien personnel renvoyé par courriel au lieu "
                "d'ouvrir une réservation neuve", reprise.id,
            )
            try:
                ack_template = request.env.ref(
                    "bf_appointment.mail_template_intake_acknowledgement",
                    raise_if_not_found=False,
                )
                if ack_template:
                    reprise._send_appointment_email(
                        ack_template.sudo(), attach_ics=False, recipient="booker")
            except Exception as e:
                _logger.warning(
                    "Échec de l'envoi du lien personnel de la réservation %d : %s",
                    reprise.id, e,
                )
            avis_fr = ("Une invitation personnelle vous attend déjà pour ce type de "
                       "rencontre : nous venons de vous renvoyer son lien par courriel. "
                       "Ouvrez-le pour choisir votre créneau.")
            avis_en = ("A personal invitation is already waiting for you for this "
                       "meeting type: we have just e-mailed you its link again. Open "
                       "it to pick your time.")
            # 18.0.3.2.0 : la réservation reprise garde ses réponses, donc
            # le lien de rencontre saisi ICI ne la suit pas. Le dire, sinon la
            # personne croit avoir imposé sa salle et reçoit la nôtre.
            # 🔴 Ne JAMAIS reporter cette réponse sur la réservation personnelle :
            # la reprise ne tient qu'à l'adresse tapée, un inconnu y planterait
            # son lien dans la rencontre d'un autre.
            if any((kwargs.get(f"intake_{f.id}") or "").strip()
                   for f in booking_type.intake_field_ids.filtered("is_meeting_link")):
                avis_fr += (" Le lien de rencontre que vous venez de saisir n'a pas "
                            "été retenu : écrivez-le à la personne qui vous reçoit.")
                avis_en += (" The meeting link you just entered was not kept: "
                            "please send it to your host.")
            return request.redirect(
                f"/appointment/{slug}?notice={quote_plus(_msg(avis_fr, avis_en))}"
            )
        booking = Booking.create(booking_vals)
        _bf_marquer_mien(booking)
        # Save custom field answers
        self._save_intake_answers(booking, booking_type, kwargs)
        # Invités additionnels : enregistrés EN ATTENTE, rien ne leur est
        # envoyé. 🔴 Le jeton que ce formulaire remet au navigateur ne
        # suffit pas à les confirmer : il faut la clé de la demande de
        # confirmation, qui ne part qu'à l'adresse du demandeur
        # (`bf_guest_key`, route `appointment_guests`). Seule sa confirmation,
        # depuis sa boîte, déclenchera le moindre courriel.
        self._bf_save_guests(booking, booking_type, kwargs, partner)
        # Generate access token
        booking._portal_ensure_token()

        # Persist Loi 25 / LCAP consents now that we have a partner + booking
        # to anchor them to. Errors are logged but never block the booking
        # (the consent record is the audit trail, not a hard precondition).
        try:
            self._record_booking_consents(
                booking_type=booking_type,
                booking=booking,
                partner=partner,
                kwargs=kwargs,
                recording_already_active=recording_active,
                partner_created=partner_created,
            )
        except Exception as e:
            _logger.exception(
                "Failed to persist consent records for booking %d: %s",
                booking.id, e,
            )

        # Intake acknowledgement: send the booker a branded "we got your
        # request" email with a resumable link to /schedule. Configurable
        # per type. Failure is non-fatal; the redirect to /schedule still
        # happens so the booker isn't stuck.
        if booking_type.sends_intake_acknowledgement:
            try:
                ack_template = request.env.ref(
                    "bf_appointment.mail_template_intake_acknowledgement",
                    raise_if_not_found=False,
                )
                if ack_template:
                    booking._send_appointment_email(
                        ack_template.sudo(), attach_ics=False, recipient="booker")
            except Exception as e:
                _logger.warning(
                    "Failed to send intake acknowledgement for booking %d: %s",
                    booking.id, e,
                )

        # Build schedule URL
        schedule_url = (
            f"/appointment/b/{booking.id}/{booking.access_token}/schedule"
        )
        if tz:
            schedule_url += f"?tz={tz}"
        return request.redirect(schedule_url)

    def _bf_recording_notice_answer(self, booking_sudo, kwargs):
        """Mode « avis », page de choix de créneau : consigner le
        refus fait dans la fenêtre de confirmation, ou la trace que l'avis y a
        été montré. Ne fait rien si la fenêtre ne portait pas l'avis."""
        if not kwargs.get("bf_recording_notice_version"):
            return False
        return booking_sudo._bf_recording_page_answer(
            kwargs.get("bf_recording_choice"),
            kwargs.get("bf_recording_notice_version"),
            source_note="/appointment/b/%d/.../confirm" % booking_sudo.id,
        )

    def _record_booking_consents(self, booking_type, booking, partner, kwargs,
                                 recording_already_active, partner_created=False):
        """Consigne les consentements cochés sur le formulaire d'accueil.

        L'écriture elle-même est déléguée à `resource.booking._bf_record_consent`,
        écrivain unique partagé avec la page de choix de créneau et le
        back-office : trois copies de la séquence consentement + preuve
        divergeraient au premier ajustement, et une preuve qui diverge ne
        prouve plus rien.

        `allow_request=False` : ce chemin vient DE poser les questions. Faire
        partir en plus une demande par courriel pour une case que la personne
        a sous les yeux serait absurde.
        """
        evidence = booking._bf_consent_evidence_from_request()
        collected = {}

        if booking_type._bf_recording_notice_version():
            # Un refus avec son choix, ou la trace que
            # la page a informé la personne. Aucune case, aucun accord écrit
            # ici : l'accord implicite attend que la rencontre ait commencé.
            if partner_created:
                booking.sudo().write({"bf_recording_subject_created": True})
            booking._bf_recording_page_answer(
                kwargs.get("bf_recording_choice"),
                kwargs.get("bf_recording_notice_version"),
                evidence=evidence,
                source_note="/appointment/%s/book" % booking_type.slug,
            )
        # Enregistrement : on n'écrit que si le type l'exige ET qu'il n'y a
        # rien d'actif au dossier. Sinon on laisse le consentement existant
        # tranquille (la règle « on ne redemande pas »).
        elif booking_type.requires_recording_consent and not recording_already_active:
            collected["recording"] = bool(kwargs.get("bf_consent_recording"))

        booking._bf_ensure_consents(
            collected=collected,
            evidence=evidence,
            source_note="/appointment/%s/book" % booking_type.slug,
            allow_request=False,
        )

        # Infolettre : offerte, cochée, et pas déjà au dossier. Refuser
        # l'infolettre sur un formulaire de rendez-vous n'est PAS un refus à
        # consigner — la personne n'a simplement pas adhéré. La LCAP ne
        # journalise que les consentements explicites.
        if booking_type.offers_newsletter_signup and kwargs.get("bf_consent_newsletter"):
            existing_mkt = _lookup_active_consent(
                request.env, partner, "marketing",
                booking_type.newsletter_notice_id.id if booking_type.newsletter_notice_id else False,
            )
            if not existing_mkt:
                booking._bf_record_consent(
                    "marketing",
                    booking_type.newsletter_notice_id,
                    True,
                    evidence=evidence,
                    source_note="/appointment/%s/book" % booking_type.slug,
                )
                # Au mieux : inscrire à la liste « Infolettre » si mass_mailing
                # est installé et qu'une telle liste existe. Un échec n'est pas
                # fatal — le consentement, lui, est écrit.
                try:
                    MailingList = request.env["mailing.list"].sudo()
                    bf_list = MailingList.search([("name", "ilike", "infolettre")], limit=1)
                    if bf_list:
                        request.env["mailing.contact"].sudo().create({
                            "email": partner.email,
                            "name": partner.name,
                            "list_ids": [(4, bf_list.id)],
                        })
                except Exception:
                    _logger.debug("mailing.list subscription skipped (module not installed?)")

    @route(
        [
            "/appointment/b/<int:booking_id>/<string:token>/schedule",
            "/appointment/b/<int:booking_id>/<string:token>/schedule/<int:year>/<int:month>",
        ],
        type="http",
        auth="public",
        website=True,
    )
    def appointment_schedule(
        self, booking_id, token, year=None, month=None, **kwargs
    ):
        """Show the scheduling calendar for the booking."""
        _apply_locale_from_request()
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        redirect = _redirect_to_booker_lang(booking_sudo)
        if redirect:
            return redirect
        # Cancelled bookings cannot be rescheduled: the old core cleared the
        # resource combination on cancel, so any POST /confirm would 400. Route the
        # user straight to the confirmation page (which shows the cancelled
        # state) instead of a misleading calendar picker.
        if booking_sudo.state == "canceled":
            return request.redirect(
                f"/appointment/b/{booking_id}/{token}"
            )
        # ⚠️ Un lien mort doit DIRE pourquoi. Rediriger en silence vers la page
        # d'accueil rend 200, laisse la personne convaincue d'avoir mal cliqué,
        # et elle réessaie — c'est le défaut déjà connu sur les slugs inconnus.
        if not booking_sudo._link_is_usable():
            return _apply_security_headers(request.render(
                "bf_appointment.appointment_link_closed",
                {"booking_sudo": booking_sudo, "access_token": token},
            ))
        # Un fuseau illisible est jeté ICI. Sinon il ne servait pas à
        # calculer la grille (le contexte le refusait) mais se rendait quand
        # même jusqu'à l'étiquette : la page annonçait une ville qui n'avait
        # pas produit les heures affichées.
        tz = kwargs.get("tz") or ""
        if tz not in pytz.all_timezones_set:
            tz = ""
        if tz:
            booking_sudo = booking_sudo.with_context(tz=tz)
        calendar_ctx = booking_sudo._get_calendar_context(year, month)
        langue = calendar_ctx["res_lang"]
        # Effective TZ for the labels next to the picker. Falls back to the
        # booker display tz — the visitor's browser tz when we have it, the
        # type's Montréal display calendar otherwise — so we never show an
        # empty TZ next to the slots.
        effective_tz = tz or booking_sudo._get_booker_display_tz()
        # Le sélecteur est bâti sur `common_timezones`. Un fuseau détecté hors
        # de cette liste — `America/Montreal` en est un, c'est un alias — n'y
        # figurerait pas, et la liste afficherait autre chose que ce que la
        # page vient d'appliquer.
        tz_options = list(pytz.common_timezones)
        if effective_tz and effective_tz not in tz_options:
            tz_options.insert(0, effective_tz)
        # Consentements encore à obtenir pour CETTE personne. Calculé au
        # rendu, jamais mis en cache : un consentement accordé ailleurs entre
        # deux chargements doit faire disparaître la case, pas la répéter.
        # Rien à afficher quand tout est au dossier, ce qui est le cas le plus
        # fréquent sur un lien envoyé à un client existant.
        consent_asks = [a["code"] for a in booking_sudo._bf_missing_consents()]
        # L'avis remplace la case, tant que la personne
        # n'a été ni informée ni n'a refusé.
        bf_recording_notice = booking_sudo._bf_recording_notice_to_show()
        if bf_recording_notice:
            consent_asks = [code for code in consent_asks if code != "recording"]
        values = {
            "bf_recording_notice": bf_recording_notice,
            "booking_sudo": booking_sudo,
            "access_token": token,
            "error": kwargs.get("error"),
            "visitor_tz": tz,
            "consent_asks": consent_asks,
            "effective_tz": effective_tz,
            "effective_tz_city": request.env["bf.timezone"].sudo().tz_city(
                effective_tz
            ),
            # Détection à armer seulement quand l'adresse ne porte pas encore
            # de fuseau : un lien personnel reçu par courriel n'est passé par
            # aucun formulaire d'accueil, donc rien n'a jamais dit au serveur
            # où se trouve la personne.
            "detect_tz": not tz,
            "common_timezones": tz_options,
            "bf_adresses": self._bf_adresses_du_calendrier(
                booking_id, token, calendar_ctx["start"], calendar_ctx["now"], tz
            ),
            "bf_formats": {
                "date": langue.date_format,
                "heure": langue.time_format.replace(":%S", ""),
            },
            **calendar_ctx,
        }
        response = request.render(
            "bf_appointment.appointment_schedule", values
        )
        return _apply_security_headers(response)

    @route(
        "/appointment/b/<int:booking_id>/<string:token>/confirm",
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def appointment_confirm(self, booking_id, token, when, **kwargs):
        """Confirm the booking at the chosen time slot."""
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        _bf_recording_choice(kwargs)
        # Revérifié ICI et pas seulement à l'affichage : une page ouverte avant
        # l'expiration reste postable après, et c'est le POST qui engage.
        if not booking_sudo._link_is_usable():
            return _apply_security_headers(request.render(
                "bf_appointment.appointment_link_closed",
                {"booking_sudo": booking_sudo, "access_token": token},
            ))
        if booking_sudo.state == "canceled":
            return request.redirect(
                f"/appointment/b/{booking_id}/{token}"
            )
        # Le fuseau du navigateur, tel que la page de créneaux l'a détecté
        # ou tel que la personne l'a choisi dans le sélecteur. Consigné SUR la
        # réservation pour que la page de confirmation, les courriels et le
        # .ics disent la même heure que la bulle cliquée. Écrit sur le POST,
        # jamais à l'affichage : un GET ne doit rien changer — les antivirus
        # de messagerie suivent les liens.
        posted_tz = (kwargs.get("tz") or "").strip()
        if (
            posted_tz
            and posted_tz != "UTC"
            and posted_tz in pytz.all_timezones_set
        ):
            if booking_sudo.bf_visitor_tz != posted_tz:
                booking_sudo.bf_visitor_tz = posted_tz
            booking_sudo = booking_sudo.with_context(tz=posted_tz)
        instant_choisi = _heure_postee(when)
        if instant_choisi is None:
            return request.redirect(
                f"/appointment/b/{booking_id}/{token}/schedule"
                f"?error=Format de date invalide."
            )
        # Suppress ALL notifications, we send our own branded email
        booking_sudo = booking_sudo.with_context(
            no_mail_to_attendees=True,
            dont_notify=True,
            tracking_disable=True,
            mail_notrack=True,
            mail_create_nosubscribe=True,
            # Les consentements sont demandés SUR CETTE PAGE. Sans ce drapeau,
            # `action_confirm` enverrait la demande par courriel avant que la
            # réponse à l'écran soit consignée.
            bf_consents_handled=True,
        )
        # ⚠️ Lu AVANT l'écriture : c'est la seule fenêtre où l'on sait encore
        # si cette personne avait déjà une heure. Après, la question ne se pose
        # plus, et c'est elle qui décide si ce POST est une PREMIÈRE
        # confirmation ou un DÉPLACEMENT. Les deux ne disent pas la même chose
        # au demandeur, et jusqu'ici ils disaient la même.
        debut_precedent = booking_sudo.start
        # Le MÊME créneau renvoyé (double clic, retour arrière, page restée
        # ouverte) n'est ni une confirmation ni un déplacement : rien ne part.
        # Auparavant, il refaisait une salle Talk, une seconde confirmation
        # au client et un second « Nouvelle réservation » à l'organisateur.
        # On consigne seulement les cases que la personne vient de cocher,
        # sans aucune demande par courriel.
        #
        # ⚠️ `state == "confirmed"` ne suffit pas : le cœur le CALCULE depuis
        # l'invité accepté sur l'événement, donc une acceptation à la main
        # dans l'agenda (ou un demandeur qui est aussi ressource de la
        # combinaison) le pose sans qu'`action_confirm` ait tourné. Le même
        # créneau renvoyé ensuite doit alors confirmer pour de vrai. Le jeton
        # de salle n'est posé que par `_generate_video_url`, appelé par
        # `action_confirm` seul : c'est la trace qu'elle a eu lieu. Un type
        # sans visio n'en laisse aucune ; on s'y fie alors à l'état.
        confirmation_faite = bool(booking_sudo.video_room_token) or (
            booking_sudo.type_id.video_provider in (False, "none"))
        if (
            booking_sudo.state == "confirmed"
            and confirmation_faite
            and debut_precedent
            and debut_precedent == instant_choisi
        ):
            try:
                self._bf_recording_notice_answer(booking_sudo, kwargs)
                demandes = [a["code"] for a in booking_sudo._bf_missing_consents()]
                collected = {
                    code: bool(kwargs.get("bf_consent_%s" % code))
                    for code in demandes
                    if kwargs.get("bf_consent_shown_%s" % code)
                }
                if collected:
                    booking_sudo._bf_ensure_consents(
                        collected=collected,
                        source_note="/appointment/b/%d/.../confirm" % booking_sudo.id,
                        allow_request=False,
                    )
            except Exception:
                _logger.exception(
                    "Consentements sur un créneau renvoyé (réservation %s)",
                    booking_sudo.id)
            return request.redirect(f"/appointment/b/{booking_id}/{token}")
        try:
            booking_sudo.start = instant_choisi
        except ValidationError as error:
            tz = kwargs.get("tz", "")
            tz_param = f"&tz={tz}" if tz else ""
            start = booking_sudo._en_fuseau(instant_choisi)
            return request.redirect(
                f"/appointment/b/{booking_id}/{token}"
                f"/schedule/{start.year}/{start.month}"
                f"?error={quote_plus(str(error))}{tz_param}"
            )
        booking_sudo.action_confirm()
        # Consentements. C'est ICI que se refermait le trou : un lien personnel
        # ne passe par aucun formulaire d'accueil, donc rien n'était ni vérifié
        # ni demandé, et la rencontre pouvait naître enregistrable sans qu'on
        # ait rien à montrer. Une case vue et laissée décochée est une réponse
        # (un refus), pas une absence : on ne transmet que ce qui a réellement
        # été affiché. Jamais bloquant — un consentement manquant empêche
        # l'ENREGISTREMENT, pas le rendez-vous.
        try:
            self._bf_recording_notice_answer(booking_sudo, kwargs)
            demandes = [a["code"] for a in booking_sudo._bf_missing_consents()]
            collected = {
                code: bool(kwargs.get("bf_consent_%s" % code))
                for code in demandes
                if kwargs.get("bf_consent_shown_%s" % code)
            }
            booking_sudo._bf_ensure_consents(
                collected=collected,
                source_note="/appointment/b/%d/.../confirm" % booking_sudo.id,
            )
        except Exception:
            _logger.exception(
                "Consentements à la confirmation (réservation %s)", booking_sudo.id)
        # Le créneau est fixé : c'est maintenant qu'on peut demander au
        # demandeur s'il confirme ses invités. Plus tôt, l'invitation qu'ils
        # recevraient n'aurait pas de date.
        if booking_sudo._bf_pending_guests():
            gabarit = request.env.ref(
                "bf_appointment.mail_template_guest_confirmation_request",
                raise_if_not_found=False)
            if gabarit:
                try:
                    gabarit.sudo().send_mail(booking_sudo.id, force_send=False)
                except Exception:
                    _logger.exception(
                        "Envoi de la demande de confirmation d'invités (réservation %s)",
                        booking_sudo.id)
        # Le lien a servi. Marqué APRÈS la confirmation : un échec de créneau
        # renvoie l'usager au calendrier, et son lien doit encore marcher.
        booking_sudo._mark_link_used()
        # Un DÉPLACEMENT ne se dit pas comme une première confirmation.
        #
        # Jusqu'ici les deux recevaient « voici votre confirmation », sans un
        # mot sur l'heure qu'ils viennent de quitter. L'avis qui porte l'AVANT
        # et l'APRÈS existe déjà dans `bf_calendar_invite`, il vit sur
        # l'événement d'agenda, et le déplacement de la réservation l'a déjà armé au moment
        # où on arrive ici : `_sync_meeting` a écrit la nouvelle heure sur
        # l'événement, ce qui a compté la révision et retenu l'ancienne valeur.
        #
        # ⚠️ Lien MOU vers `bf_calendar_invite` : ce module tourne chez des
        # locataires qui ne l'ont pas. Sans lui, on retombe exactement sur le
        # comportement d'avant, c'est-à-dire la confirmation.
        deplacement = bool(debut_precedent) and debut_precedent != instant_choisi
        avis_envoye = False
        if deplacement:
            try:
                evenement = booking_sudo.meeting_id
                if (
                    evenement
                    and "bf_change_notice_due" in evenement._fields
                    and evenement.sudo()._bf_change_notice_due()
                ):
                    evenement.sudo()._bf_send_change_notice()
                    avis_envoye = True
            except Exception:
                _logger.exception(
                    "Avis de déplacement (réservation %s)", booking_sudo.id)
        # Send our branded confirmation email with ICS attachment
        if not avis_envoye:
            try:
                template = request.env.ref(
                    "bf_appointment.mail_template_appointment_confirmation"
                ).sudo()
                booking_sudo._send_appointment_email(template, recipient="booker")
            except Exception as e:
                _logger.error(
                    "Failed to send confirmation email for booking %d: %s",
                    booking_sudo.id,
                    e,
                )
        # Notify the organizer (BF employee) so they get a heads-up. Stock
        # Odoo calendar.event invitations are suppressed by our
        # CalendarEvent._track_subtype override (avoids the duplicate "Date
        # mise à jour" notification storm), so we deliver our own branded
        # internal email instead. Skip if the organizer would just be the
        # booker (e.g. self-test where employee email == booker partner).
        try:
            organizer_partner = booking_sudo.user_id.partner_id
            booker_emails = booking_sudo.partner_ids.mapped("email")
            if (
                organizer_partner
                and organizer_partner.email
                and organizer_partner.email not in booker_emails
            ):
                # 🔴 « Nouvelle réservation » pour une rencontre qui existait
                # déjà fait lire à l'organisateur un deuxième rendez-vous là où
                # il n'y en a qu'un, déplacé. Et il ne peut PAS l'apprendre par
                # l'avis envoyé au demandeur : celui-ci écarte l'organisateur,
                # par construction, parce qu'ailleurs c'est lui qui bouge la
                # rencontre. Ici, c'est le client.
                org_template = request.env.ref(
                    "bf_appointment.mail_template_organizer_reschedule"
                    if deplacement
                    else "bf_appointment.mail_template_organizer_new_booking"
                ).sudo()
                booking_sudo._send_appointment_email(
                    org_template, attach_ics=True, recipient="organizer"
                )
        except Exception as e:
            _logger.error(
                "Failed to notify organizer for booking %d: %s",
                booking_sudo.id,
                e,
            )
        # Mark past-due "before" schedules as already sent to prevent
        # the cron from sending all reminders at once for near-future bookings
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for schedule in booking_sudo.type_id.email_schedule_ids.filtered(
            lambda s: s.active and s.trigger == "before"
        ):
            send_at = booking_sudo.start - timedelta(hours=schedule.hours)
            if now >= send_at:
                booking_sudo.sent_schedule_ids = [(4, schedule.id)]
        return request.redirect(
            f"/appointment/b/{booking_id}/{token}"
        )

    @route(
        "/appointment/b/<int:booking_id>/<string:token>",
        type="http",
        auth="public",
        website=True,
    )
    def appointment_confirmation_page(self, booking_id, token, **kwargs):
        """Show the booking confirmation/details page."""
        _apply_locale_from_request()
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        redirect = _redirect_to_booker_lang(booking_sudo)
        if redirect:
            return redirect
        # Always render the confirmation in the booker display tz so the web
        # page, the confirmation email and the ICS attachment agree. We
        # intentionally do NOT honour a transient ?tz here: the picker's
        # optional override only affects slot display, not the final record.
        tz_name = booking_sudo._get_booker_display_tz()
        if tz_name in pytz.all_timezones_set:
            booking_sudo = booking_sudo.with_context(tz=tz_name)
        values = {
            "booking_sudo": booking_sudo,
            "access_token": token,
            "tz_name": tz_name,
            "tz_city_name": request.env["bf.timezone"].sudo().tz_city(tz_name),
            **_bf_consent_valeurs(booking_sudo),
        }
        response = request.render(
            "bf_appointment.appointment_confirmation_page", values
        )
        return _apply_security_headers(response)

    @route(
        "/appointment/b/<int:booking_id>/<string:token>/consents/send",
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def appointment_consents_send(self, booking_id, token, **kwargs):
        """Faire partir le lien des consentements de la rencontre.

        POST seulement, jeton CSRF exigé (`website=True`) : un GET d'antivirus
        ou d'aperçu de lien n'envoie rien. Le lien part à l'adresse au dossier,
        jamais à qui clique ; la limite d'envoi est dans le modèle.
        """
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        booking_sudo.bf_send_consent_links()
        return request.redirect(f"/appointment/b/{booking_id}/{token}?consents_sent=1")

    @route(
        "/appointment/b/<int:booking_id>/<string:token>/cancel",
        type="http",
        auth="public",
        website=True,
        methods=["GET", "POST"],
    )
    def appointment_cancel(self, booking_id, token, **kwargs):
        """Annuler un rendez-vous. En GET, on DEMANDE d'abord.

        ⚠️ Le GET ne doit jamais annuler, et il ne doit pas non plus rendre un
        405. Les deux se sont vérifiés :

        * Un lien d'annulation part dans la description de l'ICS
          (« Annuler : … »), donc il se clique depuis l'agenda, en GET. La
          route n'acceptait que POST : le client recevait la page brute
          « 405 Method Not Allowed » de Werkzeug. Signalé en production le
          2026-08-20, en éprouvant les liens uniques.
        * Faire annuler le GET serait pire. Les antivirus de messagerie et les
          aperçus de lien suivent les URL des courriels : un rendez-vous se
          serait annulé tout seul, sans que personne ne clique. C'est
          précisément pourquoi la mutation reste en POST.

        Le GET rend donc une page qui demande confirmation, avec un formulaire
        qui poste. La mutation n'a pas bougé d'un pouce.
        """
        _apply_locale_from_request()
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        # GET seulement (un HEAD n'est pas redirigé, et ne mute toujours pas).
        redirect = _redirect_to_booker_lang(booking_sudo)
        if redirect:
            return redirect
        # ⚠️ `!= "POST"`, PAS `== "GET"`. Werkzeug ajoute HEAD d'office à toute
        # règle qui accepte GET, mais `httprequest.method` vaut alors "HEAD" :
        # la garde écrite en `== "GET"` était donc FAUSSE sur un HEAD, et la
        # requête tombait dans la branche qui MUTE. 🔴 Vécu en production le
        # 2026-08-24 : un rendez-vous client confirmé cinq minutes plus tôt a été
        # annulé par le HEAD d'un antivirus de messagerie suivant le lien
        # « Annuler » de l'ICS. Reproduit avec un seul `curl -I`, sans aucun clic.
        # On énumère ce qui MUTE (POST), jamais ce qui ne mute pas.
        if request.httprequest.method != "POST":
            if booking_sudo.state == "canceled":
                return request.redirect(f"/appointment/b/{booking_id}/{token}")
            response = request.render(
                "bf_appointment.appointment_cancel_confirm",
                {"booking_sudo": booking_sudo, "access_token": token},
            )
            return _apply_security_headers(response)
        # Skip if already cancelled (idempotent + avoid duplicate emails)
        already_cancelled = booking_sudo.state == "canceled"
        # Capture cancellation reason before action_cancel (it may flip
        # active=False / clear writable state in some flows).
        reason = (kwargs.get("cancellation_reason") or "").strip()
        if reason and not already_cancelled:
            booking_sudo.sudo().cancellation_reason = reason[:2000]
        booking_sudo.with_context(
            no_mail_to_attendees=True,
            tracking_disable=True,
            mail_notrack=True,
        ).action_cancel()
        # Send our branded cancellation emails (suppress stock Odoo notifications above).
        # Both copies come from `resource.booking._bf_send_cancellation_notices`,
        # which is the same path the backend dialog uses: one cancellation, one
        # letter, whoever pressed the button.
        if not already_cancelled:
            booking_sudo._bf_send_cancellation_notices(
                to_booker=True, to_organizer=True,
            )
        response = request.render(
            "bf_appointment.appointment_cancelled", {}
        )
        return _apply_security_headers(response)

    # ---- Helpers ----

    def _bf_adresses_du_calendrier(self, booking_id, token, debut, maintenant, tz):
        """Les adresses que le calendrier affiche : mois voisins et confirmation.

        Pas de mois précédent quand le mois affiché est déjà celui de
        maintenant : il n'y aurait que du passé.
        """
        base = f"/appointment/b/{booking_id}/{token}"
        suffixe = f"?tz={tz}" if tz else ""

        def mois(decalage):
            jour = debut + relativedelta(months=decalage)
            return f"{base}/schedule/{jour.year}/{jour.month}{suffixe}"

        return {
            "precedent": mois(-1) if debut > maintenant else False,
            "suivant": mois(1),
            "confirmer": f"{base}/confirm",
        }

    def _get_type_by_slug(self, slug):
        """Get a public booking type by its slug."""
        BookingType = request.env["resource.booking.type"].sudo()
        return BookingType.search(
            [("slug", "=", slug), ("is_public", "=", True)],
            limit=1,
        )

    def _bf_reservation_par_jeton(self, booking_id, access_token):
        """Validate access token and return sudoed booking."""
        if not access_token:
            return False
        # Rate limit: block IPs with too many failed token attempts
        if not _check_token_rate_limit():
            _logger.warning(
                "Token rate limit exceeded for IP %s",
                _client_ip(),
            )
            return False
        booking_sudo = (
            request.env["resource.booking"]
            .sudo()
            .with_context(active_test=False)
            .browse(booking_id)
        )
        if (
            not booking_sudo.exists()
            or not booking_sudo.access_token
            or not hmac.compare_digest(booking_sudo.access_token, access_token)
        ):
            _record_token_failure()
            return False
        return booking_sudo.with_context(
            using_portal=True,
            active_test=False,
            tz=booking_sudo._get_booker_display_tz(),
        )

    @staticmethod
    def _validate_intake_value(field, value):
        """Validate an intake field value against its declared type."""
        if not value:
            return value
        if field.field_type == "email":
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value):
                return ""
        elif field.field_type == "phone":
            # Allow digits, spaces, dashes, parens, plus sign
            if not re.match(r"^[\d\s\-()+.]{7,20}$", value):
                return ""
        elif field.field_type == "number":
            try:
                float(value)
            except ValueError:
                return ""
        elif field.field_type == "select":
            # Validate against allowed options
            if field.select_options:
                allowed = {
                    opt.strip()
                    for opt in field.select_options.split("\n")
                    if opt.strip()
                }
                if value not in allowed:
                    return ""
        return value

    def _save_intake_answers(self, booking, booking_type, kwargs):
        """Save custom intake field answers from the form."""
        IntakeAnswer = request.env["appointment.intake.answer"].sudo()
        for field in booking_type.intake_field_ids:
            key = f"intake_{field.id}"
            value = (kwargs.get(key) or "").strip()
            value = self._validate_intake_value(field, value)
            if value:
                IntakeAnswer.create({
                    "booking_id": booking.id,
                    "field_id": field.id,
                    "value": value,
                })

    def _bf_save_guests(self, booking, booking_type, kwargs, partner):
        """Enregistre les invités saisis, en attente de confirmation."""
        if not booking_type.allow_guests:
            return False
        brut = (kwargs.get("bf_guests") or "").strip()
        if not brut:
            return False
        Guest = request.env["resource.booking.guest"].sudo()
        adresses, ecartees = Guest._bf_parse_emails(
            brut,
            exclure=[partner.email, booking.user_id.partner_id.email],
            maximum=booking_type.max_guests or 0,
        )
        for adresse in adresses:
            Guest.create({"booking_id": booking.id, "email": adresse})
        if ecartees:
            _logger.info(
                "Réservation %s : %d saisie(s) d'invité écartée(s) (format, "
                "doublon ou demandeur lui-même)", booking.id, ecartees)
        return bool(adresses)

    @route(
        [
            "/appointment/b/<int:booking_id>/<string:token>/guests/confirm",
            "/appointment/b/<int:booking_id>/<string:token>/guests/decline",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["GET", "POST"],
    )
    def appointment_guests(self, booking_id, token, **kwargs):
        """Confirme ou écarte les invités saisis par le demandeur.

        🔴 Le GET ne décide RIEN, et c'est le cœur du dispositif. Ce lien part
        dans un courriel : les antivirus de messagerie et les aperçus de lien
        suivent les URL. Si le GET confirmait, les invitations partiraient
        toutes seules, sans qu'un humain ait cliqué — c'est-à-dire exactement le
        pourriel que cette confirmation existe pour empêcher. Le GET montre donc
        la liste et demande; seul le POST agit.

        🔴 Le jeton ne suffit pas, ni au GET ni au POST : le
        formulaire public le remet au navigateur sur la seule adresse tapée.
        Il faut la clé (`key`) de la demande de confirmation, partie à
        l'adresse du demandeur (`bf_guest_key`), sauf pour une demande partie
        avant 2.65.0 (`_bf_guests_for_key`). Sans elle : rien ne change, et une
        page neutre qui ne dit rien de la réservation ni du carnet.
        """
        _apply_locale_from_request()
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        ecarter = request.httprequest.path.endswith("/decline")
        en_attente, par_la_cle = booking_sudo._bf_guests_for_key(kwargs.get("key"))
        if not par_la_cle and not en_attente:
            return _apply_security_headers(
                request.render("bf_appointment.appointment_guests_link_invalid", {}))
        # Reportée dans les formulaires de la page, pour que le POST la porte.
        guest_key = kwargs.get("key") if par_la_cle else ""

        # ⚠️ `!= "POST"`, PAS `== "GET"`. Werkzeug ajoute HEAD d'office à toute
        # règle qui accepte GET, mais `httprequest.method` vaut alors "HEAD" :
        # la garde écrite en `== "GET"` était donc FAUSSE sur un HEAD, et la
        # requête tombait dans la branche qui MUTE. 🔴 Vécu en production le
        # 2026-08-24 : un rendez-vous client confirmé cinq minutes plus tôt a été
        # annulé par le HEAD d'un antivirus de messagerie suivant le lien
        # « Annuler » de l'ICS. Reproduit avec un seul `curl -I`, sans aucun clic.
        # On énumère ce qui MUTE (POST), jamais ce qui ne mute pas.
        if request.httprequest.method != "POST":
            response = request.render(
                "bf_appointment.appointment_guests_confirm",
                {
                    "booking_sudo": booking_sudo,
                    "access_token": token,
                    "guest_key": guest_key,
                    "guests": en_attente,
                    "decline": ecarter,
                    "done": not en_attente,
                },
            )
            return _apply_security_headers(response)

        if not bf_rate_limit("guests_confirm", 10, 600, key=token):
            return request.redirect(f"/appointment/b/{booking_id}/{token}")
        if en_attente:
            if ecarter:
                en_attente._bf_decline()
            else:
                en_attente._bf_confirm()
        response = request.render(
            "bf_appointment.appointment_guests_confirm",
            {
                "booking_sudo": booking_sudo,
                "access_token": token,
                "guest_key": guest_key,
                # Sans la clé (demande d'avant 2.65.0), ceux qu'elle visait seulement.
                "guests": booking_sudo.guest_ids if par_la_cle else en_attente,
                "decline": ecarter,
                "done": True,
            },
        )
        return _apply_security_headers(response)

    @route(
        [
            "/appointment/b/<int:booking_id>/<string:token>/attendance",
            "/appointment/b/<int:booking_id>/<string:token>/attendance/decline",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["GET", "POST"],
    )
    def appointment_attendance(self, booking_id, token, **kwargs):
        """Confirme ou décline la présence du demandeur à son rendez-vous.

        🔴 Le GET ne décide RIEN. Ce lien part dans un rappel : les antivirus
        de messagerie et les aperçus de lien suivent les URL. Le 2026-08-24,
        le HEAD de l'un d'eux a annulé un rendez-vous confirmé cinq minutes
        plus tôt, en suivant le lien « Annuler » d'un ICS — reproduit avec un
        seul `curl -I`. Ici la faute serait pire : une présence marquée
        « confirmée » sans qu'un humain ait cliqué enverrait le conseiller sur
        la route en s'y fiant. Une confirmation fausse vaut moins que pas de
        réponse du tout. Le GET montre donc et demande; seul le POST écrit.

        Le jeton du lien suffit, comme pour l'annulation : c'est la même
        autorisation, partie à la même adresse. Pas de clé supplémentaire ici,
        contrairement aux invités — là, le jeton est remis au navigateur par
        un formulaire public, ce qui n'est pas le cas d'un rappel.
        """
        _apply_locale_from_request()
        booking_sudo = self._bf_reservation_par_jeton(booking_id, token)
        if not booking_sudo:
            return request.redirect("/appointment")
        decline = request.httprequest.path.endswith("/decline")
        ouvert = booking_sudo.bf_attendance_open()

        # ⚠️ `!= "POST"`, PAS `== "GET"`. Werkzeug ajoute HEAD d'office à toute
        # règle qui accepte GET, et `httprequest.method` vaut alors "HEAD" :
        # une garde écrite `== "GET"` tombe dans la branche qui MUTE.
        # On énumère ce qui MUTE, jamais ce qui ne mute pas.
        if request.httprequest.method != "POST":
            return _apply_security_headers(request.render(
                "bf_appointment.appointment_attendance",
                {
                    "booking_sudo": booking_sudo,
                    "access_token": token,
                    "decline": decline,
                    "ouvert": ouvert,
                    "done": False,
                },
            ))

        if not bf_rate_limit("attendance", 10, 600, key=token):
            return request.redirect(f"/appointment/b/{booking_id}/{token}")
        booking_sudo._bf_attendance_set(not decline)
        # ⚠️ La page se lit sur l'état ÉCRIT, jamais sur l'intention de l'URL.
        # `ouvert` a été calculé avant l'écriture : une réponse arrivant à la
        # seconde où la rencontre se termine ne s'écrit pas, et la page aurait
        # pourtant annoncé « présence confirmée ». Annoncer une confirmation qui
        # n'a pas eu lieu est exactement le mensonge que cette route existe pour
        # empêcher — qu'il vienne d'un antivirus ou d'une course.
        booking_sudo.invalidate_recordset(["bf_attendance_state"])
        etat = booking_sudo.bf_attendance_state
        return _apply_security_headers(request.render(
            "bf_appointment.appointment_attendance",
            {
                "booking_sudo": booking_sudo,
                "access_token": token,
                "decline": etat == "declined",
                "ouvert": booking_sudo.bf_attendance_open(),
                "done": etat in ("confirmed", "declined"),
            },
        ))
