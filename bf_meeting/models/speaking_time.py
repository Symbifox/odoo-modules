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

import hashlib
import json
import math
import re
import unicodedata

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


# ---------------------------------------------------------------------------
# Temps EXACT : les segments envoyés par le processeur
# ---------------------------------------------------------------------------

# Au-delà, ce n'est pas une rencontre : une journée de 12 h compte ~15 000 segments.
# Bornes de l'entrée écrite par RPC : chaque valeur hostile doit rester sous la seconde
# de calcul. Une rencontre de 12 h compte environ 15 000 segments (≈ 500 Ko).
BRUT_MAX = 2 * 1024 * 1024
SEGMENTS_MAX = 30000
NOMS_MAX = 200
NOM_BRUT_MAX = 400
# Deux jours : un segment qui finit plus loin est une donnée fausse.
FIN_MAX_S = 2 * 86400.0
ORIGINES = ('diarization', 'tracks')


def _cle(nom):
    """Clé d'appariement d'un nom entre segments et verbatim : casse et accents ignorés.

    Le glossaire du processeur peut corriger « Francois » en « François » dans le texte
    après que les segments ont reçu leur nom.
    """
    decompose = unicodedata.normalize('NFKD', _nom(nom).casefold())
    return ''.join(c for c in decompose if not unicodedata.combining(c))


def lire_segments(brut):
    """(origine, [(nom, début, fin)]) depuis `speaking_segments_json`, ou None.

    Format (processeur, `speaking_segments`) :
        {"version": 1, "source": "diarization" | "tracks",
         "segments": [["Nom", début_s, fin_s], ...]}
    Le champ s'écrit par RPC : tout ce qui ne tient pas exactement à ce format est
    refusé en entier, plutôt qu'à moitié lu.
    """
    if not brut or not isinstance(brut, str) or len(brut) > BRUT_MAX:
        return None
    # La borne compte des octets : deux millions de caractères peuvent en peser huit.
    if len(brut.encode('utf-8', 'surrogatepass')) > BRUT_MAX:
        return None
    try:
        data = json.loads(brut)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get('version') != 1:
        return None
    origine = data.get('source')
    segments = data.get('segments')
    if origine not in ORIGINES or not isinstance(segments, list):
        return None
    if not segments or len(segments) > SEGMENTS_MAX:
        return None
    lus = []
    noms = {}
    for s in segments:
        if not isinstance(s, list) or len(s) != 3:
            return None
        brut_nom, debut, fin = s
        if not isinstance(brut_nom, str):
            return None
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (debut, fin)):
            return None
        try:
            debut, fin = float(debut), float(fin)
        except OverflowError:
            # Un entier JSON de plus de 309 chiffres : refusé, pas une erreur.
            return None
        if not (math.isfinite(debut) and math.isfinite(fin)):
            return None
        if debut < 0 or fin > FIN_MAX_S:
            return None
        if fin <= debut or len(brut_nom) > NOM_BRUT_MAX:
            continue
        # Un nom se nettoie une fois, pas à chaque segment.
        nom = noms.get(brut_nom)
        if nom is None:
            if len(noms) >= NOMS_MAX:
                return None
            nom = noms[brut_nom] = _nom(brut_nom)
        # Un segment vide ou à rebours ne compte pas ; un nom vide ou trop long non plus,
        # comme au verbatim.
        if not nom or len(nom) > 80:
            continue
        lus.append((nom, debut, fin))
    return (origine, lus) if lus else None


def _union(intervalles):
    """Durée couverte par des intervalles qui peuvent se chevaucher."""
    total, fin_courante, debut_courant = 0.0, None, None
    for debut, fin in sorted(intervalles):
        if fin_courante is None or debut > fin_courante:
            if fin_courante is not None:
                total += fin_courante - debut_courant
            debut_courant, fin_courante = debut, fin
        else:
            fin_courante = max(fin_courante, fin)
    if fin_courante is not None:
        total += fin_courante - debut_courant
    return total


def signature_tours(verbatim):
    """Empreinte de la SUITE des locuteurs du verbatim (casse et accents ignorés).

    Prise quand les segments arrivent : un verbatim retouché ensuite (deux noms échangés,
    une partie des tours d'« Intervenant 2 » donnée à « Marie », la fin d'un tour coupée
    et donnée à la personne suivante) n'a plus la même empreinte, même si l'ensemble des
    noms ne change pas. Chaque tour compte, avec son heure : on ne replie pas deux tours
    consécutifs d'une même personne (le verbatim du processeur n'en a jamais), sinon une
    frontière déplacée (A, B devenu A, B, B) passerait inaperçue. Une retouche du texte
    seul garde l'empreinte.
    """
    suite = ['%s\t%s' % (_cle(tour['nom']), tour['debut']) for tour in lire_tours(verbatim or '')]
    return hashlib.sha256('\n'.join(suite).encode('utf-8')).hexdigest()


