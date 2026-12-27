{
    "name": "Media Player - Nextcloud Files",
    "summary": "Listen in the background to audio files from the Nextcloud panel.",
    # 18.0.1.0.0 : Un bouton « Écouter en
    #   arrière-plan » sur chaque fichier audio ou vidéo du panneau Nextcloud ;
    #   le lecteur lit par l'aperçu du panneau, sous la connexion Nextcloud de
    #   la personne (bf_nextcloud_browser 18.0.4.4.6 relaie par plages).
    # 18.0.1.1.0 : la source « nextcloud » des
    #   références de pistes, résolue par les gardes mêmes de l'aperçu.
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_media_player", "bf_nextcloud_browser"],
    "assets": {
        "web.assets_backend": [
            "bf_media_player_nextcloud/static/src/panneau.js",
            "bf_media_player_nextcloud/static/src/panneau.xml",
        ],
        "web.assets_unit_tests": [
            "bf_media_player_nextcloud/static/tests/panneau.test.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": True,
}
