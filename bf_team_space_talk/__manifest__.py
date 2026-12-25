{
    "name": "Symbifox — Team Spaces: Talk Call",
    "summary": "Team call button in a team channel: a fresh Nextcloud Talk room, "
               "its link posted in the channel",
    "version": "18.0.1.0.0",
    "category": "Productivity/Discuss",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » est la valeur que le schéma de manifeste d'Odoo offre
    # pour dire BUSL-1.1. C'est le fichier LICENSE qui gouverne.
    "license": "Other proprietary",
    "depends": ["bf_team_space", "bf_calendar_nc_talk"],
    "auto_install": True,
    "installable": True,
    "assets": {
        "web.assets_backend": [
            "bf_team_space_talk/static/src/**/*",
        ],
    },
}
