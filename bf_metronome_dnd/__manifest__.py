{
    "name": "Metronome - Do Not Disturb",
    "summary": "Silences on-screen notices during a focus Pomodoro and, if the "
               "person wants it, during their Focus blocks (Metronome and "
               "Email Management together).",
    # 18.0.1.0.0: first version. A bridge rather than a dependency, so the
    #   Metronome does not pull the mailbox into a database that lacks it. The
    #   "do not disturb" mode of bf_email_management gets a fourth way in,
    #   "focus", computed like the three others and under the same instance switch.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_metronome", "bf_email_management"],
    "data": [
        "views/res_users_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "auto_install": True,
}
