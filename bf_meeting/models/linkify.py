"""Rendre cliquables les adresses web écrites en clair dans une rencontre.

Les points d'un compte rendu, ses questions ouvertes, ses livrables et son
résumé sont du TEXTE : ils viennent du JSON structuré que produit le raffinement,
lui-même tiré d'un verbatim. Les trois surfaces qui les montrent les
échappaient chacune à sa façon, et une URL n'y était jamais un lien, même
écrite à la main. Ce module est le seul endroit où une adresse devient un lien.

🔴 Toujours échapper, puis lier. Le texte vient d'une transcription et d'un
modèle de langue : un `<a href="javascript:…">` dicté ou recopié doit sortir en
texte. Seules les adresses `http://` et `https://` deviennent des liens, et
l'adresse elle-même passe par `escape()` avant d'entrer dans l'attribut.
"""

import html
import re

from markupsafe import Markup, escape

# Une adresse s'arrête au premier blanc, chevron, guillemet ou accent grave.
_URL = re.compile(r"""https?://[^\s<>"'`]+""", re.IGNORECASE)
# La ponctuation qui clôt une phrase n'appartient pas à l'adresse :
# « voir https://exemple.com/a. » vise https://exemple.com/a
_FIN = '.,;:!?»”’)]}'
_PAIRES = {')': '(', ']': '[', '}': '{'}

# Une adresse SEULE, sans autre texte : c'est un lien de visio, pas un lieu.
_URL_SEULE = re.compile(r"""^https?://[^\s<>"'`]+$""", re.IGNORECASE)

# Le HTML se découpe en balises (et commentaires) et en texte entre elles.
_BALISE = re.compile(r'(<!--.*?-->|<[^>]*>)', re.DOTALL)
_OUVRE = re.compile(r'<(a|style|script)[\s>/]', re.IGNORECASE)
_FERME = re.compile(r'</(a|style|script)\s*>', re.IGNORECASE)

# Une adresse affichée en clair est un seul « mot » : sans point de coupure, elle
# impose sa largeur au courriel (558 px pour un lien Talk sur un téléphone de
# 390 px). Ce style la laisse se couper, et SEULEMENT elle : posé sur
# le lien, il ne s'hérite dans rien d'autre. Pas sur la cellule ni sur le corps :
# là, il coupait des mots ordinaires au bureau.
STYLE_COUPURE = 'word-break:break-word;overflow-wrap:anywhere;'

_LIEN = Markup('<a href="%s" target="_blank" rel="noopener noreferrer" '
               'style="' + STYLE_COUPURE + '">%s</a>')


def _rogner(url):
    """L'adresse sans la ponctuation de la phrase qui la suit.

    Une parenthèse fermante reste quand l'adresse en ouvre une (les pages de
    Wikipédia en portent) : on ne retire que ce qui n'a pas de pendant.
    """
    # Les comptes sont faits UNE fois : recompter à chaque caractère retiré
    # rendait `https://x` suivi de 100 000 « ) » quadratique (3,6 s mesurées).
    comptes = {fin: [url.count(ouvre), url.count(fin)] for fin, ouvre in _PAIRES.items()}
    fin_ = len(url)
    while fin_ and url[fin_ - 1] in _FIN:
        car = url[fin_ - 1]
        if car in comptes:
            ouvertes, fermees = comptes[car]
            if ouvertes >= fermees:
                break
            comptes[car][1] -= 1
        fin_ -= 1
    return url[:fin_]


def is_bare_url(text):
    """Vrai si le texte n'est qu'une adresse web, blancs autour mis à part."""
    return bool(text) and isinstance(text, str) and bool(_URL_SEULE.match(text.strip()))


SEPARATEUR = ' — '


def fold_location(location, link):
    """Le lieu et le lien en UNE valeur, pour ce qui n'a qu'une clé de lieu.

    L'échange entre locataires (et la fédération) ne portent que `location` :
    un pair encore en 3.76.1 la lit telle quelle, et un pair en 3.77 la déplie
    avec `unfold_location`.
    """
    lieu = (location or '').strip()
    lien = (link or '').strip()
    # Pas une sous-chaîne : « …/room12 » au lieu ne contient pas le lien « …/room1 ».
    if not lien or lieu == lien or unfold_location(lieu)[1] == lien:
        return lieu
    return f'{lieu}{SEPARATEUR}{lien}' if lieu else lien


