{
    "name": "BF Calendars for apps - Colors",
    "summary": "One color per calendar: the color of a calendar for apps paints "
               "its events in Odoo's calendar, in the Calendars panel and in "
               "calendar apps alike.",
    # 18.0.1.0.0: the calendars for apps and their events did not always share
    #   a color: events imported from Nextcloud wore the hex of their former
    #   Nextcloud calendar, the others the event's 0-11 index, and a calendar
    #   created in the app kept index 0 with a chosen hex. Two color settings on
    #   the form did not talk to each other. This bridge makes the hex the only
    #   source: the index follows, and the « by calendar (apps) » rule comes
    #   before the Nextcloud one.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_dav_server", "bf_color"],
    "data": [
        "data/bf_color_rule.xml",
        "views/dav_calendar_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_dav_server_color/static/src/js/attendee_color_patch.js",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    # Pas d'installation automatique : poser_apres_arret.sh refuse un module
    # auto_install en -i ; un pont s'installe à la main là où ses deux moitiés
    # sont voulues ensemble.
    "auto_install": False,
}
