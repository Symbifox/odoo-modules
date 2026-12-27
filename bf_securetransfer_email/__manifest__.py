{
    "name": "Transfert sécurisé — Pont boîte courriel",
    "summary": "Le destinataire d'un transfert l'ouvre depuis sa fiche courriel, "
               "sans que le lien masqué y soit jamais remis en clair",
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    # Pont, sur le patron de bf_securetransfer_privacy : il s'installe seul
    # quand les deux côtés sont là, et chacun fonctionne sans lui.
    "auto_install": True,
    "description": """
Transfert sécurisé — Pont boîte courriel
========================================

Un transfert voit son jeton remplacé par `jeton-masque` dans le suivi du
transfert, juste après l'envoi (avec ou sans code destinataire depuis
bf_securetransfer 18.0.1.30.0) : quiconque peut lire le transfert
l'aurait lu là. La fiche
`bf.email` du destinataire est bâtie depuis ce même message (la copie IMAP s'y
fusionne, même Message-Id). Le destinataire interne ne pouvait donc plus
télécharger depuis sa propre boîte Odoo.

Ce que ce pont fait
-------------------

1. **Au rendu seulement.** Sur une fiche dont le message appartient à un
   transfert, et pour le seul lecteur qui y a droit, chaque lien masqué mène à
   `/securetransfer/courriel/<fiche>`. Le corps stocké, la réponse, le
   transfert du courriel et la pièce `.eml` restent masqués : un courriel
   relayé ne porte jamais un lien qui ouvre quelque chose.
2. **La route revérifie, journalise, puis redirige** vers le vrai lien. La page
   publique applique ensuite ses propres barrières (mot de passe, expiration,
   entente). Aucun jeton n'est copié en base.

Qui y a droit
-------------

Le propriétaire de la fiche, usager interne, quand son **identifiant Odoo**
figure parmi les destinataires du transfert. **Jamais l'expéditeur**
(1.1.0) : il ne garde aucune copie complète du lien du destinataire, et l'accusé
qu'il reçoit ne porte plus le lien. L'identifiant, parce que c'est la seule
adresse que l'usager ne réécrit pas lui-même : son courriel de préférences,
l'identifiant et les alias de son compte IMAP, et les champs de sa fiche, il
peut tous les changer par RPC. Un usager dont l'identifiant n'est pas une
adresse garde la fiche masquée, comme avant.

⚠️ **Jamais `create_uid`.** Un transfert créé en sudo au nom d'un tiers (une
demande de documents lancée pour un collègue) porte l'uid de qui l'a lancé, pas
de qui a reçu le lien.

⚠️ **Refusé sous incarnation** (`bf_impersonate`) : la requête y est jouée à
blanc, l'entrée du journal serait annulée et la redirection partirait quand
même. Refusé aussi pour un transfert que la page publique dirait indisponible.
Une navigation venue d'un autre site (`Sec-Fetch-Site`, dont le retour d'une
connexion par SSO) reçoit une page à un bouton, sans rien journaliser.

⚠️ **Le journal garde son vocabulaire.** L'ouverture s'inscrit en
`link_revealed`, avec une note qui dit qui a ouvert et d'où. Le journal est en
ajout seul et son vocabulaire vit dans le socle : un `selection_add` depuis un
pont rendrait sa désinstallation impossible.
""",
    "depends": [
        "bf_securetransfer",
        "bf_email_management",
    ],
    "data": [],
}
