# -*- coding: utf-8 -*-
{
    "name": "Employee Experience: link to the reporting channel",
    "summary": "Le pouls anonyme renvoie au canal de signalement qui veut "
               "être suivi en son nom ; rien ne passe de l'un à l'autre",
    "version": "18.0.1.0.1",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "depends": [
        "bf_employee_experience_pulse",
        "bf_signalement",
    ],
    "data": [
        "views/pulse_templates.xml",
    ],
    "description": """
Pouls : renvoi au canal de signalement
======================================

Le pouls est anonyme : personne ne peut y répondre à la personne, ni la
suivre. Qui veut être suivi en son nom a besoin d'un autre canal. Ce pont
l'indique à deux endroits : la page de réponse du pouls (questionnaire et
remerciement) et le courriel d'invitation.

Rien ne passe de l'un à l'autre : le lien ne porte ni jeton, ni identifiant,
ni rien qui relie une réponse au pouls à un signalement.
""",
}
