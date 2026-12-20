# -*- coding: utf-8 -*-
"""Rattacher un nom du verbatim à l'équipe ou au client.

Les noms du temps de parole sont des chaînes du verbatim, pas des partenaires :
« Alexis », « Alexis M. », « Alexis Martel », « Intervenant 2 ». Sur une base réelle,
peu de noms répondent mot pour mot à un participant inscrit : le prénom seul est la
forme la plus courante.

Règle, dans l'ordre :
1. une étiquette de diarisation ou de machine (« Intervenant 2 », « Boîte vocale ») :
   non identifiée ;
2. le nom complet d'un candidat, casse et accents ignorés ;
3. une étiquette de rôle qui porte le nom ENTIER d'une organisation connue
   (« Consultant Blue Fox », « Représentante Acme Capital ») : le côté de cette organisation
   (sur une base réelle, ces rôles faisaient une part notable du non identifié) ;
4. le prénom (et l'initiale du nom s'il y en a une : « Alexis M. ») d'un ou plusieurs
   candidats, s'ils sont TOUS du même côté ;
5. sinon : non identifiée. On ne devine pas un côté.

Les organisations sont la société du mandat (l'équipe) et le client du mandat. Les
candidats sont les gens que la rencontre connaît (présences, organisateur), le
client du mandat et ses contacts, puis les usagers internes de la société. Un candidat
est de l'équipe s'il a un usager interne, du client sinon.

Rien ici ne touche la base : les essais l'éprouvent sans Odoo.
"""

import unicodedata

EQUIPE = 'team'
CLIENT = 'client'
AUTRE = 'other'


# Formes juridiques retirées d'un nom d'organisation : « Blue Fox inc. » se dit « Blue Fox ».
_FORMES = {'inc', 'ltee', 'ltd', 'llc', 'senc', 'sencrl', 'srl', 'corp', 'cie', 'enr', 'sas', 'sa'}


def cle(nom):
    """Casse, accents, ponctuation et espaces multiples ignorés."""
    decompose = unicodedata.normalize('NFKD', (nom or '').casefold())
    sans_accent = ''.join(c for c in decompose if not unicodedata.combining(c))
    propre = ''.join(c if c.isalnum() else ' ' for c in sans_accent)
    return ' '.join(propre.split())


def _organisation(nom):
    mots = [m for m in cle(nom).split() if m not in _FORMES]
    # Un nom d'un seul mot de moins de quatre lettres (« XYZ ») se retrouverait par hasard.
    if not mots or (len(mots) == 1 and len(mots[0]) < 4):
        return None
    return mots


def _contient(mots, sous):
    n = len(sous)
    return any(mots[i:i + n] == sous for i in range(len(mots) - n + 1))


def classer(nom, candidats, generique, organisations=(), complets=()):
    """Le côté d'un nom : EQUIPE, CLIENT ou AUTRE.

    `candidats` : [(nom complet, est_interne)], les gens connus de la rencontre (présences,
    organisateur, contacts du client) : un prénom seul peut répondre à eux.
    `complets` : [(nom complet, est_interne)] qui ne répondent qu'à leur nom complet
    (toute l'équipe de la société) : un « Alexis » du client absent des présences ne
    devient pas l'Alexis de l'équipe. `generique` : la fonction qui repère
    une étiquette de diarisation (celle de bf_meeting, pour une seule définition).
    `organisations` : [(nom de l'organisation, est_interne)].
    """
    if not nom or generique(nom):
        return AUTRE
    k = cle(nom)
    if not k:
        return AUTRE
    cotes_complets = {bool(interne) for n, interne in list(candidats) + list(complets) if cle(n) == k}
    if len(cotes_complets) == 1:
        return EQUIPE if cotes_complets.pop() else CLIENT
    if cotes_complets:
        # Deux personnes du même nom, de part et d'autre : on ne tranche pas.
        return AUTRE
    mots = k.split()
    cotes_org = {bool(interne) for org, interne in organisations
                 if (o := _organisation(org)) and _contient(mots, o)}
    if len(cotes_org) == 1:
        return EQUIPE if cotes_org.pop() else CLIENT
    if cotes_org:
        return AUTRE
    prenom = mots[0]
    # « Alexis M » : prénom et initiale du nom de famille. « Alexis Martel » sans
    # correspondance complète n'est pas un prénom seul : on ne le réduit pas.
    initiale = None
    if len(mots) == 2 and len(mots[1]) == 1:
        initiale = mots[1]
    elif len(mots) > 1:
        return AUTRE
    cotes = set()
    for n, interne in candidats:
        m = cle(n).split()
        if not m or m[0] != prenom:
            continue
        if initiale is not None and not (len(m) > 1 and m[-1].startswith(initiale)):
            continue
        cotes.add(bool(interne))
    if len(cotes) == 1:
        return EQUIPE if cotes.pop() else CLIENT
    return AUTRE


def repartir(personnes, candidats, generique, organisations=(), complets=()):
    """Parts (en %) de l'équipe, du client et du non identifié pour une rencontre.

    `personnes` : la liste `speakers` des statistiques de parole (name, share).
    Les parts tiennent dans tous les modes, y compris « estimé aux mots », où les
    minutes, elles, sont sous-estimées : on ne cumule donc que des parts.
    """
    parts = {EQUIPE: 0.0, CLIENT: 0.0, AUTRE: 0.0}
    for p in personnes:
        parts[classer(p.get('name'), candidats, generique, organisations, complets)] += float(p.get('share') or 0.0)
    total = sum(parts.values())
    if total <= 0:
        return None
    return {cote: round(100.0 * v / total, 1) for cote, v in parts.items()}
