"""Traverser la page d'accord de l'appariement comme le ferait la personne.

Depuis la 18.0.12.4.0, `/auth/start` ne rend plus le code : il rend une page, et seul le
POST « Autoriser » de `/auth/consent` l'émet. Les essais qui ont besoin d'un code passent
par ici, et l'essai qui garde la page elle-même est `test_accord.py`.
"""
import html
import re

CONSENT = "/bf_otp/mobile/v1/auth/consent"


def champs_de_la_page(page):
    return {k: html.unescape(v)
            for k, v in re.findall(r'name="([a-z_]+)" value="([^"]*)"', page)}


def autoriser(case, url_start, decision="allow"):
    """GET de la page d'accord, puis POST de la décision. Rend la réponse du POST."""
    page = case.url_open(url_start, allow_redirects=False)
    assert page.status_code == 200, (page.status_code, page.headers.get("Location"))
    return case.url_open(CONSENT, data=dict(champs_de_la_page(page.text), decision=decision),
                         allow_redirects=False)
