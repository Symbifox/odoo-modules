"""Mobile scan page — a standalone surface over the business-card wizard.

Why a page and not an app screen: scanning a card is a ten-second, foreground,
occasional gesture. It needs no push, no offline store and no background work,
so the three things a native client buys are all unused. A page costs one
install-free URL instead of a repository, a fingerprint and a sideload.

The page is deliberately a *thin client*. It never re-implements extraction,
duplicate matching or the write to ``res.partner``: every route drives the
existing ``bf.contact.card.wizard``. Whichever backend that wizard talks to,
the page follows without a change here.

Routes are session-authenticated (``auth="user"``) and gated on the same group
as the backend wizard, so the page grants nothing the Odoo client would not.
The JSON routes use ``type="json"``: Odoo's JSON-RPC dispatcher demands an
``application/json`` body, which forces a CORS preflight on any cross-origin
attempt, so the session cookie cannot be replayed from another site.
"""

import json
import logging

from odoo import _, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

ENRICH_GROUP = "bf_contact_enrichment.group_bf_contact_enrich"

# Mirrors the wizard's editable fields. Order is the review form's order.
CARD_FIELDS = (
    "full_name", "first_name", "last_name", "function", "company",
    "email", "phone", "mobile", "website", "street", "city", "zip", "country",
)

ICONS = "/bf_contact_enrichment/static/src/scan"

#: Couleur d'accent par défaut de la page. Elle ne sert que si le locataire ne
#: déclare pas la sienne : une page installée sur le téléphone de quelqu'un
#: porte SA marque, pas celle de l'éditeur.
ACCENT_PAR_DEFAUT = "#29abe2"


def _accent():
    """(accent, encre) pour cette base, d'après la marque de la société.

    ⚠️ Le champ vit dans un module de marque qui n'est pas une dépendance
    d'ici : le lire sans garde ferait tomber la page sur toute base qui ne le
    porte pas. Absent, l'accent d'origine reste.

    La page est sombre par dessein (elle sert dans un salon, à bout de bras),
    donc seul l'accent suit la marque ; le fond, lui, reste noir.
    """
    accent = ""
    societe = request.env.company.sudo()
    if "report_brand_primary" in societe._fields:
        accent = (societe.report_brand_primary or "").strip()
    if not _est_une_couleur(accent):
        accent = ACCENT_PAR_DEFAUT
    return accent, _encre_sur(accent)


def _est_une_couleur(valeur):
    """Vrai pour un ``#rrggbb``. Le champ est libre, et une valeur bancale
    injectée telle quelle dans du CSS casserait la feuille entière."""
    if not valeur or len(valeur) != 7 or not valeur.startswith("#"):
        return False
    try:
        int(valeur[1:], 16)
    except ValueError:
        return False
    return True


def _encre_sur(accent):
    """Le texte posé SUR l'accent : sombre sur un accent clair, blanc sinon.

    Sans ce calcul, l'encre d'origine (presque noire) devient illisible dès
    qu'un locataire déclare une marque foncée, et le bouton principal de la
    page est le premier à en souffrir.
    """
    r, v, b = (int(accent[i:i + 2], 16) for i in (1, 3, 5))
    luminance = (0.2126 * r + 0.7152 * v + 0.0722 * b) / 255
    return "#06283a" if luminance > 0.55 else "#ffffff"

