{
    "name": "Noticeboard: Discuss Announcements",
    "summary": "A noticeboard post is announced in the Discuss channel of its audience",
    # 18.0.1.0.1: fr_CA.po translates the module's name and summary in Apps
    #   (ir.module.module, identifier base.module_bf_babillard_discuss).
    "version": "18.0.1.0.1",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » = BUSL-1.1 ; le fichier LICENSE gouverne.
    "license": "Other proprietary",
    "depends": ["bf_babillard"],
    "auto_install": True,
    "installable": True,
    "data": [
        "data/ir_config_parameter.xml",
        "views/res_config_settings_views.xml",
    ],
    "description": """
Noticeboard to Discuss bridge
=============================

When a post reaches the feed, a short message (type, title, link, and
"must read" when it applies) appears in a Discuss channel: #general by default,
or the channel chosen in the settings; and, when `bf_team_space` is installed,
the team channel of each targeted department.

A channel is used only if EVERYONE who can read it belongs to the post's
audience, and if it has no guest. A post reserved for one department therefore
never leaks into #general, nor from one company to another. When no channel
fits, nothing is announced: the noticeboard and its read notice remain the way.
""",
}
