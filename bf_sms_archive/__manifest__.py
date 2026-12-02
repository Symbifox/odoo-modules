{
    "name": "SMS & Calls",
    "summary": "Messagerie SMS/MMS live via VOIP.ms + archivage de SMS et journaux d'appels Android",
    # 18.0.5.26.0 : le contenu d'un SMS archivé
    #   ne se réécrit plus hors superutilisateur (un co-usager de la ligne
    #   partagée réécrivait le corps) ; une pièce MMS ne s'ajoute qu'à ses
    #   propres messages et ne se modifie plus ; l'endpoint de poussée ne se
    #   reprend au nom d'un autre usager qu'avec les clés du même abonnement, et
    #   un abonnement désactivé se réactive ; l'empreinte de dédoublonnage vaut
    #   par fil (UNIQUE(thread_id, message_hash)) : le même SMS reçu par deux
    #   personnes n'est plus avalé chez la deuxième. Hors
    #   superutilisateur, un SMS ne se crée que dans ses propres fils (un
    #   co-usager forgeait un SMS « reçu » dans le fil de la propriétaire), et
    #   `push_subscribe` dit au client qu'il a été refusé. 18.0.5.25.0 n'a
    #   jamais été publiée.
    # 18.0.5.26.1: le bouton SMS du systray ne retient plus l'affichage du client web : ses appels
    #   partent sans être attendus dans onWillStart. Loin du serveur,
    #   chaque aller-retour en chaîne retardait l'écran demandé.
    # 18.0.5.27.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.5.27.1: le manifeste PWA et les erreurs VOIP.ms suivent la langue
    #   du lecteur.
    # 18.0.5.27.3: la recherche « Rattacher » sous une bulle garde la saisie.
    # 18.0.5.27.4: un fil d'appel se rattache au contact dont la fiche porte le
    #   numéro formaté (« 418 555-0101 » : l'ilike sur dix chiffres ne le
    #   trouvait jamais), seulement s'il y en a UN (ou l'entreprise dont c'est le
    #   standard) ; la fiche contact montre ses appels (bouton « Appels ») ; la
    #   montée rattache les fils restés sans contact.
    "version": "18.0.5.27.9",
    "category": "Tools",
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'Other proprietary',
    "application": True,
    "installable": True,
    "depends": [
        "base",
        "mail",
        "project",
        "bf_onboarding_base",
        "bf_chatter_target",
    ],
    "external_dependencies": {
        "python": ["defusedxml", "requests", "pywebpush"],
    },
    "post_init_hook": "post_init_hook",
    "data": [
        "security/sms_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "report/sms_paperformat.xml",
        "report/sms_report_templates.xml",
        "wizard/import_wizard_views.xml",
        "wizard/post_to_task_wizard_views.xml",
        "views/sms_thread_views.xml",
        "views/sms_link_views.xml",
        "views/sms_message_views.xml",
        "views/call_views.xml",
        "views/sms_dashboard_views.xml",
        "views/menu_views.xml",
        "views/sms_device_views.xml",
        "views/sms_line_views.xml",
        "views/res_config_settings_views.xml",
        "views/sms_messenger_views.xml",
        "views/project_task_views.xml",
        "views/res_partner_views.xml",
        # Data
        "data/sms_nc_watch_cron.xml",
        "data/voipms_poll_cron.xml",
        "data/bf_onboarding.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_sms_archive/static/src/js/sms_dashboard.js",
            "bf_sms_archive/static/src/xml/sms_dashboard.xml",
            "bf_sms_archive/static/src/messenger/messenger.js",
            "bf_sms_archive/static/src/messenger/messenger.xml",
            "bf_sms_archive/static/src/messenger/messenger.scss",
            "bf_sms_archive/static/src/systray/sms_systray.js",
            "bf_sms_archive/static/src/systray/sms_systray.xml",
            "bf_sms_archive/static/src/systray/sms_systray.scss",
        ],
    },
}
