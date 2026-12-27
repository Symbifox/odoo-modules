# -*- coding: utf-8 -*-
{
    "name": "Blue Fox — Hébergement mobile",
    "summary": "Alertes d'hébergement pour l'app mobile (lecture seule)",
    # 18.0.1.2.1: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.3.0 : une panne ne sort qu'après
    #   hosting.health_alert_min_consecutive relevés de suite, une vraie
    #   lenteur (genre « slow ») après 5 ; silences de ntfy respectés.
    "version": "18.0.1.4.1",
    "category": "Services",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "installable": True,
    # `hosting_management` seul, à dessein. Le jeton d'appareil vient de l'app
    # mobile, dont les deux moitiés (messages et courriel) sont indépendantes
    # par conception : dépendre de l'une exclurait l'autre. Le contrôleur
    # reconnaît celle qui est installée, au moment de la requête — c'est ce que
    # fait déjà `bf_speech`, et pour la même raison.
    "depends": ["hosting_management"],
    "data": [],
}
