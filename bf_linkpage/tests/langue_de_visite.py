"""Ouvrir une page publique dans la langue de la visite.

Dès que le français est installé à côté de l'anglais, Odoo envoie quelqu'un qui
lit en français de `/x` vers `/fr/x` (module `http_routing`). Un essai qui
interdit TOUTE redirection prend celle-là pour une faute, ou pire, passe sans
avoir atteint la page. Seule la redirection de langue est suivie, une fois et
vers la même adresse : toute autre revient telle quelle à l'essai.
"""

from urllib.parse import urlsplit


def ouvrir_sans_suivre(essai, url, **options):
    """`url_open` sans suivre les redirections, sauf celle de la langue."""
    reponse = essai.url_open(url, allow_redirects=False, **options)
    cible = urlsplit(reponse.headers.get("Location") or "")
    voulue = urlsplit(url)
    codes = essai.env["res.lang"].search([]).mapped("url_code")
    if (
        reponse.status_code == 303
        and cible.path in ["/%s%s" % (code, voulue.path) for code in codes]
        and cible.query == voulue.query
    ):
        reponse = essai.url_open(
            "%s?%s" % (cible.path, cible.query) if cible.query else cible.path,
            allow_redirects=False, **options)
    return reponse
