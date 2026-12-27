# -*- coding: utf-8 -*-
{
    "name": "Planification relative",
    "version": "18.0.1.0.6",
    "category": "Services/Project",
    "summary": "Une échéance qui se calcule depuis une autre tâche, et un réseau "
               "de dépendances qui dit enfin quand il est impossible",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": False,
    "depends": ["project", "resource"],
    "description": """
Planification relative
======================

Odoo Communauté sait poser une dépendance entre deux tâches. Il en tire trois
choses : le successeur passe en « En attente », un cycle est refusé, et la copie
d'un projet remappe les liens. Aucune ne touche aux dates. L'échéance reste une
valeur tapée à la main, et quand la première tâche glisse, rien ne suit.

Ce module ajoute la règle à côté de l'échéance, jamais à sa place.

**Une échéance qui se calcule**
Chaque tâche porte un mode de planification. En « manuelle », rien ne la
touche, et c'est le défaut. En « calculée », son échéance se pose à partir de
l'échéance du prédécesseur le plus tard, du début planifié du prédécesseur le
plus tôt, de la sous-tâche la plus tardive, de la tâche parente, du jalon ou
du début du projet, décalée d'un nombre de jours ouvrables, de jours civils,
de semaines ou de mois.

**Un projet cloné qui se date en un geste**
Un gabarit de mandat porte son réseau de dépendances et aucune date. Poser
l'ancrage et appuyer sur « Planifier le réseau » date la chaîne entière depuis
sa racine. L'assistant montre d'abord chaque ligne, ancienne date et nouvelle,
et n'écrit que sur un second geste.

**Un réseau qui dit quand il est impossible**
Chaque tâche porte sa marge : le nombre de jours entre son échéance et la plus
tardive de celles dont elle dépend. Une marge négative est une promesse
impossible, et elle se filtre, se regroupe et se compte. Le relevé de tension
d'un projet ajoute les sous-tâches dues après leur parent, les tâches du réseau
sans échéance, la chaîne la plus tendue, et le chemin critique quand les débuts
planifiés existent.

**Ce qu'il ne fait pas, et le dit**
Pas de nivellement de ressources, pas d'ordonnancement automatique global, pas
de types de tâches ni de pilotage par l'effort, pas de lignes de base. Le
chemin critique au sens de Microsoft Project exige une durée sur chaque tâche :
sans début planifié, le relevé écrit pourquoi il ne peut pas le calculer plutôt
que d'inventer une réponse.
""",
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/bf_task_schedule_cron.xml",
        "views/project_task_views.xml",
        "views/project_project_views.xml",
        "views/bf_schedule_wizard_views.xml",
        "views/bf_task_schedule_menus.xml",
    ],
    "images": ["static/description/icon.png"],
}