# The manifest is served from a controller rather than as a static file so
# ``start_url`` is the page itself; a static manifest would still work, but the
# icons and the scope would then be the only thing left in it.
MANIFEST = {
    # ``id`` pins the app's identity. Without it a browser derives one from
    # ``start_url``, so the day that URL moves the launcher treats it as a
    # different app and installs a second icon beside the first.
    "id": "/scan",
    # ``name``, ``short_name``, ``description`` and ``lang`` are worded for the
    # reader when the manifest is served (``scan_manifest``): a module-level
    # constant cannot go through ``_()``. ``bf_scan`` copies this dict, words its
    # own texts and no longer carries a ``lang`` key.
    "name": "Scan a card",
    "short_name": "Scan",
    "description": "Create a contact from a business card.",
    "start_url": "/scan",
    "scope": "/scan",
    "display": "standalone",
    "orientation": "portrait",
    "background_color": "#12161a",
    "theme_color": "#12161a",
    # Both purposes at both sizes. A launcher that wants a maskable icon and
    # finds only a 512 downscales it; Android asks for 192 far more often.
    "icons": [
        {"src": f"{ICONS}/icon-192.png",
         "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": f"{ICONS}/icon-512.png",
         "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": f"{ICONS}/icon-maskable-192.png",
         "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
        {"src": f"{ICONS}/icon-maskable-512.png",
         "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}

# Kept inline rather than under ``static/``: a worker must be served with a
# header a static route cannot set, so it never travels through the asset
# pipeline anyway. It caches the module's own static assets and one fixed
# offline page — never an authenticated page, never a card image.
#
# The navigation branch is what makes the page installable at all. Chromium
# only offers to install a page whose start URL answers with a 200 while the
# network is down, and it asks the worker for that answer. A worker that
# declares a fetch handler but never responds to navigations — the shape this
# file had at 18.0.1.1.1 — fails that check silently: no prompt, and the
# browser degrades to a bookmark shortcut carrying whatever icon it can find.
# The shell is loaded with ``cache: 'reload'``: ``addAll`` reads the HTTP cache, and
# Odoo serves ``/static/`` for a week, so without it a phone that opened the page last
# week would keep the old script. The cache name stays ``bf-scan-v2`` on purpose:
# ``bf_scan`` rewrites it (and two other anchors below) with ``str.replace``.
SERVICE_WORKER = """\
const CACHE = 'bf-scan-v2';
const OFFLINE = '/bf_contact_enrichment/static/src/scan/offline.html';
const SHELL = [
  '/bf_contact_enrichment/static/src/scan/scan.css',
  '/bf_contact_enrichment/static/src/scan/scan.js',
  '/bf_contact_enrichment/static/src/scan/icon-192.png',
  OFFLINE,
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, {cache: 'reload'})))).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') {
    return;
  }

  // Navigations inside /scan: always the network, because the page is
  // authenticated and personalised. Only when the network is unreachable does
  // the fixed offline shell stand in — it is the same answer for everyone, so
  // nothing about a session is ever stored on the device.
  const navigating = e.request.mode === 'navigate' ||
    (e.request.headers.get('accept') || '').includes('text/html');
  if (navigating && url.origin === self.location.origin &&
      url.pathname.startsWith('/scan')) {
    e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE).then(
      (hit) => hit || new Response(
        '<!DOCTYPE html><meta charset="utf-8"><title>Offline / Hors ligne</title>' +
        '<p>Offline. Pick up again when the network is back.</p>' +
        '<p lang="fr">Hors ligne. Reprenez quand le r\\u00e9seau revient.',
        {status: 200, headers: {'Content-Type': 'text/html; charset=utf-8'}}))));
    return;
  }

  // The module's own static assets, cache first.
  if (url.pathname.startsWith('/bf_contact_enrichment/static/')) {
    e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request)));
  }
});
"""


class BfContactScanPortal(http.Controller):

    @staticmethod
    def _refus(route, message):
        """Réponse d'erreur gérée, toujours journalisée.

        Sans cette ligne, un refus sort en HTTP 200 et ne laisse aucune trace :
        des enregistrements refusés n'ont été retrouvés qu'à la taille des
        réponses dans le journal du proxy.
        """
        _logger.warning("%s refusé pour %s : %s", route,
                        request.env.user.login, message)
        return {"error": message}

    # ── Helpers ─────────────────────────────────────────────────────

    @staticmethod
    def _may_scan():
        """Both rights the flow needs, checked together.

        Holding the enrichment group is not enough: on a stock Odoo only
        ``base.group_partner_manager`` may create or write a ``res.partner``,
        and a member without it can read a card but never save it. Checking
        both up front is what keeps someone from spending a model call and
        discovering the wall afterwards.
        """
        return (request.env.user.has_group(ENRICH_GROUP)
                and request.env["res.partner"].has_access("create"))

    @classmethod
    def _check_group(cls):
        """Raise unless the caller may both spend a scan and write a contact."""
        if not request.env.user.has_group(ENRICH_GROUP):
            raise AccessError(
                _("Your account does not have access to contact enrichment."))
        if not request.env["res.partner"].has_access("create"):
            raise AccessError(
                _("Your account can read contacts but not create them. "
                  "Ask for the “Contact Creation” right."))

    @staticmethod
    def _wizard(wizard_id):
        """Re-read a wizard the caller created, or raise.

        ``sudo`` is never used: the record is read as the session user, so the
        access rules on the transient model do the gatekeeping. A stale id
        (transients get vacuumed) surfaces as a clean message, not a traceback.
        """
        try:
            wiz = request.env["bf.contact.card.wizard"].browse(int(wizard_id))
        except (TypeError, ValueError):
            raise UserError(_("Invalid scan session."))
        if not wiz.exists():
            raise UserError(
                _("This scan session has expired. Take the photo again."))
        return wiz

    # ── The page ────────────────────────────────────────────────────

    @http.route("/scan", type="http", auth="user", methods=["GET"])
    def scan_page(self, **kw):
        """Render the standalone page.

        No ``website.layout``: this module has no business depending on the
        website app, and the backend chrome is exactly what makes an Odoo page
        unusable on a phone. The template carries its own shell.
        """
        accent, encre = _accent()
        return request.render("bf_contact_enrichment.scan_page", {
            "has_access": self._may_scan(),
            "user_name": request.env.user.name,
            "accent": accent,
            "accent_ink": encre,
        })

    # ── Step 1: read the card ───────────────────────────────────────

    @http.route("/scan/extract", type="json", auth="user", methods=["POST"])
    def scan_extract(self, image_b64=None, filename=None, **kw):
        """Run the card through the wizard and hand back the parsed fields."""
        self._check_group()
        image_b64 = (image_b64 or "").strip()
        if not image_b64:
            return self._refus("/scan/extract", _("No image received."))

        wiz = request.env["bf.contact.card.wizard"].create({
            "image": image_b64,
            "image_filename": filename or "card.jpg",
        })
        try:
            wiz.action_scan()
        except UserError as exc:
            # The wizard already phrases these for a human (unreadable card,
            # bridge down, unsupported file); pass them through as-is.
            return self._refus("/scan/extract", exc.args[0] if exc.args
                               else _("Could not read the card."))
        except Exception:  # noqa: BLE001 — never leak a traceback to a phone
            _logger.exception("Card scan failed for user %s", request.env.user.login)
            return {"error": _("Reading failed. Try again with a sharper "
                               "photo, or enter the contact by hand.")}

        match = wiz.matched_partner_id
        return {
            "wizard_id": wiz.id,
            "confidence": wiz.confidence or 0,
            "fields": {f: (wiz[f] or "") for f in CARD_FIELDS},
            "match": {
                "id": match.id,
                "name": match.display_name,
                "email": match.email or "",
            } if match else None,
            "mode": wiz.match_mode or "create",
        }

    # ── Step 2: write the contact ───────────────────────────────────

    @http.route("/scan/save", type="json", auth="user", methods=["POST"])
    def scan_save(self, wizard_id=None, fields=None, mode=None, **kw):
        """Apply the reviewed fields through the wizard's own write path."""
        self._check_group()
        try:
            wiz = self._wizard(wizard_id)
        except UserError as exc:
            return self._refus("/scan/save", exc.args[0])

        edited = fields or {}
        vals = {f: (edited.get(f) or False) for f in CARD_FIELDS if f in edited}
        if mode == "update" and not wiz.matched_partner_id:
            if wiz.match_mode == "create":
                # Aucun contact détecté à la lecture : l'usager n'a vu aucun
                # choix, on crée. Jusqu'en 18.0.2.6.4, la page envoyait
                # « update » pour toute carte nouvelle (bouton caché coché
                # d'office) et un téléphone peut garder ce script en cache.
                mode = "create"
            else:
                # Un contact avait été détecté et l'usager a choisi de le mettre
                # à jour, mais il a disparu depuis (fusion, suppression) :
                # créer ferait un doublon qu'il n'a pas demandé.
                return self._refus("/scan/save", _(
                    "No existing contact to update."))
        if mode in ("create", "update"):
            vals["match_mode"] = mode
        if vals:
            wiz.write(vals)

        try:
            action = wiz.action_apply()
        except UserError as exc:
            return self._refus("/scan/save",
                               exc.args[0] if exc.args else _("Saving refused."))
        except AccessError:
            # A record rule can still refuse this particular contact even when
            # the model-level right is held — multi-company, most often.
            return self._refus("/scan/save", _(
                "Your account is not allowed to edit this contact."))
        except Exception:  # noqa: BLE001
            _logger.exception("Card save failed for user %s", request.env.user.login)
            return {"error": _("Saving failed.")}

        # action_apply already resolved the partner and handed it back in its
        # act_window; read it from there rather than guessing at the last id.
        partner_id = (action or {}).get("res_id")
        if not partner_id:
            return self._refus("/scan/save", _(
                "Contact saved, but it could not be found afterwards."))
        partner = request.env["res.partner"].browse(partner_id)
        return {
            "partner_id": partner.id,
            "name": partner.display_name,
            "url": "/odoo/contacts/%s" % partner.id,
            "updated": wiz.match_mode == "update",
        }

    # ── PWA plumbing ────────────────────────────────────────────────

    @http.route("/scan/manifest.webmanifest", type="http", auth="public",
                methods=["GET"], save_session=False)
    def scan_manifest(self, **kw):
        """Serve the web app manifest.

        Public on purpose: it holds nothing private, and an authenticated 303 to
        the login page would silently make the page non-installable. A browser
        fetches a manifest without credentials unless the link tag says
        ``crossorigin="use-credentials"``, which the page's tag does: that is
        what lets the name follow the reader's language. Signed out, it falls
        back to the instance's default language and still installs.
        """
        manifest = dict(
            MANIFEST,
            name=_("Scan a card"),
            short_name=_("Scan"),
            description=_("Create a contact from a business card."),
            lang=(request.env.lang or "en_US").replace("_", "-"),
        )
        # ``private`` : le texte suit la langue de la requête (cookie, quand le
        # navigateur en envoie un), et un cache partagé la servirait à tous.
        return request.make_response(
            json.dumps(manifest, ensure_ascii=False),
            headers=[("Content-Type", "application/manifest+json; charset=utf-8"),
                     ("Cache-Control", "private, max-age=3600")],
        )

    @http.route("/scan/sw.js", type="http", auth="public", methods=["GET"],
                save_session=False)
    def scan_service_worker(self, **kw):
        """Serve the service worker with a scope above its own path.

        A worker served from ``/scan/sw.js`` may only claim ``/scan/`` by
        default, which does *not* cover ``/scan`` itself — the start page would
        stay uncontrolled and the install prompt would never appear. The header
        below widens the claim to ``/scan``.
        """
        return request.make_response(
            SERVICE_WORKER,
            headers=[("Content-Type", "application/javascript; charset=utf-8"),
                     ("Service-Worker-Allowed", "/scan"),
                     ("Cache-Control", "no-cache")],
        )
