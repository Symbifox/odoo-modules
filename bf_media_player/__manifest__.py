{
    "name": "Media Player",
    "summary": "A small player in the top bar: queue audio files and keep "
               "listening while you move around Odoo.",
    # 18.0.1.0.0 : (lecteur interne des employés),
    #   arbitré le 2026-12-03 (gains A et B). Une file d'écoute dans la barre
    #   système, qui continue de jouer d'un écran à l'autre du client web, et
    #   un bouton « Écouter en arrière-plan » dans le visionneur de fichiers.
    #   Le lecteur ne fournit aucun média : il joue les fichiers que la
    #   personne peut déjà ouvrir dans Odoo, sous ses propres droits.
    # 18.0.1.1.0 : étape 2 (2026-12-04) : la RÉFÉRENCE de
    #   piste. Une piste porte sa source (`{"source": "piece", "id": …}`) ; la
    #   route /bf_media_player/resoudre la rend jouable pour qui la demande,
    #   sous ses droits. Base du partage, des listes, de la radio et des balados.
    # 18.0.1.2.0 : étape 3 (2026-12-04) : le PARTAGE. « Copier le lien »
    #   sur chaque piste de la file ; /bf_media_player/ecouter met la piste dans
    #   la file de qui clique, résolue sous SES droits.
    # 18.0.1.3.0 : étape 4 (2026-12-05) : LISTES d'écoute et RADIO
    #   d'équipe. Une liste garde des références, partagée à des personnes, des
    #   groupes ou la société ; chacun n'entend que ce qu'il peut ouvrir. Une
    #   radio : chacun propose (plafond) et vote, le propriétaire anime.
    # 18.0.1.4.0 : étape 5 (2026-12-05) : BALADOS internes. Épisodes
    #   téléversés, audience, reprise sur tout poste (position gardée au serveur,
    #   lisible de la personne seule, effaçable) ; le responsable ne voit qui a
    #   terminé qu'avec le consentement de chacun (Loi 25). Menu racine : « Écoute ».
    "version": "18.0.1.4.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["web"],
    "data": [
        "security/ir.model.access.csv",
        "security/media_playlist_rules.xml",
        "security/media_podcast_rules.xml",
        "views/media_playlist_views.xml",
        "views/media_podcast_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_media_player/static/src/file_ecoute.js",
            "bf_media_player/static/src/partage.js",
            "bf_media_player/static/src/listes.js",
            "bf_media_player/static/src/lecteur_service.js",
            "bf_media_player/static/src/lecteur_systray.js",
            "bf_media_player/static/src/lecteur_systray.xml",
            "bf_media_player/static/src/lecteur_systray.scss",
            "bf_media_player/static/src/visionneur.js",
            "bf_media_player/static/src/visionneur.xml",
        ],
        "web.assets_unit_tests": [
            "bf_media_player/static/tests/lecteur.test.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
