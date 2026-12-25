{
    "name": "Symbifox — Page de départ des applications",
    # 18.0.1.0.0: each app can open on another menu than its first one, in a
    #   chosen view type. A default per company, each user's choice on top.
    # 18.0.1.0.1: the gear menu also offers the choice on a page opened by a
    #   menu whose action is a server action (Project's "My Tasks").
    "version": "18.0.1.0.1",
    "summary": (
        "Choose the page each app opens on: a default per company, "
        "and each user's own choice on top"
    ),
    "category": "Tools",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["web"],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_startpage_security.xml",
        "views/bf_startpage_views.xml",
        "views/res_users_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_startpage/static/src/menu_service_patch.js",
            "bf_startpage/static/src/startpage_cog_item.js",
            "bf_startpage/static/src/startpage_cog_item.xml",
        ],
    },
    "installable": True,
    "application": False,
}
