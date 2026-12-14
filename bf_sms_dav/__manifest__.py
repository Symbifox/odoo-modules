{
    "name": "SMS & Calls — address book bridge",
    # 18.0.1.0.0 : premier jet. Le nom d'un fil sans fiche Odoo suit
    #   en direct les carnets personnels de son propriétaire (bf_dav_server) :
    #   carte ajoutée, renommée, retirée, numéro changé, carnet archivé, partagé
    #   ou retiré, depuis un appareil comme depuis Odoo. Le nom tiré d'un
    #   carnet part dès que des collègues lisent le fil (ligne partagée, fil
    #   rendu non confidentiel ou déplacé) et revient quand il redevient à un
    #   seul. Geste « Ajouter à un carnet » dans la Messagerie web et l'API mobile.
    #   Le geste n'est ni offert ni accepté sur un numéro de moins de
    #   10 chiffres, qu'aucun carnet ne nomme (refus avant toute carte, 400 sur
    #   la route mobile) ; un identifiant « ² » rend 400 et non 500 ; essais des
    #   cessions (fil, carnet, carte déplacée entre carnets).
    # 18.0.1.0.1 : catalogue
    #   i18n/fr.po (mêmes chaînes et même français que fr_CA.po) : un usager
    #   en fr, fr_BE ou fr_CH lisait le pont en anglais. Rattrapage de la pose :
    #   la liste bf_sms_dav.fils_a_suivre se lit avec
    #   isdecimal() et non isdigit() (« ² » levait ValueError dans int() et
    #   faisait échouer l'installation du pont) ; essais indépendants des
    #   fiches de la base (plage 514-555-xxxx neutralisée le temps d'une classe).
    #   Un fil qui suit déjà une carte de
    #   carnet n'offre plus « Ajouter à un carnet » (can_add_to_book faux), et
    #   messenger_add_to_book le refuse avant toute carte (_bf_sms_dav_suit_une_carte,
    #   règle unique) ; la carte retirée, le geste revient.
    "version": "18.0.1.0.1",
    "category": "Tools",
    "summary": "A text message thread takes its name from the owner's personal address books, live",
    "description": """
Pont entre la Messagerie SMS et les carnets d'adresses
======================================================

``bf_sms_archive`` nomme un fil sans fiche Odoo depuis les carnets personnels de
son propriétaire, mais seulement à la naissance du fil et à un message entrant.
Ce pont écoute les carnets (``bf.dav.card._bf_dav_cards_changed``) :

* une carte ajoutée ou renommée nomme le fil tout de suite ;
* une carte retirée, ou un numéro devenu ambigu, rend le fil sans nom, mais
  seulement si son nom venait d'un carnet (un nom tapé dans l'export du
  téléphone ou venu de VoIP.ms ne bouge jamais) ;
* le geste « Ajouter à un carnet » crée une carte dans le carnet choisi, et le
  fil prend ce nom par le même chemin.

Pont et non couche de ``bf_sms_archive`` : celui-ci s'installe chez des
locataires sans ``bf_dav_server``, et hériter d'un modèle absent casserait son
chargement.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_sms_archive", "bf_dav_server"],
    "data": [],
    "assets": {
        "web.assets_backend": [
            "bf_sms_dav/static/src/messenger/messenger_book.js",
            "bf_sms_dav/static/src/messenger/messenger_book.xml",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "auto_install": True,
    "application": False,
}
