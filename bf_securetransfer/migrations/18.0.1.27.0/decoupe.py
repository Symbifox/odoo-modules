"""Découpe des coquilles de courriel.

Même outil pour la source (XML) et pour les corps stockés (jsonb, une valeur par
langue) : il ne réécrit que la coquille, et recopie le contenu au caractère près.
Deux familles :

- « table » : fond #F8FAFC, carte de 600 px (en-tête foncé au logo + titre, filet
  d'accent, contenu, séparateur, pied), double filet du bas. Banque d'heures,
  relances, invitation au sondage, mise à jour du calendrier.
- « div » : bf_securetransfer, en-tête `background:#{dark}`, filet, carte blanche,
  pied centré (slogan, « Propulsé par », pied HTML).

`decouper(corps, pied=..., bouton=...)` rend le corps sans coquille, ou None si un
repère manque (tout ou rien : l'appelant laisse alors le gabarit tel quel).
"""
import html
import re

H2 = '<h2 style="font-size:22px;font-weight:400;margin:0 0 16px 0;">{}</h2>'
PIED = '<p style="margin:24px 0 0 0;font-size:12px;line-height:18px;color:#6B7280;">{}</p>'

# Repères d'une coquille d'origine : logo, carte de 600 px, en-tête sur fond foncé.
# Le fond foncé de bf_securetransfer s'écrit `background:#{dark}` ; son bouton, une fois
# découpé, `background-color:#{dark}` : seul le premier est un repère.
REPERES = re.compile(
    r'/brand/logo/|logo\.png|width="600"|background(?:-color)?:\s*\{\{\s*brand_dark\s*\}\}'
    r'|background:\s*#\{dark\}|logo_src')

_ATTRS = r'''(?:"[^"]*"|'[^']*'|[^'">])*?'''


def a_une_coquille(corps):
    return bool(corps) and bool(REPERES.search(corps))


def _fin(corps, debut, tag):
    """Position juste après la balise qui ferme l'élément `tag` ouvert à `debut`.

    Une balise auto-fermante (`<td/>`, `<div .../>` de la source XML) ne compte pas.
    """
    motif = re.compile(r'<(/?)%s\b%s(/?)>' % (tag, _ATTRS), re.I)
    profondeur = 0
    for m in motif.finditer(corps, debut):
        if m.group(1):
            profondeur -= 1
        elif m.group(2):
            if profondeur == 0:
                return m.end()
            continue
        else:
            profondeur += 1
        if profondeur == 0:
            return m.end()
    return None


def _ouverture(corps, debut):
    """Fin de la balise ouvrante qui commence à `debut`."""
    m = re.compile(r'<\w+\b%s/?>' % _ATTRS).match(corps, debut)
    return m.end() if m else None


def _interieur(corps, debut, tag):
    """(balise ouvrante, intérieur, fin) de l'élément `tag` ouvert à `debut`."""
    ouv = _ouverture(corps, debut)
    fin = _fin(corps, debut, tag)
    if ouv is None or fin is None:
        return None
    if corps[ouv - 2:ouv] == '/>':
        return corps[debut:ouv], '', fin
    fermeture = corps.rfind('</', ouv, fin)
    return corps[debut:ouv], corps[ouv:fermeture], fin


def _balise(corps, tag, contient, debut=0, fin=None):
    """Première balise ouvrante `tag` (entre debut et fin) dont le texte contient `contient`."""
    for m in re.compile(r'<%s\b%s/?>' % (tag, _ATTRS), re.I).finditer(corps, debut, fin if fin is not None else len(corps)):
        if contient in m.group(0):
            return m
    return None


def _vide(fragment):
    """Vrai quand un fragment n'a aucun texte visible (filet, espace insécable)."""
    texte = html.unescape(html.unescape(re.sub(r'<[^>]+>', '', fragment)))
    return not texte.replace('\xa0', '').strip()


def _enfants(corps, debut, fin, tag):
    """Éléments `tag` de premier niveau entre debut et fin : [(ouvrante, intérieur)]."""
    sortie = []
    motif = re.compile(r'<%s\b' % tag, re.I)
    p = debut
    while True:
        m = motif.search(corps, p, fin)
        if not m:
            return sortie
        morceau = _interieur(corps, m.start(), tag)
        if morceau is None:
            return None
        sortie.append(morceau[:2])
        p = morceau[2]


def _bloc(contenu):
    """Le contenu gardé, recopié tel quel (indentation comprise), sans ses blancs de bord."""
    return contenu.strip('\n').rstrip()


# ── famille « table » ────────────────────────────────────────────────────────

