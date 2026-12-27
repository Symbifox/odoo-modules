# Copyright 2026 Les Services de consultation Blue Fox Inc.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Calendar Secondary Timezone Gutter",
    "summary": "Show a second timezone stacked under the primary time in the calendar gutter",
    "version": "18.0.1.3.0",
    "category": "Productivity/Calendar",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "depends": ["web"],
    "data": [
        "views/res_users_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "web_calendar_secondary_timezone/static/src/calendar_secondary_timezone.js",
            "web_calendar_secondary_timezone/static/src/calendar_secondary_timezone.scss",
        ],
    },
    "installable": True,
    "application": False,
}
