# -*- coding: utf-8 -*-
{
    "name": "Reporting channel",
    "summary": "Un employé signale une situation, en son nom ou en toute "
               "confidentialité, et une personne désignée en assure le suivi",
    "version": "18.0.1.0.1",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » est la valeur que le schéma de manifeste d'Odoo
    # offre pour dire BUSL-1.1 : c'est le fichier LICENSE qui gouverne.
    "license": "Other proprietary",
    "application": True,
    "installable": True,
    "depends": ["hr", "mail"],
    "data": [
        "security/bf_signalement_groups.xml",
        "security/ir.model.access.csv",
        "security/bf_signalement_rules.xml",
        "data/mail_template.xml",
        "data/ir_cron.xml",
        "views/signalement_views.xml",
        "views/signalement_recu_views.xml",
        "views/signalement_assistant_views.xml",
        "views/res_config_settings_views.xml",
        "views/menus.xml",
    ],
    "description": """
Canal de signalement
====================

Un canal pour signaler un problème, un comportement ou une situation, pas un
contenu. La personne choisit de se nommer ou de rester confidentielle ; une
personne désignée reçoit le signalement et en assure le suivi.

* **Nommé ou confidentiel.** Dans les deux cas, la personne désignée sait qui
  signale. Confidentiel : rien n'est révélé à la personne visée ni à d'autres
  sans l'accord de la personne qui signale, et cet accord se donne d'un clic,
  par elle seule. L'anonymat, lui, appartient au pouls.
* **Personne ne reçoit une plainte contre soi.** Le groupe de réception de la
  société, moins la personne visée et la personne qui signale. S'il ne reste
  personne, le signalement part à l'adresse de recours externe de la société.
* **La personne qui signale suit son signalement sans lire le dossier.** Un
  accusé de réception à part : l'état, et le mot de clôture écrit pour elle.
  Jamais les notes ni les échanges de la réception.
* **La politique de l'employeur est à un clic.** Le lien se règle par société
  et paraît sur le formulaire et sur l'accusé.
* **Le constat ne se réécrit pas, et il se conserve.** Ce que la personne a
  écrit est figé à l'envoi ; un dossier ne s'efface pas avant deux ans après
  sa clôture (LNT, art. 81.19).
""",
}
