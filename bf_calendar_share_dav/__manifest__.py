{
    "name": "BF Calendar Sharing - Odoo calendars",
    "summary": "Choose which of your Odoo calendars a calendar sharing link shows.",
    # 18.0.1.0.0 : agenda rassemblé. Les agendas d'Odoo
    #   (bf.dav.calendar, ceux de Thunderbird, Apple et DAVx5) deviennent des cases
    #   du lien de partage ; un agenda « montré par défaut » entre de lui-même dans
    #   les liens qui choisissent. Une colle, pour que bf_calendar_share reste
    #   sans serveur DAV. À l'installation, chaque lien garde ce qu'il
    #   montrait : celui qui montrait les rencontres hors de tout agenda reçoit
    #   tous les agendas Odoo de son propriétaire, les autres n'en reçoivent aucun.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["bf_calendar_share", "bf_dav_server"],
    "data": ["views/views.xml"],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": True,
}