def unfold_location(value):
    """(lieu, lien) d'une valeur repliée par `fold_location`."""
    valeur = (value or '').strip()
    if is_bare_url(valeur):
        return '', valeur
    if SEPARATEUR in valeur:
        lieu, lien = valeur.rsplit(SEPARATEUR, 1)
        if is_bare_url(lien):
            return lieu.strip(), lien.strip()
    return valeur, ''


# Ce qu'un lieu dit d'une salle virtuelle sans nommer aucun endroit. À côté du
# lien de visio ou de la page du rendez-vous, il ne fait que les répéter
# (« Nextcloud Talk — <salle> » à côté du lien de la salle).
LIEUX_VIRTUELS = frozenset({
    'nextcloud talk', 'talk', 'visio', 'visioconférence', 'vidéoconférence',
    'en ligne', 'online', 'video call', 'videoconference', 'zoom', 'teams',
    'microsoft teams', 'google meet', 'jitsi', 'jitsi meet',
})


def place_without_links(location, links):
    """Le lieu à montrer à côté de `links` (lien de visio, page), sans les répéter.

    * une adresse seule, ou repliée (« texte — adresse ») qui est l'un des
      liens, sort du lieu ; une AUTRE adresse reste, avec son texte ;
    * ce qui reste du lieu sort aussi s'il ne nomme qu'une salle virtuelle
      (« Nextcloud Talk ») et qu'un lien est montré à côté ;
    * sans aucun lien à côté, le lieu reste tel qu'il est écrit.
    """
    valeur = (location or '').strip()
    liens = {(lien or '').strip() for lien in links if lien}
    liens.discard('')
    if not valeur or not liens:
        return valeur
    lieu, lien = unfold_location(valeur)
    if lien and lien not in liens:
        return valeur
    if lieu.strip().rstrip(' :').lower() in LIEUX_VIRTUELS:
        return ''
    return lieu


def linkify_text(text):
    """Du texte brut en HTML sûr, ses adresses web devenues des liens.

    Rend toujours un `Markup`, vide pour une valeur vide. Une valeur qui est
    déjà du `Markup` est du HTML : elle passe par `linkify_html`, jamais par un
    second échappement qui afficherait ses balises.
    """
    if isinstance(text, Markup):
        return linkify_html(text)
    if text is None or text is False:
        return Markup('')
    if not isinstance(text, str):
        text = str(text)
    parts = []
    pos = 0
    for match in _URL.finditer(text):
        url = _rogner(match.group(0))
        # « https:// » seul, ou rogné jusque-là, n'est pas une adresse.
        if not url.split('://', 1)[1].strip('/'):
            continue
        parts.append(escape(text[pos:match.start()]))
        parts.append(_LIEN % (url, url))
        pos = match.start() + len(url)
    parts.append(escape(text[pos:]))
    return Markup('').join(parts)


def linkify_html(value):
    """Un HTML déjà assaini, ses adresses écrites en clair devenues des liens.

    Seul le TEXTE entre les balises est touché, et jamais celui d'un `<a>`
    (le lien existe déjà) ni d'un `<style>` ou d'un `<script>`. Chaque morceau
    de texte est désentité puis repasse par `linkify_text`, qui l'échappe de
    nouveau : `&amp;` reste `&amp;`, et un `&lt;script&gt;` reste du texte.
    """
    if not value:
        return value
    # Ce qui n'est pas déjà du `Markup` n'a pas été assaini : c'est du texte.
    # Lui faire confiance comme à du HTML laisserait passer ses balises.
    if not isinstance(value, Markup):
        return linkify_text(value)
    source = str(value)
    parts = []
    profondeur = 0
    for morceau in _BALISE.split(source):
        if not morceau:
            continue
        if morceau.startswith('<'):
            parts.append(Markup(morceau))
            if morceau.startswith('<!--'):
                continue
            if _FERME.match(morceau):
                profondeur = max(profondeur - 1, 0)
            elif _OUVRE.match(morceau) and not morceau.rstrip().endswith('/>'):
                profondeur += 1
            continue
        if profondeur or 'http' not in morceau.lower():
            parts.append(Markup(morceau))
            continue
        parts.append(linkify_text(html.unescape(morceau)))
    return Markup('').join(parts)