def _decouper_table(corps, pied, bouton):
    fond = _balise(corps, 'table', 'F8FAFC')
    if not fond:
        return None
    debut = fond.start()
    # Une <div> qui n'enveloppe que la coquille (sondage, calendrier) part avec elle.
    avant = re.search(r'<div\b%s>\s*$' % _ATTRS, corps[:debut])
    if avant:
        debut = avant.start()
        fin = _fin(corps, debut, 'div')
    else:
        fin = _fin(corps, debut, 'table')
    if fin is None:
        return None
    prefixe, suffixe = corps[:debut], corps[fin:]
    if suffixe.strip():
        return None
    carte = _balise(corps, 'table', 'width="600"', debut, fin)
    if not carte:
        return None
    c_debut = carte.start()
    c_fin = _fin(corps, c_debut, 'table')
    lignes = _enfants(corps, _ouverture(corps, c_debut), c_fin, 'tr')
    if not lignes:
        return None
    titre, contenus, pieds, apres_separateur = None, [], [], False
    for _ouv, ligne in lignes:
        cellule = re.search(r'<td\b', ligne)
        if not cellule:
            continue
        morceau = _interieur(ligne, cellule.start(), 'td')
        if morceau is None:
            return None
        ouv, interieur, _f = morceau
        if titre is None and ('brand_dark' in ouv or '<img' in interieur):
            droite = re.findall(r'<td\b[^>]*align="right"[^>]*>(.*?)</td>', interieur, re.S)
            if not droite:
                return None
            titre = droite[-1].strip()
        elif 'height:4px' in ouv:
            continue
        elif 'height:1px' in ouv or ('height:1px' in interieur and _vide(interieur)):
            apres_separateur = True
        elif apres_separateur:
            pieds.append(interieur)
        else:
            contenus.append(interieur)
    if not titre or not contenus:
        return None
    morceaux = [prefixe.rstrip() if prefixe.strip() else '', H2.format(titre)]
    morceaux += [_bloc(c) for c in contenus]
    if pied == 'garder':
        morceaux += ['<div style="margin:24px 0 0 0;">\n' + _bloc(p) + '\n</div>' for p in pieds]
    elif pied == 'gauche':
        # Le pied est une table à deux cellules : à gauche le texte propre au gabarit,
        # à droite les liens légaux, que la mise en page commune porte déjà.
        if len(pieds) != 1:
            return None
        cellule = re.search(r'<td\b', pieds[0])
        morceau = cellule and _interieur(pieds[0], cellule.start(), 'td')
        if not morceau:
            return None
        morceaux.append(PIED.format(morceau[1].strip()))
    nouveau = '\n'.join(m for m in morceaux if m) + '\n'
    return _boutons(nouveau, bouton)


def _boutons(corps, bouton):
    if not bouton:
        return corps
    variable, remplacements = bouton
    if variable and variable not in corps:
        corps = corps.replace('\n<h2 ', '\n%s\n<h2 ' % variable, 1) if '\n<h2 ' in corps else variable + '\n' + corps
    for avant, apres in remplacements:
        corps = corps.replace(avant, apres)
    return corps


# ── famille « div » (bf_securetransfer) ──────────────────────────────────────

def _decouper_div(corps, pied, bouton):
    ext = _balise(corps, 'div', 'max-width:600px')
    if not ext:
        return None
    fin = _fin(corps, ext.start(), 'div')
    if fin is None or corps[fin:].strip():
        return None
    prefixe = corps[:ext.start()]
    enfants = _enfants(corps, _ouverture(corps, ext.start()), fin, 'div')
    if not enfants or len(enfants) != 4:
        return None
    (entete_o, entete), (filet_o, _filet), (carte_o, carte), (pied_o, pied_i) = enfants
    if '{dark}' not in entete_o or 'height:4px' not in filet_o or 'text-align:center' not in pied_o:
        return None
    droite = re.findall(r'<td\b[^>]*align="right"[^>]*>(.*?)</td>', entete, re.S)
    if not droite:
        return None
    titre = droite[-1].strip()
    # Le slogan et le pied HTML de la société : la mise en page commune les porte.
    # Reste « Propulsé par », propre à la marque du transfert.
    reste = pied_i
    for cle in ('tagline', 'footer_html'):
        m = _balise(reste, 'div', "visuals['%s']" % cle)
        if not m:
            return None
        morceau = _interieur(reste, m.start(), 'div')
        if morceau is None:
            return None
        reste = reste[:m.start()] + reste[morceau[2]:]
    # Le logo ne sert plus : l'en-tête est celui de la mise en page commune.
    m = _balise(prefixe, 't', 't-set="logo_src"')
    if m:
        fin_t = m.end()
        if not m.group(0).endswith('/>'):
            f = re.compile(r'\s*</t>').match(prefixe, fin_t)
            fin_t = f.end() if f else fin_t
        debut_t = prefixe.rfind('\n', 0, m.start()) + 1
        prefixe = prefixe[:debut_t] + prefixe[fin_t:].lstrip(' \t').lstrip('\n')
    if 'logo_src' in prefixe:
        return None
    morceaux = [prefixe.rstrip() if prefixe.strip() else '', H2.format(titre), _bloc(carte)]
    if reste.strip():
        morceaux.append(PIED.format(reste.strip()))
    nouveau = '\n'.join(m for m in morceaux if m) + '\n'
    return _boutons(nouveau, bouton)


