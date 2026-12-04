# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
{
    "name": "Symbifox Booking Core",
    # 18.0.2.0.0 : première version. Cœur de réservation de
    #   ressources écrit pour remplacer `resource_booking` (OCA, AGPL-3) sous la
    #   famille `bf_appointment`. Mêmes modèles, mêmes tables et mêmes
    #   identifiants de données que le module remplacé, pour que la bascule soit
    #   un renommage. Version au-dessus de 18.0.1.0.2 : la migration du cœur
    #   tourne sur une base qui portait l'ancien module.
    "version": "18.0.2.0.0",
    "category": "Productivity",
    "summary": "Réservation de ressources combinées, avec agenda et portail",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["calendar", "mail", "portal", "resource", "web_calendar_slot_duration"],
    "data": [
        "security/bf_booking_security.xml",
        "security/ir.model.access.csv",
        "data/bf_booking_data.xml",
        "views/resource_booking_views.xml",
        "views/resource_booking_type_views.xml",
        "views/mail_activity_views.xml",
        "views/portal_templates.xml",
        "views/menus.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "bf_booking/static/src/js/portal_counters.js",
        ],
    },
    "installable": True,
    "application": True,
}
