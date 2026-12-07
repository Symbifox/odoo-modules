{
    "name": "Helpdesk — Section du digest quotidien",
    "summary": "Adds an « Assistance » section to the daily digest: the reader's open tickets and their daily helpdesk notifications",
    # 18.0.1.0.4: la recherche « un briefing couvre-t-il cette personne ? »
    #   lit `recipient_user_ids` (destinataires nommés ET membres des
    #   groupes visés), ajouté par daily_todo_digest 18.0.3.0.0.
    "version": "18.0.1.0.5",
    "category": "Productivity",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_helpdesk", "daily_todo_digest"],
    "data": [
        "views/daily_digest_views.xml",
    ],
    "installable": True,
    "auto_install": True,
}
