{
    "name": "Fox Quest : tickets d'assistance",
    "summary": "XP, badges et défi du jour Fox Quest pour les tickets résolus du helpdesk",
    # 18.0.1.0.0: split out of bf_gamification 18.0.3.3.0. Fox Quest used to extend
    #   helpdesk.ticket from helpdesk_mgmt (OCA, AGPL-3): what extends it lives here, under
    #   AGPL-3, and the core no longer depends on the helpdesk. XP for a resolved ticket, the
    #   "Ticket resolu" rule, the Depanneur, Depanneur Aguerri and Renard Serviable badges,
    #   the "Resolve a ticket" challenge and the ticket backfill. The XML ids move over with
    #   the core's pre-migration: nothing is recreated, nothing is lost. Rule, badges and
    #   challenge are loaded by the post_init_hook in update mode (an `-i` would load a
    #   `data` key in init mode and rewrite `noupdate` records a migrated database already
    #   has). The pre_init_hook takes over ids still held by the core; the uninstall_hook
    #   hands them back, so uninstalling removes neither the badges people earned nor
    #   their challenge lines.
    #   Data is loaded at INSTALL only: a later version that adds or changes data ships a
    #   migration that calls `_load_bridge_data`.
    "version": "18.0.1.0.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "application": False,
    "installable": True,
    "auto_install": True,
    "pre_init_hook": "_pre_init_take_over",
    "post_init_hook": "_post_init_backfill",
    "uninstall_hook": "_uninstall_give_back",
    "depends": [
        "bf_gamification",
        "helpdesk_mgmt",
    ],
    # No `data` key: see DATA_FILES and _load_bridge_data in __init__.py.
}
