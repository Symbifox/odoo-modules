{
    "name": "Phone keypad — address book bridge",
    # 18.0.1.0.0 : la recherche de contacts du clavier du téléphone (client web et appli
    #   mobile, softphone_search_contacts de bf_softphone) propose aussi les
    #   cartes des carnets personnels de l'usager (bf_dav_server) : les siens,
    #   puis ceux qu'on lui partage, jamais ceux d'un collègue. Même frontière
    #   et même coupe du poste que la recherche de destinataires de la
    #   Messagerie (bf_sms_archive 18.0.5.30.2), dont il réutilise les
    #   briques. Pont et non retouche de bf_softphone : bf_softphone ne dépend
    #   pas de bf_dav_server, et bf_sms_dav ne dépend pas de bf_softphone (une
    #   base peut avoir le pont SMS sans le téléphone).
    "version": "18.0.1.0.0",
    "category": "Tools",
    "summary": "The phone keypad also suggests the cards of your personal address books",
    "description": """
Pont entre le clavier du téléphone et les carnets d'adresses
=============================================================

La recherche de contacts du clavier (``bf_softphone``) ne lisait que les fiches
``res.partner``. Ce pont y ajoute les cartes des carnets personnels de l'usager
(``bf_dav_server``) : les siens d'abord, puis ceux qu'on lui partage ; jamais
le carnet d'un collègue qui ne le lui a pas partagé, ni le carnet de
l'entreprise (ses fiches sont des res.partner, déjà proposées).

Un numéro n'est proposé qu'une fois (dix derniers chiffres) : la fiche Odoo
d'abord. Le poste (« poste 22 », « ext. 9 », « x12 ») est coupé du numéro
d'une carte, et un numéro de moins de 7 chiffres n'est pas proposé. Une
suggestion tirée d'une carte porte un identifiant NÉGATIF, unique dans la
réponse (le clavier web et l'appli s'en servent comme clé de liste) ; nom et
numéro sont toujours du texte.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_softphone", "bf_dav_server"],
    "data": [],
    "installable": True,
    "auto_install": True,
    "application": False,
}
