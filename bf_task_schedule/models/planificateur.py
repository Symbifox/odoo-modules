# -*- coding: utf-8 -*-
"""Le moteur, sans base de données.

Tout le calcul de dates vit ici, en fonctions pures, pour deux raisons. La
première est qu'une règle d'échéance se prouve mieux sur des dates nues que sur
des enregistrements. La seconde est qu'une propagation qui se trompe écrit dans
la vraie base : mieux vaut que la partie qui décide soit éprouvable sans elle.

⚠️ Deux pièges sont réglés ici, et pas ailleurs :

* **L'heure locale survit au décalage.** `date_deadline` est un `Datetime` en UTC
  que `bf_time_of_day` décore d'une heure de la journée. Décaler « de 3 jours »
  en ajoutant 72 heures fait glisser l'échéance d'une heure à chaque changement
  d'heure. On décale donc la DATE dans le fuseau de la personne, puis on
  réapplique l'heure locale d'origine.
* **Un calendrier sans jour ouvrable ne boucle pas.** La marche en jours
  ouvrables est bornée et lève `PlanificationImpossible` plutôt que de rendre une
  date dix ans plus loin.
"""
from datetime import datetime, timedelta

import pytz
from dateutil.relativedelta import relativedelta

# Borne dure de la marche en jours ouvrables. Dix ans de jours civils : au-delà,
# c'est que le calendrier ne contient aucun jour travaillé.
JOURS_GARDE = 3650

UNITES = ("days", "work_days", "weeks", "months")


class PlanificationImpossible(Exception):
    """Levée quand une règle ne peut pas rendre de date. Porte son motif."""


def est_ouvrable(calendrier, jour):
    """Vrai si `jour` (une date) est travaillé.

    Sans calendrier, on retombe sur la semaine de cinq jours. ⚠️ `_works_on_date`
    d'Odoo lit les PRÉSENCES du calendrier, pas ses congés : un jour férié
    déclaré en congé global reste « ouvrable » pour cette fonction, et c'est dit
    dans l'aide du champ d'unité.
    """
    if calendrier:
        return calendrier._works_on_date(jour)
    return jour.weekday() < 5


def _marcher_ouvrables(depart, offset, calendrier):
    """Avance (ou recule) de `offset` jours OUVRABLES depuis un datetime local."""
    if not offset:
        return depart
    pas = 1 if offset > 0 else -1
    restant = abs(offset)
    courant = depart
    garde = 0
    while restant and garde < JOURS_GARDE:
        courant += timedelta(days=pas)
        garde += 1
        if est_ouvrable(calendrier, courant.date()):
            restant -= 1
    if restant:
        raise PlanificationImpossible(
            "le calendrier de travail ne contient aucun jour ouvrable")
    return courant


def decaler(base, offset, unite, tz, calendrier=None):
    """Décale un `datetime` naïf UTC et rend un `datetime` naïf UTC.

    `tz` est le fuseau dans lequel la personne lit l'échéance. C'est lui qui
    définit ce qu'est « un jour », pas UTC.
    """
    if base is None:
        raise PlanificationImpossible("aucune date de départ")
    if unite not in UNITES:
        raise PlanificationImpossible("unité inconnue : %s" % (unite,))
    local = pytz.utc.localize(base).astimezone(tz)
    if unite == "days":
        cible = local + relativedelta(days=offset)
    elif unite == "weeks":
        cible = local + relativedelta(weeks=offset)
    elif unite == "months":
        cible = local + relativedelta(months=offset)
    else:
        cible = _marcher_ouvrables(local, offset, calendrier)
    # L'heure locale du départ est réappliquée sur la date atteinte.
    naif = datetime.combine(cible.date(), local.time())
    return tz.localize(naif).astimezone(pytz.utc).replace(tzinfo=None)


def ordonner(noeuds, aretes):
    """Tri topologique. Rend (ordre, bloques).

    `noeuds` est un ensemble d'identifiants, `aretes` une liste de couples
    (amont, aval). Ce qui reste pris dans un cycle sort dans `bloques` au lieu
    de faire tourner le moteur en rond : Odoo garde déjà `depend_on_ids` contre
    les cycles, mais la hiérarchie et les dépendances mêlées peuvent en fabriquer
    un que personne ne garde.
    """
    suivants = {n: [] for n in noeuds}
    degre = {n: 0 for n in noeuds}
    for amont, aval in aretes:
        if amont not in noeuds or aval not in noeuds:
            continue
        suivants[amont].append(aval)
        degre[aval] += 1
    file = [n for n in noeuds if not degre[n]]
    ordre = []
    while file:
        n = file.pop(0)
        ordre.append(n)
        for suivant in suivants[n]:
            degre[suivant] -= 1
            if not degre[suivant]:
                file.append(suivant)
    bloques = [n for n in noeuds if n not in set(ordre)]
    return ordre, bloques


