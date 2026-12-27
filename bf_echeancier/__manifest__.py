# -*- coding: utf-8 -*-
{
    "name": "Échéancier",
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "summary": "Ce qui s'en vient : les routines et la maintenance des semaines "
               "à venir, sur un seul axe",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    # Pas une application : l'écran vit dans le menu Projet (et sous
    # Hébergement > Maintenance par bf_echeancier_hosting), pas dans sa tuile.
    "application": False,
    "installable": True,
    "auto_install": False,
    # La maintenance d'hébergement est LUE si elle est là, et jamais exigée :
    # un locataire sans hosting_management a quand même ses routines.
    "depends": ["project", "bf_home"],
    "description": """
Échéancier
==========

Deux mondes portent des routines, et aucun ne montre le mois qui vient.

* Une maintenance d'hébergement ne connaît que sa **prochaine** échéance : une
  vérification hebdomadaire figure une seule fois dans toutes les listes.
* Une tâche récurrente n'existe qu'en **une** occurrence : Odoo crée la
  suivante quand celle-ci est fermée.

Sur une instance réelle, une centaine de planifications et une cinquantaine
de routines, et aucun écran ne pouvait dire combien tomberaient la semaine
prochaine : les échéances s'empilaient dans une semaine et manquaient dans une
autre sans que personne le voie venir.

Ce que fait le module
---------------------
Un écran, **Ce qui s'en vient**, qui projette les deux mondes sur 4, 8 ou 12
semaines, semaine par semaine et jour par jour, avec la charge de chaque
semaine. Filtres : travail ou perso, hébergement ou routines, seulement les
miennes. Le retard a sa propre section, en tête.

L'écran s'ouvre depuis **Projet > Échéancier**, et depuis **Hébergement >
Maintenance > Échéancier** quand l'hébergement est installé
(``bf_echeancier_hosting``). L'accueil Symbifox reçoit une bande de plus, en
dernier : le nombre d'échéances des sept prochains jours et la semaine la plus
chargée.

Travail ou perso
----------------
Une routine est personnelle quand elle n'a **pas de projet**, ou quand son
projet porte la case **Projet personnel** (onglet Paramètres du projet). Le
nom du projet ne décide rien.

⚠️ Ce que le module ne fait pas
-------------------------------
Il n'écrit rien. Une occurrence « prévue » n'existe pas en base : elle naîtra
quand la précédente sera faite, et l'ouvrir mène à la fiche qui la portera.
Il ne déplace pas une échéance pour lisser la charge : il la montre.

Les deux mondes ne recalculent pas pareil, et la projection suit chacun : une
maintenance repart du jour où elle est **faite**, une tâche récurrente repart
de son **échéance**.
""",
    "data": [
        "views/bf_echeancier_views.xml",
        "views/project_project_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_echeancier/static/src/js/echeancier.js",
            "bf_echeancier/static/src/xml/echeancier.xml",
            "bf_echeancier/static/src/scss/echeancier.scss",
            "bf_echeancier/static/src/js/home_patch.js",
        ],
    },
}
