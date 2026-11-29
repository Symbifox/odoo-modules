{
    "name": "Helpdesk — Doublons, fusion et incidents",
    "summary": "Fusion complète des billets (feuilles de temps, pièces jointes, abonnés, notes internes), suggestion de doublons à la création, incidents parents avec réponse groupée",
    # 18.0.1.3.3: l'adresse d'un billet ne rapproche que des billets de la
    #   même adresse (`_` et `%` ne sont plus des jokers).
    # 18.0.1.3.4: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    "version": "18.0.1.3.4",
    "category": "After-Sales",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "depends": ["bf_helpdesk", "helpdesk_mgmt_merge", "helpdesk_ticket_related"],
    "data": [
        "security/ir.model.access.csv",
        "security/helpdesk_merge_security.xml",
        "views/helpdesk_ticket_views.xml",
    ],
    "installable": True,
    "auto_install": False,
}
