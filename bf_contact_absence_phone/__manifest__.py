# -*- coding: utf-8 -*-
{
    "name": "Symbifox Absences des contacts : téléphone SIP",
    # 18.0.1.0.0: premier jet. Le bandeau d'absence dans le téléphone, sur le
    #   correspondant en cours d'appel.
    # 18.0.1.1.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français au lieu de le recopier. Odoo ne traduit
    #   jamais vers en_US, qui est la langue source : un usager réglé en
    #   anglais lisait le module en français.
    "version": "18.0.1.1.0",
    "category": "Sales/CRM",
    "summary": "Voir qu'un contact est absent avant de l'appeler",
    "description": """
Absences des contacts : téléphone SIP
=====================================

Le même bandeau que le chatter, dans le téléphone.

Il est posé sur le **lanceur** et non sur le panneau : le lanceur porte déjà
l'état du service (donc le correspondant en cours), et c'est lui qui décide
d'afficher le panneau. Le bandeau survit ainsi à l'ouverture et à la fermeture
de celui-ci.

Rien n'est bloqué : appeler quelqu'un en vacances est parfois exactement ce
qu'on veut, et de toute façon c'est souvent son cellulaire.

Aucune méthode neuve côté serveur : le lanceur appelle
``bf.partner.absence.hint_for_thread``, la seule porte publique du socle.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_contact_absence", "bf_softphone"],
    "assets": {
        "web.assets_backend": [
            "bf_contact_absence_phone/static/src/js/absence_phone_patch.js",
            "bf_contact_absence_phone/static/src/xml/absence_phone.xml",
        ],
    },
    "installable": True,
    "application": False,
}
