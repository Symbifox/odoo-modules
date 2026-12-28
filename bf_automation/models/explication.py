# -*- coding: utf-8 -*-
"""Nommer la feuille de domaine qui a écarté un enregistrement.

Odoo ne sait répondre que « oui » ou « non » : `filtered_domain` rend les
enregistrements retenus, jamais la raison du rejet. Or c'est exactement la
question que se pose la personne qui a écrit la règle : « pourquoi ma tâche
n'a-t-elle pas déclenché ? ».

La réponse s'obtient en réévaluant le domaine feuille par feuille et en
signalant la première qui exclut l'enregistrement. Deux cas se présentent :

* **Domaine en ET pur** (aucun opérateur, ou uniquement des « & ») : la
  première feuille fausse est LA raison, sans ambiguïté. C'est l'écrasante
  majorité des cas réels, et c'est la totalité des domaines qu'Odoo génère
  lui-même pour les déclencheurs `on_stage_set` et consorts, qui valent
  littéralement `[(champ, '=', valeur)]`.

* **Domaine avec « | » ou « ! »** : aucune feuille n'est « la » raison, parce
  que le rejet vient de la combinaison. On ne devine pas : on rend l'état
  vrai/faux de chaque feuille et on laisse le lecteur juger. Se dégrader
  proprement vaut mieux que désigner un coupable au hasard.

Ce fichier ne connaît rien d'Odoo au-delà de la forme d'un domaine : les
fonctions d'analyse sont des fonctions pures, testables sans serveur.
"""

OPERATEURS = ("&", "|", "!")


def analyser(domaine):
    """Découpe un domaine en feuilles et dit s'il est en ET pur.

    :param domaine: une liste de domaine Odoo, éventuellement vide ou None.
    :return: ``(feuilles, et_pur)`` où ``feuilles`` est la liste des triplets
        et ``et_pur`` un booléen.

    Un domaine sans aucun opérateur est un ET implicite. Un domaine qui ne
    porte que des « & » est un ET explicite : les deux se traitent pareil.
    Dès qu'un « | » ou un « ! » apparaît, l'enchaînement n'est plus une
    conjonction et la notion de « première feuille fautive » perd son sens.
    """
    if not domaine:
        return [], True
    feuilles = []
    et_pur = True
    for element in domaine:
        if isinstance(element, str):
            if element != "&":
                et_pur = False
            continue
        if not isinstance(element, (list, tuple)) or len(element) != 3:
            # forme inattendue : on ne prétend pas savoir la lire
            et_pur = False
            continue
        feuilles.append(tuple(element))
    return feuilles, et_pur


def premiere_fautive(domaine, enregistrement):
    """Rend la première feuille qui exclut ``enregistrement``, ou ``None``.

    ``enregistrement`` est un recordset d'exactement un élément. On ne rend
    quelque chose que pour un domaine en ET pur : ailleurs, voir `etat_feuilles`.
    """
    feuilles, et_pur = analyser(domaine)
    if not et_pur:
        return None
    for feuille in feuilles:
        if not enregistrement.filtered_domain([list(feuille)]):
            return feuille
    return None


def etat_feuilles(domaine, enregistrement):
    """Rend ``[(feuille, satisfaite), ...]`` pour un domaine quelconque.

    Utilisé quand le domaine n'est pas en ET pur : on ne désigne personne,
    on montre l'état de chaque condition et le lecteur reconstitue.
    """
    feuilles, _et_pur = analyser(domaine)
    return [
        (feuille, bool(enregistrement.filtered_domain([list(feuille)])))
        for feuille in feuilles
    ]
