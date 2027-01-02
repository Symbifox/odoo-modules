{
    "name": "Expérience employé : avis sur les rencontres",
    "summary": "Les personnes présentes disent, anonymement, si une rencontre "
               "était le bon format",
    # 18.0.1.1.0 : l'invitation part de la file commune de
    #   bf_meeting (18.0.3.85.0), 24 h après un envoi PAR ODOO ; une déclaration
    #   manuelle, un glisser ou une écriture par RPC n'invitent plus personne.
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Expérience employé : avis sur les rencontres
============================================

Pont entre le pulse anonyme et les rencontres. À l'envoi d'un compte rendu,
les employés marqués présents (l'organisateur et les personnes externes
exceptés) reçoivent une question : la rencontre était-elle le bon format ?
Les réponses passent par la campagne continue du pulse, qui garde son
anonymat, ses seuils et sa publication par période close.

L'organisateur lit les résultats de ses rencontres et de ses séries, son
gestionnaire et RH selon le réglage de l'organisation. Une série récurrente
jugée « un courriel aurait suffi » au-delà d'un seuil donne une activité de
revue à son organisateur, avec son coût en heures-personnes.

Rien ne part tant que la campagne « Rencontres » n'est pas activée.
""",
    "depends": [
        "bf_employee_experience_pulse",
        "bf_meeting",
    ],
    "data": [
        "data/pulse_meeting_data.xml",
        "data/mail_template.xml",
        "views/pulse_meeting_views.xml",
    ],
}
