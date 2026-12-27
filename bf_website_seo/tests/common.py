"""A fake web for the SEO health check: no request ever leaves the test."""
import itertools
from unittest.mock import patch

import requests

BASE = "https://example.test"


_counter = itertools.count(1)


def page(title=None, description=None, lang="fr-CA",
         canonical=None, hreflang=None, h1=("Heading",), body="", jsonld=None, og=True):
    """A page; title and description are unique by default (no duplicate finding)."""
    n = next(_counter)
    title = f"Page title number {n} for the tests" if title is None else title
    description = (f"A meta description number {n} that is long enough to be within the "
                   "recommended range of characters.") if description is None else description
    head = [f"<title>{title}</title>"]
    if description:
        head.append(f'<meta name="description" content="{description}"/>')
    if canonical:
        head.append(f'<link rel="canonical" href="{canonical}"/>')
    for code, href in (hreflang or {}).items():
        head.append(f'<link rel="alternate" hreflang="{code}" href="{href}"/>')
    if og:
        head += ['<meta property="og:title" content="t"/>', '<meta property="og:description" content="d"/>',
                 '<meta property="og:image" content="i"/>']
    for block in jsonld or []:
        head.append(f'<script type="application/ld+json">{block}</script>')
    h1s = "".join(f"<h1>{h}</h1>" for h in h1)
    return (f'<html lang="{lang}"><head>{"".join(head)}</head>'
            f"<body>{h1s}{body}</body></html>")


def sitemap(urls):
    locs = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>')


class FakeResponse:
    def __init__(self, url, status=200, text="", headers=None):
        self.url = url
        self.status_code = status
        self.text = text
        self.content = text.encode()
        self.headers = {"content-type": "text/html; charset=utf-8", **(headers or {})}

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308) and "location" in self.headers


class FakeWeb:
    """routes: {url: response | [responses...] | exception | callable(method, headers)}"""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def request(self, session, method, url, headers=None, allow_redirects=True, timeout=None, **kw):
        self.calls.append((method, url, dict(headers or {})))
        route = self.routes.get(url)
        if route is None:
            return FakeResponse(url, 404, "not found")
        if isinstance(route, list):
            route = route.pop(0) if len(route) > 1 else route[0]
        if callable(route) and not isinstance(route, FakeResponse):
            route = route(method, headers or {})
        if isinstance(route, Exception):
            raise route
        if isinstance(route, int):
            return FakeResponse(url, route, "")
        if isinstance(route, str):
            ctype = "application/xml" if url.endswith(".xml") else \
                "text/plain" if url.endswith(".txt") else "text/html; charset=utf-8"
            return FakeResponse(url, 200, route, {"content-type": ctype})
        return route

    def patch(self):
        web = self

        def fake(session, method, url, **kw):
            return web.request(session, method, url, **kw)
        return patch.object(requests.Session, "request", fake)


def basic_site(extra=None, pages=None):
    """A healthy two-language site; `pages` overrides the default pages."""
    fr_home, en_home = BASE + "/", BASE + "/en"
    alt = {"fr-CA": fr_home, "en-CA": en_home}
    routes = {
        BASE + "/robots.txt": f"User-agent: *\nSitemap: {BASE}/sitemap.xml\n",
        "http://example.test/": FakeResponse("http://example.test/", 301, "",
                                             {"location": BASE + "/"}),
        "https://www.example.test/": FakeResponse("https://www.example.test/", 301, "",
                                                  {"location": BASE + "/"}),
        BASE + "/sitemap.xml": sitemap([fr_home]),
        fr_home: page(canonical=fr_home, hreflang=alt,
                      jsonld=['{"@graph": [{"@type": "ProfessionalService"}]}']),
        en_home: page(lang="en-CA", canonical=en_home, hreflang=alt,
                      jsonld=['{"@graph": [{"@type": "ProfessionalService"}]}']),
    }
    routes.update(pages or {})
    routes.update(extra or {})
    return routes
