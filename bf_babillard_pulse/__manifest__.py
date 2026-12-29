# -*- coding: utf-8 -*-
{
    "name": "Babillard : pulse",
    "summary": "Les scores d'une vague fermée, quand ils franchissent leurs seuils",
    # 18.0.1.1.0 : la carte rappelle les engagements de la vague précédente
    #   (« depuis le dernier pulse »), exige le pulse 18.0.1.3.0 ; les
    #   campagnes continues ne posent pas de carte. La carte ne paraissait
    #   jamais : le pont ne cherchait que la clé de segment vide, et une vague
    #   écrit `company-<id>` ; il demande maintenant au pulse quelles clés
    #   valent toute l'entreprise.
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_babillard", "bf_employee_experience_pulse"],
    "auto_install": True,
    "installable": True,
    "description": """
Pont Babillard ↔ Pulse
======================

S'auto-installe quand `bf_babillard` et le pulse sont tous deux là. À la
fermeture d'une vague, une carte paraît au babillard avec les axes dont le score
est affichable.

**Les seuils du pulse restent la loi.** Le pont ne lit que
`is_displayable` et n'affiche que `display_score` : un axe sous le seuil de
répondants n'apparaît pas, et aucun segment d'équipe n'est nommé. Répondre à un
sondage anonyme ne doit jamais devenir lisible par soustraction au babillard.

La carte rappelle aussi ce qu'on s'était engagé à faire à la vague précédente,
pour toute l'entreprise : c'est la boucle fermée, en collectif.
""",
}
