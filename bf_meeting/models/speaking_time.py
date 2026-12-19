"""Temps de parole tiré du verbatim d'un compte rendu.

Le processeur de rencontres écrit une ligne par tour de parole :

    **[12:34] Nom:** texte            (horodaté, depuis novembre 2026)
    **[Nom]:**                         (sans heure, plus ancien ; le texte suit)
    [00:12:34] Nom : texte             (importé en texte)

Le verbatim ne porte que l'heure de DÉBUT d'un tour. Sa durée est donc approchée :
l'écart jusqu'au tour suivant, plafonné pour ne pas compter un silence, et pour le
dernier tour, une estimation tirée du nombre de mots. Avant le premier tour horodaté, un
tour sans heure est un en-tête (un titre en gras) et il est écarté ; après, il est gardé et
estimé d'après ses mots, et le tableau le dit (une ancienne règle « 90 % horodatés »
jetait de vrais tours en silence). Sans aucune heure, tout le temps est estimé
d'après les mots.

Calibré sur quelques milliers de tours de comptes rendus réels : médiane de 2,67
mots par seconde, 1,22 au 5e centile. Un tour plus lent que ça contient du silence.

Rien ici ne touche la base : `analyser()` prend du texte et rend un dict, pour que les
essais puissent l'éprouver sans Odoo.
"""

import re

# Débit médian mesuré (mots par seconde) : estime un tour sans tour suivant.
MOTS_PAR_SECONDE = 2.67
# Débit plancher (5e centile) : au-delà de mots / plancher + marge, le reste est du silence.
MOTS_PAR_SECONDE_PLANCHER = 1.2
MARGE_S = 5.0

_HEURE = r'\[(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\]'
# Quantificateurs bornés et classes sans « : » : chaque motif reste linéaire, même sur
# une ligne hostile de 32 000 espaces (`(.+?)\s*:` y prenait 4,8 s).
# Un nom de plus de 80 caractères n'en est pas un : la ligne continue le tour en cours.
_TOUR_HORODATE = re.compile(
    r'^\*\*' + _HEURE + r'\s*([^:\n*]{0,79}[^:\s*])\s*:\s*\*\*\s*(.*)$')
# Format des verbatims importés en texte (`[00:00:02] Jean T. : texte`).
_TOUR_HORODATE_NU = re.compile(
    r'^' + _HEURE + r'\s*([^:\n\]*]{0,79}[^:\s\]*])\s*:(?:\s+(.*))?$')
_TOUR_SANS_HEURE = re.compile(r'^\*\*\[([^\]\n]{1,80})\]\s*:\s*\*\*\s*(.*)$')
# Anciens formats du processeur, lus seulement quand aucun tour n'est lu
# autrement : un verbatim déjà lu ne change pas. Un nom ne commence ni par un chiffre,
# ni par un tiret, ni par une marque de mise en forme.
# A : « Nom  00:04 » seul sur sa ligne, le texte dessous (souvent après « - »).
_TOUR_NOM_HEURE = re.compile(
    r'^([^\s\-–:\d\[*#>][^:\n]{0,79}?)\s+(?:(\d{1,2}):)?(\d{1,3}):(\d{2})$')
# B : « Nom: texte », sans heure, quand au moins la moitié des lignes ont cette forme.
_TOUR_NOM_DEUX_POINTS = re.compile(r'^([^\s\-–:\d\[*#>][^:\n]{0,59}?)\s?:(?:\s+(.*))?$')
NOM_MOTS_MAX = 6

# Une étiquette de diarisation, avec ce qui la suit : « Intervenant 3 », « Speaker A »,
# « Intervenant acheteur », « Unknown speaker », « Inconnu 2 ». Un rôle ou une machine en
# tête : « Système téléphonique », « Appelant », « Réceptionniste ».
_ETIQUETTE_GENERIQUE = re.compile(
    r'^(?:intervenante?|speaker|locut(?:eur|rice)|spk|unknown|inconnu\w*)(?![^\W\d_])'
    r'|^(?:syst[eè]me|appelant|caller|r[ée]ceptionniste|receptionist)\b',
    re.IGNORECASE)
