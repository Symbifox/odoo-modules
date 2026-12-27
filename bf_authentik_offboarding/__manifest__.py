{
    "name": "Authentik — départs",
    # 18.0.1.0.1 : l'adresse s'apparie telle quelle ; `_` et `%` ne sont plus
    #   des jokers de LIKE (« j_hn@… » appariait « john@… »).
    # 18.0.1.0.2 : égalité exacte après la recherche (unaccent), le lot ne
    #   vide jamais la maison, une adresse encore active chez l'IdP n'est pas un
    #   départ, `is_active` relu, base_url en https seulement.
    # 18.0.1.0.3 : les comptes actifs se lisent une fois par passe et se
    #   comparent sans égard à la casse (le filtre email de l'API est exact).
    # 18.0.1.0.4 : une réponse de l'IdP sans la forme attendue lève (garde 3),
    #   le plafond compte les départs APRÈS la garde des comptes actifs, la
    #   liste tronquée des désactivés se dit (journal et bilan).
    "version": "18.0.1.0.4",
    "category": "Administration",
    "summary": "Un compte désactivé chez Authentik archive son usager Odoo",
    "description": """
Authentik — départs
===================

Le geste qui manquait au coupe-circuit des applications mobiles.

Archiver un usager dans Odoo coupe déjà les cinq surfaces mobiles : chaque
registre d'appareils refuse le jeton d'un compte inactif. Mais **désactiver un
compte dans Authentik ne faisait rien**, nulle part : ``auth_oauth`` sert à
OUVRIR une session, il n'en ferme aucune, aucun travail programmé ne lisait
l'IdP, et un jeton mobile ne l'interroge jamais.

Ce module lit les comptes désactivés chez Authentik et archive l'usager Odoo
correspondant. Un seul geste au départ d'une personne, du côté où les équipes
le font déjà.

⚠️ **Il ne fait rien tant qu'on ne l'arme pas.** Sans le paramètre
``bf_authentik.archive_enabled``, il se contente de JOURNALISER ce qu'il aurait
archivé. C'est l'état qu'on obtient sans rien configurer, et c'est voulu.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["base"],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
