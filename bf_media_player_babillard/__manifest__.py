{
    "name": "Media Player - Noticeboard",
    "summary": "Share a track on the noticeboard: a Music post with a Listen "
               "button, played by each reader under their own rights.",
    # 18.0.1.0.0 : Une publication
    #   « Musique » porte la RÉFÉRENCE d'une piste (bf_media_player) ; la carte
    #   offre « Écouter », résolu pour qui lit. La rédaction publie depuis la
    #   file d'écoute. Une piste fermée à quelqu'un ne s'ouvre pas : la carte le dit.
    # 18.0.1.1.0 : un nouvel épisode de balado se publie au
    #   babillard, en carte « Musique », pour l'audience du balado.
    # 18.0.1.1.1 : la carte d'un épisode n'est publiée que si l'hôte du balado est
    #   de la rédaction du babillard (sinon brouillon) ; une piste donnée par le
    #   contexte (default_piste_ref) passe par la même vérification.
    # 18.0.1.1.2 : les cartes déjà posées suivent l'audience du balado quand on la
    #   restreint (groupes : leurs groupes ; personnes seulement : brouillon).
    "version": "18.0.1.1.2",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "Other proprietary",
    "depends": ["bf_media_player", "bf_babillard"],
    "data": [
        "views/babillard_post_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_media_player_babillard/static/src/piste_widget.js",
            "bf_media_player_babillard/static/src/piste_widget.xml",
            "bf_media_player_babillard/static/src/systray.js",
            "bf_media_player_babillard/static/src/systray.xml",
            "bf_media_player_babillard/static/src/babillard.scss",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": True,
}
