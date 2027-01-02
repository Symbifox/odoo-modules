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
    # 18.0.2.13.0: la messagerie vocale dans Odoo. Le PBX pousse
    #   chaque message, la bulle compte ceux qu'on n'a pas écoutés, le panneau les
    #   fait écouter, et l'annonce d'accueil s'enregistre dans le panneau : le PBX
    #   la demande à Odoo avant d'ouvrir la boîte.
    # 18.0.2.16.0: mise en attente, transfert annoncé (on parle au
    #   collègue pendant que l'appelant attend, puis on les relie), choix des sorties
    #   audio et du micro par navigateur, et réglages « ne pas déranger » : le PBX
    #   demande à Odoo s'il faut sonner, sonner sans bruit ou passer à la messagerie.
    #   Le mode lui-même vient du pont bf_softphone_dnd.
    # 18.0.2.17.0 : panneau en style téléphone (onglets en bas,
    #   clavier rond, écran d'appel avec horloge), onglet Récents, numéros lisibles.
    # 18.0.2.18.0 : numéros bloqués, heures de la
    #   ligne d'affaires et annonce de fermeture (une question du PBX à Odoo par
    #   appel, /inbound), interception *8 et **poste.
    # 18.0.2.19.0 : transcription des messages
    #   vocaux. Ce module porte le texte et l'affiche ; le moteur vit dans le
    #   pont bf_softphone_speech (bf_speech, Whisper), absent = pas de texte.
    # 18.0.2.20.0 : musique d'attente de la société,
    #   tirée par le PBX (script de l'hôte) ; champ audio qui convertit tout
    #   fichier en WAV 8 kHz dans le navigateur (annonce de fermeture aussi).
    # 18.0.2.21.0 : « Fusionner » après une
    #   consultation, conférence à trois mélangée dans l'onglet (WebAudio), sans
    #   pont de conférence au PBX.
    # 18.0.2.21.1 : « Installer comme appli » vise /scoped_app/phone ;
    #   sous /odoo, Chrome n'offrait que l'appli Odoo déjà installée.
    "version": "18.0.2.21.1",
    "category": "Tools",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "application": True,
    "installable": True,
    # bf_sms_archive fournit call.archive.call (_ingest_one), sms.archive.thread
    # (normalize_phone / appariement partenaire) et get_lines — tout réutilisé ici.
    "depends": ["base", "web", "mail", "resource", "bf_sms_archive"],
    "data": [
        "security/softphone_security.xml",
        "security/ir.model.access.csv",
        "views/res_users_views.xml",
        # Avant les réglages : leur bouton « Blocked numbers » vise cette action.
        "views/blocked_views.xml",
        "views/res_config_settings_views.xml",
        "views/call_archive_views.xml",
        "security/voicemail_rules.xml",
        "views/voicemail_views.xml",
        "views/phone_page_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            # ⚠️ JsSIP N'est PAS listé ici : ~240 Ko de tiers ne doivent pas alourdir le
            # bundle de tout le backend. Il est chargé en PARESSEUX (loadJS) par le service,
            # et seulement pour un membre du groupe. Voir static/src/js/softphone_service.js.
            "bf_softphone/static/src/scss/softphone.scss",
            "bf_softphone/static/src/js/softphone_greeting.js",
            "bf_softphone/static/src/js/softphone_format.js",
            "bf_softphone/static/src/js/softphone_audio_field.js",
            "bf_softphone/static/src/js/softphone_service.js",
            "bf_softphone/static/src/js/softphone_launcher.js",
            "bf_softphone/static/src/js/softphone_panel.js",
            "bf_softphone/static/src/js/softphone_page.js",
            "bf_softphone/static/src/js/phone_field_patch.js",
            "bf_softphone/static/src/xml/softphone.xml",
        ],
    },
}
