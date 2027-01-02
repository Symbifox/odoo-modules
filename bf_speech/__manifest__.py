# -*- coding: utf-8 -*-
{
    "name": "Blue Fox — Dictée",
    "summary": "Transcription audio (Whisper ASR) pour les clients mobiles",
    # 18.0.1.2.0 : language="auto" laisse Whisper détecter la
    #   langue (messagerie vocale bilingue). Épinglée, une langue TRADUIT l'autre.
    "version": "18.0.1.2.0",
    "category": "Tools",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "installable": True,
    # Volontairement `base` SEUL. Le module sert la dictée aux DEUX moitiés de
    # l'app mobile (messages et courriel), qui sont indépendantes l'une de
    # l'autre par conception ; dépendre de l'une exclurait l'autre. Le
    # contrôleur reconnaît le jeton d'appareil de celle qui est installée.
    "depends": ["base"],
    "data": [
        "views/res_config_settings_views.xml",
    ],
}
