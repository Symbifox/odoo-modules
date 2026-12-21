"""Refuse to run an installed app that is no longer offered to this user.

An app installed from ``/scoped_app`` keeps working whatever the tenant decides
afterwards: the phone holds the manifest and opens ``/scoped_app/<path>``
directly. Every full page load of such an app comes through here, so this is the
one place that sees them all, including apps installed before 18.0.3.36.0.

The URL names the actions it opens, and through them the tiles
(``models/pwa_app.py``, ``_path_allowed``). A load the user may not make is sent
to the same page in the full web client (``/odoo/...``): they lose the
standalone app, not their work. Odoo's own access
rules still decide what that page shows.

Navigating inside the app does not reach the server; the next launch or reload
does.
"""

from urllib.parse import quote

from odoo import http
from odoo.http import request

from odoo.addons.web.controllers.home import Home

SCOPED_PREFIX = "/scoped_app/"


class BrandedHome(Home):

    @http.route()
    def web_client(self, s_action=None, **kw):
        path = request.httprequest.path
        # Not signed in yet: the parent sends the browser to the login page with the
        # full URL, so the check happens on the way back.
        if path.startswith(SCOPED_PREFIX) and request.db and request.session.uid:
            env = request.env(user=request.session.uid)
            user = env.user.exists()
            subpath = path[len(SCOPED_PREFIX):]
            apps = env["bluefox_branding.pwa_app"]
            # The whole URL: the router also reads ``?action=``.
            if user and not apps._path_allowed(request.httprequest.full_path, user):
                target = "/odoo/" + quote(subpath, safe="/:@!$&'()*+,;=-._~")
                query = request.httprequest.query_string.decode("latin-1")
                if query:
                    target += "?" + query
                return request.redirect(target, 303)
        return super().web_client(s_action=s_action, **kw)
