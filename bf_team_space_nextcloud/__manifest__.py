{
    "name": "Symbifox — Team Spaces: Nextcloud Folder",
    "summary": "Team folder button in a team channel: the project's Nextcloud folder, "
               "or the one set on the department, opened in the file panel",
    # 18.0.1.0.1: fr_CA.po translates the module's name and summary in Apps
    #   (ir.module.module, identifier base.module_bf_team_space_nextcloud).
    "version": "18.0.1.0.1",
    "category": "Productivity/Discuss",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » est la valeur que le schéma de manifeste d'Odoo offre
    # pour dire BUSL-1.1. C'est le fichier LICENSE qui gouverne.
    "license": "Other proprietary",
    "depends": ["bf_team_space", "bf_nextcloud_browser", "hr"],
    "auto_install": True,
    "installable": True,
    "data": [
        "views/hr_department_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_team_space_nextcloud/static/src/**/*",
        ],
    },
}
