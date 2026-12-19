{
    "name": "Document protection: secure transfer",
    # 18.0.1.0.0 : les PDF d'un transfert sécurisé dont le
    #   mandat est protégé partent chiffrés au mot de passe du mandat, selon le
    #   type de document « Transfert sécurisé » ; « Envoyer de façon sécurisée »
    #   sur le projet et la tâche ; la remise du mot de passe au client est
    #   PRÉPARÉE à la protection d'un mandat et au renouvellement de son mot de
    #   passe, et ne part que d'un clic.
    # 18.0.1.1.0 : les pièces de la fiche d'origine, cochées dans l'assistant
    #   (bf_securetransfer 18.0.1.29.0), passent par la même règle de mandat
    #   que les fichiers téléversés : une pièce d'un autre mandat protégé ne
    #   part pas sous ce mot de passe-ci, ni en clair.
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "summary": "Secure transfers of a protected mandate: PDFs encrypted with "
    "the mandate's password, and the password handed to the client in a "
    "message that opens once",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_document_protection", "bf_securetransfer", "project"],
    "data": [
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
        "views/project_views.xml",
        "views/secure_transfer_views.xml",
        "views/secure_send_wizard_views.xml",
    ],
    "auto_install": True,
    "installable": True,
}
