{
    "name": "Media Player - Jellyfin Library",
    "summary": "Let employees browse the organization's Jellyfin music library and "
               "listen to it in the background, without ever seeing the API key.",
    # 18.0.1.0.0 : Une médiathèque (recherche,
    #   albums, pistes) qui verse dans la file de bf_media_player. Le serveur est
    #   ouvert aux employés un par un, éventuellement borné à UNE bibliothèque ;
    #   chaque adresse de piste est signée pour l'usager, le serveur et la
    #   bibliothèque, et relayée par plages bornées (bf_jellyfin).
    # 18.0.1.1.0 : la page d'un artiste
    #   (pistes et albums, signée comme un album, bornée à la bibliothèque),
    #   « Plus d'albums » au-delà de 24, « Mélanger » un album ou un artiste, et
    #   « Mélanger la bibliothèque » (100 pistes tirées au hasard par Jellyfin).
    # 18.0.1.2.0 : la source « jellyfin » des
    #   références de pistes ; chaque piste porte la sienne, résolue pour qui
    #   écoute (serveur ouvert, bibliothèque vérifiée par le chemin, signature).
    "version": "18.0.1.2.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_media_player", "bf_jellyfin"],
    "data": [
        "views/jellyfin_server_views.xml",
        "views/mediatheque_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_media_player_jellyfin/static/src/mediatheque.js",
            "bf_media_player_jellyfin/static/src/mediatheque.xml",
            "bf_media_player_jellyfin/static/src/mediatheque.scss",
        ],
        "web.assets_unit_tests": [
            "bf_media_player_jellyfin/static/tests/mediatheque.test.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
