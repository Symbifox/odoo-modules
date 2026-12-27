{
    "name": "Persona des contacts — pont Vie privée (Loi 25)",
    "summary": "Finalité du profil relationnel et de la cote de payeur au registre, "
               "conservation à partir de la fin de la relation, destruction inscrite "
               "au registre, personas classifiables",
    # 18.0.1.0.1 : le persona d'une demande d'effacement saisie à la main se classe à
    #   l'approbation, plus à l'exécution (privacy_consent 18.0.6.5.0 refuse d'ajouter un
    #   document à une demande approuvée). Un persona que l'approbation ne couvre pas
    #   arrête l'exécution avant toute destruction.
    # 18.0.1.0.2 : un persona sans évaluation d'anonymisation ne fait plus basculer toute
    #   la demande d'effacement en suppression (le pont le supprime de toute façon).
    "version": "18.0.1.0.2",
    'auto_install': True,
    "category": "Sales/CRM",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    # auto_install : la conformité suit la donnée quand les deux parents sont là.
    # Le pont ne détruit rien à l'installation (le cron PROPOSE, une campagne
    # laissée en révision). La durée de PER-001 reste une décision d'entreprise :
    # le responsable de la vie privée la revoit avant d'approuver une campagne.
    "depends": [
        "bf_persona",
        "privacy_consent",
    ],
    "description": """
Persona des contacts — pont Vie privée (Loi 25)
===============================================

`bf_persona` conserve, sur des personnes nommées, un profil relationnel (ton,
registre, salutation, ce qu'il faut savoir avant d'écrire, règles de copie,
relation mesurée) et une cote de payeur (qualité, notes, délai moyen de
paiement, indicateurs comptables). Le module ne déclarait ni finalité, ni base
légale, ni durée, et n'avait aucune purge.

Ce que ce pont fait
-------------------

1. **Il déclare la finalité** « Profil relationnel des contacts et cote de
   payeur » au registre des traitements.
2. **Il pose la règle PER-001** au calendrier de conservation : trois ans après
   la fin de la relation d'affaires, c'est-à-dire après le dernier courriel
   reçu de la personne ou envoyé à elle (pour un persona de société : de
   n'importe qui de la société, ou sa dernière facture). Jamais tant qu'une
   facture qui lui est adressée reste impayée.
3. **Il propose, il ne détruit pas de lui-même.** Un cron quotidien dépose les
   personas échus dans une campagne de destruction laissée en révision ; le
   responsable de la vie privée approuve puis exécute, et c'est la campagne qui
   écrit au registre.
4. **Il rend le persona, ses indicateurs et ses règles de copie classifiables.**

Voir le README pour la durée, l'ancrage, et ce que la destruction ne couvre pas.
""",
    "data": [
        "data/privacy_purpose_data.xml",
        "data/privacy_retention_calendar_data.xml",
        "data/bf_persona_privacy_cron.xml",
        "views/privacy_destruction_campaign_views.xml",
    ],
}
