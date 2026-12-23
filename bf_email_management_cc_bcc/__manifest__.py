{
    "name": "Gestion des courriels : copie conforme et cachée",
    "summary": "Cc, Cci, réponse citée et « Répondre à tous » pour Gestion des courriels",
    # 18.0.1.0.0: extrait de bf_email_management 18.0.11.78.0 :
    #   la vue héritée du composeur Cc / Cci, `reply_message` et la citation de
    #   mail_quoted_reply, « Répondre à tous » (bouton compris), les correctifs
    #   d'envoi du Cci (`mail.mail`), et le Cc / Cci des envois
    #   programmés, du téléphone et des groupes de destinataires. Le cœur (BUSL)
    #   étendait deux modules OCA sous AGPL-3 : ce qui les étend vit ici, sous
    #   AGPL-3, et le cœur ne dépend plus d'eux. Rien n'est stocké par le pont :
    #   pas de donnée à déménager, la vue héritée est recréée sous son nom.
    # 18.0.1.1.0 : « Répondre » et « Répondre à tous » du chatter partent dans
    #   le fil du message répondu (In-Reply-To).
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Gestion des courriels : copie conforme et cachée
================================================

S'installe seul quand Gestion des courriels (bf_email_management),
mail_composer_cc_bcc et mail_quoted_reply sont tous trois installés. Ajoute à
Gestion des courriels :

- le Cc et le Cci au composeur du poste, du téléphone et des envois programmés ;
- les groupes de destinataires versés en Cc ou en Cci ;
- « Répondre à tous » dans le chatter, et la réponse citée ;
- une copie par destinataire à l'envoi, l'adresse en Cci n'étant lue que dans
  la copie du destinataire caché.

Sans ce pont, Gestion des courriels refuse une copie demandée plutôt que de la
perdre.
""",
    "depends": [
        "bf_email_management",
        "mail_composer_cc_bcc",
        "mail_quoted_reply",
    ],
    "data": [
        "views/mail_compose_message_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_email_management_cc_bcc/static/src/js/bf_email_cc_bcc_actions.js",
        ],
    },
}
