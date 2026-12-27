# -*- coding: utf-8 -*-
{
    "name": "Symbifox — Rappel de feuille de temps",
    # 18.0.1.1.0 : « Envoyer maintenant » et « Envoyer un essai » exigent le
    #   droit de modifier le rappel ; noms de projet, d'étape, de contact et de
    #   société échappés dans le courriel ; la société n'est plus écrite en dur.
    "version": "18.0.1.1.0",
    "category": "Services/Project",
    "summary": "Courriel de fin de journée listant les projets actifs d'un client, pour lui rappeler de remplir sa feuille de temps",
    "description": """
Rappel de feuille de temps
==========================

Envoie à un ou plusieurs contacts un courriel de fin de journée qui énumère les
projets actifs d'un client, pour leur rappeler de remplir leur feuille de temps.

Pourquoi dans Odoo plutôt que dans un rappel d'agenda:

- l'envoi laisse une trace vérifiable (``mail.mail``), donc « je ne l'ai pas
  reçu » se tranche en regardant l'état du message plutôt qu'en devinant;
- la liste des projets suit l'état réel des mandats, alors qu'un événement
  récurrent répète un texte figé;
- la récurrence ne peut pas expirer sans que personne ne s'en aperçoive.

Réglages par configuration:

- destinataires (des contacts, pas forcément des utilisateurs Odoo);
- client dont on énumère les projets;
- étapes de projet considérées comme actives;
- projets exclus nommément;
- heure d'envoi et fuseau horaire;
- jours ouvrables seulement.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": [
        "base",
        "mail",
        "project",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/timesheet_reminder_cron.xml",
        "views/timesheet_reminder_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