# Une machine n'importe où dans l'étiquette : « Paul D. - Boîte vocale », « Lucie B.
# (messagerie vocale) », « Message d'accueil automatique ».
_ETIQUETTE_MACHINE = re.compile(
    r'bo[iî]te vocale|messagerie vocale|r[ée]pondeur|voicemail|message d.accueil'
    r'|accueil automatique',
    re.IGNORECASE)
_QUESTION = re.compile(r'\?+')
# Le « ? » d'une adresse web n'est pas une question.
# Ancrée au début d'un mot : `\S+://` repartait de chaque position d'un long jeton
# (quadratique : 26 s pour 100 000 caractères).
_ADRESSE = re.compile(r'(?<!\S)\S*?://\S*|\bwww\.\S+')
# Contrôles bidirectionnels : un nom qui en porte s'afficherait à l'envers.
_BIDI = re.compile('[\u200e\u200f\u202a-\u202e\u2066-\u2069]')


def _nom(brut):
    return ' '.join(_BIDI.sub('', brut or '').split())


def etiquette_generique(nom):
    """« Intervenant 3 », « Unknown », « Système téléphonique » : pas une personne nommée."""
    nom = (nom or '').strip()
    return bool(_ETIQUETTE_GENERIQUE.match(nom) or _ETIQUETTE_MACHINE.search(nom))


def _mots(texte):
    return len(texte.split())


def lire_tours(verbatim):
    """Les tours de parole du verbatim : [{'debut': s ou None, 'nom', 'texte'}].

    Une ligne qui n'ouvre pas de tour continue le tour en cours. Ce qui précède le
    premier tour (titre, en-tête) n'appartient à personne et est ignoré. Un nom vide
    (après retrait des contrôles bidirectionnels) n'ouvre pas de tour.
    """
    tours = []
    lignes = [brute for brute in (ligne.strip() for ligne in (verbatim or '').splitlines())
              if brute]
    for brute in lignes:
        tour = None
        if brute.startswith('**['):
            m = _TOUR_HORODATE.match(brute)
            if m:
                h, mi, s, nom, texte = m.groups()
                tour = (int(h or 0) * 3600 + int(mi) * 60 + int(s), nom, texte)
            else:
                m = _TOUR_SANS_HEURE.match(brute)
                if m:
                    tour = (None, m.group(1), m.group(2))
        elif brute.startswith('['):
            m = _TOUR_HORODATE_NU.match(brute)
            if m:
                h, mi, s, nom, texte = m.groups()
                tour = (int(h or 0) * 3600 + int(mi) * 60 + int(s), nom, texte or '')
        if tour and _nom(tour[1]):
            tours.append({'debut': tour[0], 'nom': _nom(tour[1]), 'morceaux': [tour[2]]})
        elif tours:
            # Une liste, jointe à la fin : recoller la chaîne à chaque ligne était
            # quadratique sur un long tour.
            tours[-1]['morceaux'].append(brute)
    if not tours:
        tours = _lire_tours_anciens(lignes)
    for tour in tours:
        tour['texte'] = ' '.join(m for m in tour.pop('morceaux') if m).strip()
    return tours


def _lire_tours_anciens(lignes):
    """Les tours des anciens formats A et B (voir les motifs), ou [] si aucun ne tient."""
    tours = []
    horodatees = [_TOUR_NOM_HEURE.match(ligne) for ligne in lignes]
    if sum(1 for m in horodatees if m) >= 3:
        precedente = -1
        for ligne, m in zip(lignes, horodatees):
            if m:
                h, mi, s = m.group(2, 3, 4)
                debut = int(h or 0) * 3600 + int(mi) * 60 + int(s)
                # Une heure qui recule n'ouvre pas de tour : c'est du texte (« vers 14:00 »).
                if debut >= precedente and _nom(m.group(1)):
                    precedente = debut
                    tours.append({'debut': debut, 'nom': _nom(m.group(1)), 'morceaux': []})
                    continue
            if tours:
                tours[-1]['morceaux'].append(ligne.lstrip('-– ').strip())
        return tours
    deux_points = [_TOUR_NOM_DEUX_POINTS.match(ligne) for ligne in lignes]
    deux_points = [m if m and len(m.group(1).split()) <= NOM_MOTS_MAX else None
                   for m in deux_points]
    if not lignes or sum(1 for m in deux_points if m) < 0.5 * len(lignes):
        return []
    for ligne, m in zip(lignes, deux_points):
        if m and _nom(m.group(1)):
            tours.append({'debut': None, 'nom': _nom(m.group(1)), 'morceaux': [m.group(2) or '']})
        elif tours:
            tours[-1]['morceaux'].append(ligne)
    return tours


