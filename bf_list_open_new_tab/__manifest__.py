{
    "name": "Ouvrir une ligne de liste dans un nouvel onglet",
    # 18.0.1.1.0 : « Mes activités » (la ligne lance action_open_document) ouvre
    #   le document lié dans un nouvel onglet ; liste blanche de méthodes sans effet.
    # 18.0.1.1.1 : icône propre au module.
    "version": "18.0.1.1.1",
    "category": "Productivity",
    "summary": "Ctrl+clic, Cmd+clic ou clic du milieu sur une ligne de liste : "
               "la fiche s'ouvre dans un nouvel onglet",
    "description": """
Dans une vue liste, Odoo 18 ouvre toujours la fiche dans l'onglet courant. La
ligne n'est pas un lien : le **Ctrl+clic** ouvre la fiche au même endroit qu'un
clic simple, et le **clic du milieu** ne fait rien.

Ce module donne à la ligne le geste d'un lien sur le web :

* **Ctrl+clic** (ou **Cmd+clic** sur Mac) ouvre la fiche dans un nouvel onglet ;
* **clic du milieu** (molette) fait de même ;
* l'onglet courant ne bouge pas : la liste, sa recherche, ses filtres et sa
  page restent où ils étaient.

L'adresse ouverte est celle qu'Odoo aurait mise dans la barre en ouvrant la
fiche : même action, même vue de formulaire ; avec plusieurs sociétés, celles
de l'onglet courant suivent.

Dans « Mes activités », où la ligne ouvre le document lié (tâche, contact...),
l'onglet ouvre ce document. Seules les méthodes connues pour seulement lire sont
appelées ainsi (liste blanche).

Le clic simple ne change pas. Le module laisse aussi faire Odoo, sans rien
ouvrir, quand une ligne ne mène pas à une fiche ordinaire :

* les listes modifiables en ligne, et la ligne cochée d'une liste à édition
  multiple (Odoo la passe en édition ; les autres lignes s'ouvrent) ;
* les sous-listes d'une fiche (lignes de commande, etc.) ;
* les listes d'une boîte de dialogue (recherche d'un enregistrement) ;
* les listes intégrées à une action client (tableaux de bord) ;
* les listes dont la ligne lance une méthode (``action=`` sur ``<list>``) hors
  de la liste blanche, ou ne s'ouvre pas (``no_open``) ;
* les actions sans vue formulaire ou sans identifiant ;
* les vues dont le contrôleur donne au clic un autre sens (``openRecord``
  surchargé : Discuss, participants d'un événement, aperçu des courriels ;
  ou ``onCellClicked`` surchargé : liste Applications) ;
* les cases à cocher, les boutons, les liens et la poignée de tri d'une ligne.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["web"],
    "assets": {
        "web.assets_backend": [
            "bf_list_open_new_tab/static/src/list_renderer_patch.js",
            "bf_list_open_new_tab/static/src/list_renderer_patch.xml",
        ],
        "web.assets_unit_tests": [
            "bf_list_open_new_tab/static/tests/list_open_new_tab.test.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