def exact(segments_json, verbatim, signature=None):
    """Statistiques EXACTES depuis les segments, ou None (on revient au verbatim).

    Même forme que `analyser`, avec 'source': 'exact' et 'origin' : 'diarization' ou
    'tracks'. Temps de parole et plus longue intervention viennent des segments ; les
    questions, du texte du verbatim, joint par le nom.

    🔴 Les noms des segments et ceux du verbatim doivent être les MÊMES ensembles. Un
    verbatim renommé à la main après coup (« Intervenant 2 » devenu « Marie ») ne
    répond plus aux segments : c'est le verbatim, corrigé par un humain, qui a raison,
    et le temps redevient approché. Un renommage partiel (une partie des tours de
    « Intervenant 2 » seulement) aussi. Les ensembles ne voient pas un échange de noms :
    `signature`, l'empreinte de la suite des locuteurs prise à l'arrivée des segments
    (`signature_tours`), doit aussi répondre au verbatim d'aujourd'hui.

    Sans tour lisible au verbatim (vidé, par exemple), rien : pas de noms sans texte.
    """
    lus = lire_segments(segments_json)
    if not lus:
        return None
    origine, segments = lus
    texte = analyser(verbatim) if verbatim else None
    if not texte or not texte['speakers']:
        return None
    if signature is not None and signature != signature_tours(verbatim):
        return None
    questions, mots, graphies = {}, {}, {}
    for p in texte['speakers']:
        k = _cle(p['name'])
        questions[k] = questions.get(k, 0) + p['questions']
        mots[k] = mots.get(k, 0) + p.get('words', 0)
        # Le nom affiché est celui du verbatim (le glossaire a pu corriger « Francois »).
        graphies.setdefault(k, p['name'])
    cles = {}
    for n, _d, _f in segments:
        if n not in cles:
            cles[n] = _cle(n)
    if set(cles.values()) != set(questions):
        return None
    segments.sort(key=lambda s: (s[1], s[2]))
    par_cle, rang, intervalles = {}, {}, {}
    # Une intervention : des segments consécutifs de la même personne, sans personne
    # d'autre qui commence entre eux. Sa durée est le temps de parole qu'elle couvre
    # (union de ses segments, silences exclus) : la plus longue ne dépasse jamais le
    # temps total, et un silence n'allonge rien.
    courant, parole_run, fin_run = None, 0.0, 0.0
    for nom, debut, fin in segments:
        k = cles[nom]
        if k not in par_cle:
            par_cle[k] = {'name': graphies.get(k, nom), 'seconds': 0.0, 'turns': 0, 'longest_s': 0.0,
                          'questions': questions.get(k, 0), 'words': mots.get(k, 0),
                          'generic': etiquette_generique(nom)}
            rang[k] = len(rang)
            intervalles[k] = []
        intervalles[k].append((debut, fin))
        stats = par_cle[k]
        if k == courant:
            # Segments triés par début : l'union se tient au fil de l'eau.
            if debut >= fin_run:
                parole_run += fin - debut
            elif fin > fin_run:
                parole_run += fin - fin_run
            fin_run = max(fin_run, fin)
        else:
            courant, parole_run, fin_run = k, fin - debut, fin
            stats['turns'] += 1
        stats['longest_s'] = max(stats['longest_s'], parole_run)
    for k, stats in par_cle.items():
        stats['seconds'] = _union(intervalles[k])
    total = sum(s['seconds'] for s in par_cle.values())
    personnes = sorted(par_cle.values(), key=lambda s: (-s['seconds'], rang[_cle(s['name'])]))
    for s in personnes:
        s['share'] = round(100.0 * s['seconds'] / total, 1) if total else 0.0
        s['seconds'] = round(s['seconds'], 1)
        s['longest_s'] = round(s['longest_s'], 1)
    return {
        'source': 'exact',
        'origin': origine,
        'untimed_turns': 0,
        'total_s': round(total, 1),
        'turns': sum(s['turns'] for s in personnes),
        'generic_turns': sum(s['turns'] for s in personnes if s['generic']),
        'speakers': personnes,
    }
