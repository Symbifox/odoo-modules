# -*- coding: utf-8 -*-
{
    "name": "Symbifox — Téléphone SIP",
    "summary": "Softphone WebRTC (JsSIP) dans le client web, adossé à un PBX Asterisk",
    # 18.0.2.10.1: la bulle du téléphone ne retient plus l'affichage du client web : ses appels
    #   partent sans être attendus dans onWillStart. Loin du serveur,
    #   chaque aller-retour en chaîne retardait l'écran demandé.
    # 18.0.2.11.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.2.11.1: l'icône du module (liste des Applications, catalogue de symbifox.com).
    # 18.0.2.12.0: chaque appel garde qui a raccroché, la cause que donne JsSIP et un
    #   relevé du média. Deux coupures n'avaient laissé aucune trace : le
    #   central ne consigne pas les BYE, et JsSIP raccroche seul quand l'audio tombe.
    #   Un journal d'appel perdu faute de réseau est renvoyé au retour de la connexion.
    "version": "18.0.2.12.1",
    "category": "Tools",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "application": True,
    "installable": True,
    # bf_sms_archive fournit call.archive.call (_ingest_one), sms.archive.thread
    # (normalize_phone / appariement partenaire) et get_lines — tout réutilisé ici.
    "depends": ["base", "web", "mail", "bf_sms_archive"],
    "data": [
        "security/softphone_security.xml",
        "security/ir.model.access.csv",
        "views/res_users_views.xml",
        "views/res_config_settings_views.xml",
        "views/call_archive_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            # ⚠️ JsSIP N'est PAS listé ici : ~240 Ko de tiers ne doivent pas alourdir le
            # bundle de tout le backend. Il est chargé en PARESSEUX (loadJS) par le service,
            # et seulement pour un membre du groupe. Voir static/src/js/softphone_service.js.
            "bf_softphone/static/src/scss/softphone.scss",
            "bf_softphone/static/src/js/softphone_service.js",
            "bf_softphone/static/src/js/softphone_launcher.js",
            "bf_softphone/static/src/js/softphone_panel.js",
            "bf_softphone/static/src/js/phone_field_patch.js",
            "bf_softphone/static/src/xml/softphone.xml",
        ],
    },
}
