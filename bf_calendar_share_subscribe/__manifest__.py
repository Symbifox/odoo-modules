{
    "name": "BF Calendar Sharing - Subscribed calendars",
    "summary": "Choose which subscribed outside calendars (Google, Outlook, another "
               "Symbifox) a calendar sharing link shows.",
    # 18.0.1.0.0 : agenda rassemblé. Un consultant actif dans plusieurs
    #   organisations s'abonne à leurs agendas (bf_calendar_subscribe) et les montre
    #   tous dans un seul lien de disponibilités, en cochant ceux qu'il veut. Un
    #   abonnement neuf « montré par défaut » entre de lui-même dans les liens qui
    #   choisissent. Les créneaux importés gardent leur marque anti-boucle.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_calendar_share", "bf_calendar_subscribe"],
    "data": ["views/views.xml"],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": True,
}
