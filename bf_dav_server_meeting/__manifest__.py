{
    "name": "BF Calendars for apps - Meetings",
    "summary": "Each calendar for apps says whether its events ask for an agenda "
               "and minutes. Personal and birthday calendars never do.",
    # 18.0.1.0.0: some calendars never need an agenda or minutes (a personal
    #   calendar, birthdays). The exemption only lived on the event and on the
    #   tag (bf_meeting): a few events were exempted by hand out of thousands.
    #   A bridge, because bf_dav_server does not depend on bf_meeting.
    "version": "18.0.1.0.1",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_dav_server", "bf_meeting"],
    "data": [
        "views/dav_calendar_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    # Pas d'installation automatique : poser_apres_arret.sh refuse un module
    # auto_install en -i ; un pont s'installe à la main là où ses deux moitiés
    # sont voulues ensemble.
    "auto_install": False,
}
