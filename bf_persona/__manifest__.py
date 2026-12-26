{
    "name": "Persona des contacts",
    "summary": "Ce qu'il faut savoir avant d'écrire à un contact : registre, copies, relation mesurée",
    # 18.0.3.3.1: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.3.3.2: le bandeau du composeur et le motif des cartes du tableau
    #   suivent la langue du lecteur ; ils restaient en français.
    # 18.0.3.3.3: mail_composer_cc_bcc (OCA, AGPL-3) n'est plus une
    #   dépendance : le module n'en étendait rien et se sert du Cc et du
    #   Cci seulement quand ils sont là.
    # 18.0.3.3.4: le texte que reçoit Gen (onglet « Ce que Gen reçoit ») suit
    #   la langue du lecteur ; il était écrit en français pour tous.
    #   Le français reste identique, mot pour mot.
    "version": "18.0.3.3.4",
    "category": "Sales/CRM",
    'website': 'https://symbifox.com',
    "author": "Les services de consultation Blue Fox, Inc.",
    'license': 'Other proprietary',
    "application": False,
    "installable": True,
    "depends": [
        "bf_color",
        "contacts",
        "mail",
        "account",
        "project_knowledge_matrix",
        "bf_onboarding_base",
    ],
    "data": [
        "security/persona_security.xml",
        "security/ir.model.access.csv",
        "data/persona_categories.xml",
        "data/payment_delay_cron.xml",
        "data/persona_stale_cron.xml",
        "data/persona_seed_cron.xml",
        "data/persona_activity_cron.xml",
        "data/persona_degradation_cron.xml",
        "data/bf_onboarding.xml",
        "views/contact_persona_category_views.xml",
        "views/contact_cc_rule_views.xml",
        "views/contact_persona_kpi_views.xml",
        "views/contact_persona_views.xml",
        "views/contact_persona_dashboard_views.xml",
        "views/mail_compose_message_views.xml",
        "views/res_partner_views.xml",
        "views/menu_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_persona/static/src/js/persona_chat_launcher.js",
        ],
    },
}