def marge(amont, aval):
    """Marge libre en jours entre deux échéances naïves. None si non mesurable."""
    if not amont or not aval:
        return None
    return (aval - amont).days


def chemin_le_plus_tendu(noeuds, aretes, echeances):
    """Rend (chaine, marge_minimale) de la chaîne la plus tendue du réseau.

    La tension d'une chaîne est la plus petite marge de ses arêtes. On cherche la
    chaîne dont cette plus petite marge est la plus basse, et à tension égale on
    garde la plus longue : c'est celle qui casse en premier et qui casse le plus.

    ⛔ Ce n'est PAS le chemin critique au sens de Microsoft Project, qui se
    calcule sur des durées et rend une marge totale. Voir `chemin_critique`.
    """
    ordre, _bloques = ordonner(noeuds, aretes)
    amonts = {n: [] for n in noeuds}
    for amont, aval in aretes:
        if amont in noeuds and aval in noeuds:
            amonts[aval].append(amont)
    # tension[n] = (plus petite marge vue sur le chemin, longueur, prédécesseur)
    tension = {n: (None, 1, None) for n in noeuds}
    for n in ordre:
        for amont in amonts[n]:
            m = marge(echeances.get(amont), echeances.get(n))
            if m is None:
                continue
            base_min, base_len, _ = tension[amont]
            candidat_min = m if base_min is None else min(base_min, m)
            candidat_len = base_len + 1
            actuel_min, actuel_len, _ = tension[n]
            meilleur = (actuel_min is None
                        or candidat_min < actuel_min
                        or (candidat_min == actuel_min and candidat_len > actuel_len))
            if meilleur:
                tension[n] = (candidat_min, candidat_len, amont)
    mesurables = [n for n in noeuds if tension[n][0] is not None]
    if not mesurables:
        return [], None
    fin = min(mesurables, key=lambda n: (tension[n][0], -tension[n][1]))
    chaine = [fin]
    while tension[chaine[-1]][2] is not None:
        chaine.append(tension[chaine[-1]][2])
    chaine.reverse()
    return chaine, tension[fin][0]


def chemin_critique(noeuds, aretes, debuts, fins):
    """Chemin critique au sens de Project : passe avant, passe arrière, marge nulle.

    Rend (chaine, motif_si_incalculable). Exige un DÉBUT et une FIN sur chaque
    tâche du réseau : c'est la condition que nos bases ne remplissent pas encore
    (22 débuts planifiés sur 8 314 tâches chez Blue Fox le 2026-09-21), et le
    motif le dit au lieu de rendre une réponse inventée.
    """
    if not noeuds:
        # 🔴 1.0.1 : `max()` sur un réseau vide levait ValueError, et le relevé
        # de tout projet SANS dépendance tombait en erreur dès que le début
        # planifié existe (BF, avec bf_gantt). Trouvé en écrivant les témoins
        # de la 1.0.2.
        return [], "aucune tâche n'est en réseau"
    manquants = [n for n in noeuds if not debuts.get(n) or not fins.get(n)]
    if manquants:
        return [], ("%d tâche(s) sur %d n'ont pas de début planifié : "
                    "le chemin critique n'est pas calculable"
                    % (len(manquants), len(noeuds)))
    ordre, bloques = ordonner(noeuds, aretes)
    if bloques:
        return [], "le réseau contient un cycle"
    amonts = {n: [] for n in noeuds}
    for amont, aval in aretes:
        if amont in noeuds and aval in noeuds:
            amonts[aval].append(amont)
    # Passe avant : au plus tôt.
    tot_debut, tot_fin = {}, {}
    for n in ordre:
        duree = fins[n] - debuts[n]
        base = max([tot_fin[a] for a in amonts[n]], default=debuts[n])
        tot_debut[n] = base
        tot_fin[n] = base + duree
    projet_fin = max(tot_fin.values())
    # Passe arrière : au plus tard.
    avals = {n: [] for n in noeuds}
    for amont, aval in aretes:
        if amont in noeuds and aval in noeuds:
            avals[amont].append(aval)
    tard_fin, tard_debut = {}, {}
    for n in reversed(ordre):
        duree = fins[n] - debuts[n]
        base = min([tard_debut[s] for s in avals[n]], default=projet_fin)
        tard_fin[n] = base
        tard_debut[n] = base - duree
    critiques = [n for n in ordre if tard_debut[n] - tot_debut[n] <= timedelta(0)]
    return critiques, None