def _duree_estimee(mots):
    return mots / MOTS_PAR_SECONDE


def _durees(tours):
    """Durée de chaque tour, et la source : 'approx' (heures) ou 'words' (mots seuls).

    Un tour sans heure, ou suivi d'un tour sans heure, est estimé d'après ses mots.
    """
    if not any(t['debut'] is not None for t in tours):
        return [_duree_estimee(_mots(t['texte'])) for t in tours], 'words'
    durees = []
    for i, tour in enumerate(tours):
        mots = _mots(tour['texte'])
        suivant = tours[i + 1]['debut'] if i + 1 < len(tours) else None
        if tour['debut'] is not None and suivant is not None:
            ecart = suivant - tour['debut']
            plafond = mots / MOTS_PAR_SECONDE_PLANCHER + MARGE_S
            # Un écart nul ou négatif (heures désordonnées, deux tours à la même seconde)
            # ne vaut rien : on estime.
            durees.append(min(ecart, plafond) if ecart > 0 else _duree_estimee(mots))
        else:
            durees.append(_duree_estimee(mots))
    return durees, 'approx'


def analyser(verbatim):
    """Statistiques de parole par personne, ou None si le verbatim n'a aucun tour.

    {'source': 'approx' | 'words', 'total_s', 'turns', 'generic_turns',
     'speakers': [{'name', 'seconds', 'share', 'turns', 'longest_s', 'questions',
                   'words', 'generic'}]}   trié du plus long temps au plus court.
    """
    tours = lire_tours(verbatim)
    premier = next((i for i, t in enumerate(tours) if t['debut'] is not None), None)
    if premier:
        # Avant le premier tour horodaté, un tour sans heure est un en-tête.
        tours = tours[premier:]
    if not tours:
        return None
    durees, source = _durees(tours)
    par_nom = {}
    rang = {}
    # Monologue : des tours consécutifs de la même personne forment une seule prise de
    # parole (la diarisation coupe souvent une phrase en deux tours).
    courant_nom, courant_s = None, 0.0
    for tour, duree in zip(tours, durees):
        # « Alice » et « alice » sont la même personne : la première graphie l'emporte.
        nom = tour['nom'].casefold()
        if nom not in par_nom:
            par_nom[nom] = {'name': tour['nom'], 'seconds': 0.0, 'turns': 0, 'longest_s': 0.0,
                            'questions': 0, 'words': 0,
                            'generic': etiquette_generique(tour['nom'])}
            rang[nom] = len(rang)
        stats = par_nom[nom]
        stats['seconds'] += duree
        stats['words'] += _mots(tour['texte'])
        stats['questions'] += len(_QUESTION.findall(_ADRESSE.sub(' ', tour['texte'])))
        if nom == courant_nom:
            courant_s += duree
        else:
            courant_nom, courant_s = nom, duree
            stats['turns'] += 1
        stats['longest_s'] = max(stats['longest_s'], courant_s)
    total = sum(s['seconds'] for s in par_nom.values())
    personnes = sorted(par_nom.values(),
                       key=lambda s: (-s['seconds'], rang[s['name'].casefold()]))
    for s in personnes:
        s['share'] = round(100.0 * s['seconds'] / total, 1) if total else 0.0
        s['seconds'] = round(s['seconds'], 1)
        s['longest_s'] = round(s['longest_s'], 1)
    return {
        'source': source,
        # Tours sans heure gardés dans un calcul « approché » : estimés à leurs mots.
        'untimed_turns': (sum(1 for t in tours if t['debut'] is None)
                          if source == 'approx' else 0),
        'total_s': round(total, 1),
        'turns': sum(s['turns'] for s in personnes),
        'generic_turns': sum(s['turns'] for s in personnes if s['generic']),
        'speakers': personnes,
    }
