{
    "name": "Accueil Symbifox",
    "summary": "Écran d'accueil qui répond « qu'est-ce qui a besoin de moi » plutôt que « quelle app je clique »",
    "description": """
Accueil Symbifox
================

Remplace la grille d'applications par un écran ordonné par **qui est bloqué** :
ce qui m'attend, ce qui attend quelqu'un d'autre, l'argent, le risque. Puis,
sous les bandes, les chiffres : argent, exploitation, sécurité.

Principes
---------
* Une bande sans contenu disparaît. Aucune tuile n'affiche « 0 ».
* Chaque nombre ouvre la liste filtrée correspondante, jamais une statistique morte.
* La bande « En attente d'eux » est la vedette : mandats en attente client,
  signatures envoyées et jamais ouvertes, dépôts sécurisés qui expirent. C'est
  ce qu'aucun ERP ne montre, et c'est là que le temps facturable se perd.
* Les applications restent à un raccourci de distance.

Une seule surface
-----------------
Le module ``bf_dashboard`` a été absorbé ici le 2026-08-30. Il y
avait deux écrans qui répondaient à la même question sur les mêmes données, deux
menus, et une porte d'entrée qui n'était ni l'un ni l'autre.

Ce qui a été gardé mot pour mot, et pourquoi : le modèle ``bf.dashboard``, la
signature de ``get_dashboard_data()`` et le nom de gabarit
``bf_dashboard.Dashboard``. Cinq modules les étendent, dont quatre par un xpath
qui s'ancre sur une expression littérale du gabarit. Un xpath d'extension qui ne
résout plus **ne lève pas** : la tuile du module qui hérite disparaît, sans
trace. ``tests/test_dashboard.py`` fige les deux ancres.

Dépendances
-----------
Aucune dépendance dure sur les modules lus. Chaque signal est sondé à l'exécution,
donc le module s'installe sur un locataire qui a trois modules comme sur un qui
les a tous. ``account`` et ``project`` ne font pas exception depuis l'absorption :
les collecteurs comptables passent par la même garde que les autres.
""",
    # 18.0.2.1.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.3.1.0 : quatre widgets, masqués d'abord (Ma semaine,
    #   Prochains rendez-vous, Pipeline, Raccourcis et notes) et le modèle
    #   bf.home.shortcut. Les notes restent des bf.note.
    # 18.0.3.1.1 : essais seulement. L'essai qui veut que chaque clé du
    #   catalogue soit portée par l'écran reconnaît aussi les widgets qu'un
    #   satellite ajoute (bf_work_hours_home). Rien au code servi.
    # 18.0.3.1.2 : essais seulement. Ceux qui lisent un modèle d'un autre module
    #   (tâches, agenda, Documents, comptabilité) se sautent quand il est absent,
    #   au lieu d'échouer sur une base où bf_home est installé seul.
    # 18.0.3.2.0 : un accueil qui ne propose que ce qu'on peut faire.
    #   Les tâches en attente sortent de « Ce qui m'attend » ; « En attente
    #   d'eux » se limite à l'usager, tait les tâches qui ont déjà une relance
    #   planifiée et date l'attente de l'entrée dans l'état ; la phrase du haut
    #   part du travail de l'usager ; les rencontres écartent la journée entière,
    #   le « disponible » et l'événement sans autre participant ; les
    #   consentements expirés ont leur ligne. Mode sombre (bf_dark_mode).
    # 18.0.3.2.1 : une tâche bloquée par une autre (04) sort aussi de
    #   « Ce qui m'attend ».
    # 18.0.3.2.2 : un compte de 1 se lit au singulier (« Un autre élément
    #   attend », « Une tâche dont l'échéance est passée », « 1 ouverte »...).
    "version": "18.0.3.2.2",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "Other proprietary",
    "application": True,
    "installable": True,
    # Deliberately minimal. Every signal module is probed at runtime instead, so
    # this installs anywhere and each band appears only when its source exists.
    "depends": ["base", "web", "mail"],
    "data": [
        # Two tables, bf.home.layout (each user's arrangement of the screen)
        # and bf.home.shortcut, hence the two security files. bf.home and bf.dashboard are
        # AbstractModels, which have no table and cannot carry an access row. Access is enforced where it
        # belongs instead : every collector reads through the calling user, and
        # its @needs guard asks for the read right before reading, so a user
        # without rights on a model simply gets that band omitted. Raw-SQL and
        # sudo tiles also require a group, since record rules do not reach them
        # (before 18.0.2.0.1 those showed to every internal user, and
        # the others were omitted only after an AccessError in the log).
        "security/ir.model.access.csv",
        "security/bf_home_security.xml",
        "views/home_views.xml",
        "data/bf_home_data.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_home/static/src/scss/home.scss",
            # Avant home.js, qui l'importe. L'ordre n'est pas requis par le
            # transpileur, il est là pour que la lecture du manifeste dise dans
            # quel sens vont les dépendances.
            "bf_home/static/src/js/bf_dashboard.js",
            "bf_home/static/src/js/home.js",
            "bf_home/static/src/xml/bf_dashboard.xml",
            "bf_home/static/src/xml/home.xml",
        ],
    },
}
