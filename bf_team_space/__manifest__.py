{
    "name": "Symbifox — Team Spaces",
    "summary": "Members-only Discuss channels kept up to date for every department "
               "and every project",
    # 18.0.1.1.3: fr_CA.po translates the module's name and summary in Apps
    #   (ir.module.module, identifier base.module_bf_team_space).
    "version": "18.0.1.1.3",
    "category": "Productivity/Discuss",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » est la valeur que le schéma de manifeste d'Odoo offre
    # pour dire BUSL-1.1. C'est le fichier LICENSE qui gouverne.
    "license": "Other proprietary",
    "installable": True,
    "uninstall_hook": "uninstall_hook",
    # La conversation vit dans Discuss d'Odoo ; ce module en tient les canaux
    # d'équipe à partir des départements (hr) et des projets (project).
    "depends": ["mail", "hr", "project"],
    "data": [
        "security/bf_team_space_security.xml",
        "data/ir_cron.xml",
        "views/res_config_settings_views.xml",
        "views/project_project_views.xml",
        "views/discuss_channel_views.xml",
        "views/project_task_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_team_space/static/src/**/*",
        ],
    },
}
