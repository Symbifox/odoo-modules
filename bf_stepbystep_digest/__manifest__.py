{
    "name": "Progression - mandats sans mouvement dans le digest quotidien",
    "summary": "Les mandats qui n'ont pas bougé depuis leur seuil, dans la liste du jour",
    # 18.0.1.0.0 : la section « Mandats sans mouvement ». Chaque mandat
    #   règle son seuil (bf_stepbystep_clients 18.0.2.15.0) ; celui qui l'a
    #   dépassé paraît chaque jour jusqu'à ce qu'il bouge.
    # 18.0.1.0.1 : la case « Inclure les mandats sans mouvement » paraît sur
    #   le modèle de digest (groupe Tâches). Elle n'était sur aucune vue.
    "version": "18.0.1.0.1",
    "category": "Services/Project",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Pont Progression ↔ Digest quotidien
===================================

S'auto-installe quand bf_stepbystep_clients et daily_todo_digest sont tous deux
installés. Ajoute au digest une section « Mandats sans mouvement » : les mandats
en cours qui ont dépassé leur propre seuil de jours sans mouvement, le plus
immobile en premier. La section ne paraît que s'il y en a.
""",
    "depends": [
        "bf_stepbystep_clients",
        "daily_todo_digest",
    ],
    "data": [
        "views/daily_digest_views.xml",
    ],
}
