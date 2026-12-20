# -*- coding: utf-8 -*-
{
    "name": "Step-by-Step — Speaking time in Progression",
    "summary": "The share of speaking time of the team and of the client, meeting "
               "after meeting, in the detail of a mandate.",
    # 18.0.1.0.0 : un module PONT entre Progression
    #   (bf_stepbystep_clients) et les rencontres (bf_meeting) : le cœur de
    #   Progression ne dépend pas des rencontres et n'a pas à les exiger.
    #   Une carte au détail d'un mandat, un interrupteur par société.
    #   ⚠️ Exige bf_meeting >= 18.0.3.80.0 (`_bf_speaking_stats`,
    #   `speaking_stats_json`) ; `depends` ne porte pas de plancher de version.
    "version": "18.0.1.0.0",
    "category": "Project",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "Other proprietary",
    "installable": True,
    "application": False,
    "auto_install": False,
    "depends": ["bf_stepbystep_clients", "bf_meeting"],
    "data": [
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_stepbystep_meeting/static/src/xml/stepbystep_speaking.xml",
        ],
    },
}