def decouper(corps, famille, pied=None, bouton=None):
    if not corps:
        return None
    if famille == 'table':
        return _decouper_table(corps, pied, bouton)
    return _decouper_div(corps, pied, bouton)


# ── bf_securetransfer : corps CONDITIONNEL (marque blanche / « Propulsé par ») ──
# Choix de conception : une marque blanche (`powered_by` faux) garde SA coquille (logo,
# nom, couleurs, pied) ; une marque « Propulsé par » passe par la mise en page commune.
# Le code d'envoi pose la clé de contexte `bf_mise_en_page_commune` (et la mise en page)
# seulement dans le second cas. Le contenu est écrit UNE fois (`t-set` à corps).

CLE_COMMUNE = "bf_mise_en_page_commune"


def _enfants_pos(corps, debut, fin, tag):
    """Éléments `tag` de premier niveau : [(début, fin de l'ouvrante, début de la fermante, fin)]."""
    sortie = []
    motif = re.compile(r'<%s\b' % tag, re.I)
    p = debut
    while True:
        m = motif.search(corps, p, fin)
        if not m:
            return sortie
        ouv = _ouverture(corps, m.start())
        f = _fin(corps, m.start(), tag)
        if ouv is None or f is None:
            return None
        ferm = ouv if corps[ouv - 2:ouv] == '/>' else corps.rfind('</', ouv, f)
        sortie.append((m.start(), ouv, ferm, f))
        p = f


def conditionner(corps):
    """Le corps conditionnel tiré d'un corps à coquille d'origine, ou None (tout ou rien)."""
    if not corps or CLE_COMMUNE in corps:
        return None
    ext = _balise(corps, 'div', 'max-width:600px')
    if not ext:
        return None
    fin = _fin(corps, ext.start(), 'div')
    if fin is None or corps[fin:].strip():
        return None
    prefixe = corps[:ext.start()]
    enfants = _enfants_pos(corps, _ouverture(corps, ext.start()), fin, 'div')
    if not enfants or len(enfants) != 4:
        return None
    (e0, e1, e2, _e3), (f0, f1, _f2, _f3), (c0, c1, c2, _c3), (p0, p1, p2, _p3) = enfants
    if '{dark}' not in corps[e0:e1] or 'height:4px' not in corps[f0:f1] or 'text-align:center' not in corps[p0:p1]:
        return None
    droite = re.findall(r'<td\b[^>]*align="right"[^>]*>(.*?)</td>', corps[e1:e2], re.S)
    if not droite:
        return None
    titre = droite[-1].strip()
    reste = corps[p1:p2]
    for cle in ('tagline', 'footer_html'):
        m = _balise(reste, 'div', "visuals['%s']" % cle)
        if not m:
            return None
        morceau = _interieur(reste, m.start(), 'div')
        if morceau is None:
            return None
        reste = reste[:m.start()] + reste[morceau[2]:]
    contenu = corps[c1:c2]
    bouton = 'background:#{primary}; color:#ffffff'
    if contenu.count(bouton) > 1:   # l'avis de téléchargement n'a pas de bouton
        return None
    contenu = contenu.replace(bouton, 'background-color:#{bouton}; color:#ffffff')
    coquille = corps[ext.start():c1] + '\n<t t-out="contenu"></t>\n' + corps[c2:fin]
    morceaux = [
        prefixe.rstrip(),
        '<t t-set="commune" t-value="ctx.get(\'%s\')"></t>' % CLE_COMMUNE,
        # Marque blanche : l'accent de la marque, comme avant. Mise en page commune :
        # sa couleur foncée, qui porte le texte blanc.
        '<t t-set="bouton" t-value="dark if commune else primary"></t>',
        '<t t-set="contenu">\n' + contenu.strip('\n').rstrip() + '\n</t>',
        '<t t-if="commune">',
        H2.format(titre),
        '<t t-out="contenu"></t>',
    ]
    if reste.strip():
        morceaux.append(PIED.format(reste.strip()))
    morceaux += ['</t>', '<t t-else="">', coquille, '</t>']
    return '\n'.join(m for m in morceaux if m) + '\n'
