{
    "name": "Vie privée : avis de violation depuis l'hébergement",
    # 18.0.1.1.0: Source in English; French moved to i18n/fr_CA.po.
    # 18.0.1.2.0: "Record in the register" creates a linked entry in the incident
    # register; an event is not resolved (nor classified as a false positive) by a person
    # while its assessment is still "to assess"; an automated resolution passes and one
    # activity asks for the assessment. Hard dependency on privacy_incident (a real link to
    # the register entry); installs itself on the same two modules as before.
    "version": "18.0.1.2.0",
    "category": "Privacy/Compliance",
    "summary": "Un événement de sécurité d'hébergement se qualifie (touche-t-il des renseignements "
               "d'un client, et pourquoi pas) et prépare un avis par responsable touché",
    "description": """
Vie privée : avis de violation depuis l'hébergement
===================================================

Installé de lui-même là où l'hébergement et les avis de violation se côtoient.

* **Chaque événement de sécurité se qualifie** : à évaluer, ne touche aucun
  renseignement d'un client, ou en touche. Le motif est exigé dans les deux sens :
  la conclusion « non » se documente aussi.
* **Les organisations touchées** se proposent à partir des services en cause.
* **« Préparer les avis »** crée un brouillon par organisation, prérempli des faits
  de l'événement. Rien ne part sans qu'une personne le signe.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["privacy_breach_notice", "privacy_incident", "hosting_management"],
    "data": [
        "data/mail_activity_type.xml",
        "views/hosting_security_event_views.xml",
    ],
    "installable": True,
    "application": False,
    # Une liste : le déclencheur reste le couple d'origine. Avec `True`, il aurait fallu les
    # TROIS modules pour que le pont s'installe de lui-même, et il ne se serait plus installé
    # là où le registre des incidents n'est pas (encore) posé.
    "auto_install": ["privacy_breach_notice", "hosting_management"],
}
