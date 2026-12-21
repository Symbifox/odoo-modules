# -*- coding: utf-8 -*-
{
    "name": "Symbifox — Agenda mobile",
    "summary": "Agenda et échéances pour l'app mobile, avec la couche Symbifox "
               "(OdJ, compte rendu, report de rappel)",
    # 18.0.3.7.1 : la fiche d'un événement s'ouvre au téléphone sans le groupe
    #   Rencontres ; l'ordre du jour et le compte rendu y sont omis.
    # 18.0.3.8.0 : api 8. Les puces « sans préparation » acceptées à la
    #   création ; l'avis « agenda » poussé quand une rencontre change, une fois
    #   par personne et par transaction, au plus aux 20 s.
    # 18.0.3.8.1 : l'avis « agenda » a son propre interrupteur,
    #   `bf_calendar_mobile.avis_agenda` (vide : suit `bf_email.push_enabled`).
    # 18.0.3.9.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.3.10.0 : la charge d'un événement porte son statut (`status`,
    #   `bf_calendar_invite`) et la fiche la raison de l'annulation : le
    #   téléphone barre une rencontre annulée, comme le bureau.
    #   Un changement de statut seul envoie l'avis « agenda ».
    # 18.0.3.11.0 : les gestes du bureau sur une rencontre, au téléphone.
    #   Annuler (portée d'une série, avis facultatif), prévenir
    #   les invités d'un changement, POKE, dupliquer, corbeille après
    #   l'annulation. Les assistants de `bf_calendar_invite` et la porte de
    #   `bf_calendar_trash` sont APPELÉS, jamais recopiés, en lien mou :
    #   `features` les annonce, la fiche porte `actions`. api reste 8 : aucun
    #   comportement existant ne change.
    "version": "18.0.3.11.0",
    "category": "Productivity",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "installable": True,
    # `bf_email_management` porte les deux verbes du rappel (`bf_snooze`,
    # `bf_dismiss`) et l'accusé durable qui donne une clé stable à une
    # occurrence. Sans lui il n'y a pas d'aller-retour possible, donc la
    # dépendance est réelle et pas un raccourci.
    # `bf_meeting` n'est PAS requis : ses pastilles (`bf_agenda_state`,
    # `bf_minutes_state`) sont lues quand le champ existe, et l'app cache la
    # section quand `features.meetings` est faux.
    "depends": ["calendar", "project", "bf_email_management"],
    "data": ["security/ir.model.access.csv"],
}
