# -*- coding: utf-8 -*-
{
    'name': 'Symbifox — Préférences de la barre système',
    # 18.0.1.1.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.2.0: la barre se range. Chaque icône prend une place
    #   (barre, bande « Plus », masquée), l'ordre se choisit en glissant, et ce
    #   qui ne tient pas dans la largeur passe seul dans « Plus ». Un bouton
    #   « Tout fermer » vide la pile d'avis flottants dès qu'il y en a deux. Dans
    #   la bulle, un canal en sourdine sort de la liste et « Tout marquer lu »
    #   s'ajoute : d'où la dépendance à `mail`.
    'version': '18.0.1.2.0',
    'summary': 'Per-user order, More band and show/hide of systray icons, and Close all for notifications',
    'category': 'Tools',
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'LGPL-3',
    'depends': ['web', 'mail'],
    'assets': {
        'web.assets_backend': [
            'bf_systray_prefs/static/src/prefs_service.js',
            'bf_systray_prefs/static/src/navbar_patch.js',
            'bf_systray_prefs/static/src/systray_more.js',
            'bf_systray_prefs/static/src/systray_gear.js',
            'bf_systray_prefs/static/src/notification_close_all.js',
            'bf_systray_prefs/static/src/messaging_menu_patch.js',
            'bf_systray_prefs/static/src/messaging_menu_patch.xml',
            'bf_systray_prefs/static/src/systray_gear.xml',
            'bf_systray_prefs/static/src/systray_gear.scss',
        ],
    },
    'installable': True,
    'application': False,
}
