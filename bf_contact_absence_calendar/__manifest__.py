# -*- coding: utf-8 -*-
{
    "name": "Symbifox Absences des contacts : calendrier Nextcloud",
    # 18.0.1.0.0: premier jet. Lit un calendrier Nextcloud tenu à la main,
    #   celui où l'on note les vacances de ses clients, et en propose les
    #   périodes. Lecture seule : le calendrier reste la feuille de notes de
    #   son propriétaire, et rien n'y est écrit en retour.
    # 18.0.1.0.1: le travail planifié tombait, le bouton passait. Une
    #   variable locale nommée `uid` — l'identifiant d'un événement du
    #   calendrier — était prise pour un identifiant d'usager par le devineur
    #   de langue de `_()`, qui fouille les variables locales de l'appelant
    #   quand le contexte ne porte pas de langue. Renommée `uid_ics`, et la
    #   passe entière est maintenant couverte par des essais qui appellent la
    #   vraie méthode.
    # 18.0.1.1.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français au lieu de le recopier. Odoo ne traduit
    #   jamais vers en_US, qui est la langue source : un usager réglé en
    #   anglais lisait le module en français.
    # 18.0.1.2.0: une source peut aussi lire un agenda Odoo servi par le
    #   serveur CalDAV d'Odoo (bf_dav_server), et plus seulement un
    #   calendrier Nextcloud. Un calendrier versé de Nextcloud dans Odoo garde
    #   les UID de ses événements : les suggestions déjà faites ne reviennent
    #   pas en double. Le serveur CalDAV est cherché dans le registre, pas
    #   exigé au manifeste.
    # 18.0.1.2.1: on ne branche une source que sur un agenda qu'on ouvre
    #   soi-même. La 1.2.0 listait en sudo tous les agendas de la base, et
    #   tout usager qui gère les contacts pouvait en lire les titres
    #   d'événements, privés compris. La liste suit maintenant la règle de
    #   bf_dav_server (chacun les siens, l'administrateur tous), et une garde
    #   refuse à l'écriture la clé d'un agenda qu'on ne voit pas. Chaque
    #   lecture revérifie que celui qui a choisi l'agenda l'ouvre encore (un
    #   agenda peut changer de propriétaire), et les événements privés ne
    #   sont pas lus. Une occurrence de série prend l'UID de sa série et son
    #   RECURRENCE-ID ; un événement minuté se date dans le fuseau de sa
    #   série ou du propriétaire de l'agenda, pas dans celui de qui lit. Le
    #   travail planifié lit chaque source à part : une source en erreur
    #   l'écrit dans son résultat au lieu de faire tomber les autres.
    "version": "18.0.1.2.1",
    "category": "Sales/CRM",
    "summary": "Proposer les absences notées à la main dans un calendrier "
               "Nextcloud",
    "description": """
Absences des contacts : calendrier Nextcloud
============================================

Avant d'avoir un module, on note les vacances de ses clients quelque part. Souvent, c'est un calendrier Nextcloud tenu à la main. Ce pont le lit.

Ce qu'il comprend
-----------------

Le calendrier réel a deux formes, et le module lit les deux :

* **un marqueur seul** au jour du départ, « Prénom - Société ». La période n'a pas de fin : elle est proposée sans
  date de retour, à compléter ;
* **une paire** qui l'encadre, « Vacances - Prénom Nom » puis « Retour de
  vacances Prénom ». La période va du départ à la veille du retour.

Ce qu'il ne fait pas
--------------------

Il **n'écrit rien** dans le calendrier, et il ne le fait pas entrer dans
l'agenda d'Odoo : le calendrier reste la feuille de notes de son propriétaire.

Il ne crée **aucun contact**. Une entrée dont le nom ne correspond à personne
est rapportée, pas devinée : appeler « David » le mauvais David enverrait le
courrier d'un client à un autre.

Et comme tout ce qui vient d'une machine ici, il **propose** : une personne
accepte ou refuse.

Un agenda Odoo
--------------

Un calendrier versé de Nextcloud dans Odoo se lit aussi : la source choisit
alors un agenda servi par le serveur CalDAV d'Odoo. Les événements simples
gardent leur UID, et ce qui a déjà été proposé ne revient pas ; une occurrence
de série est reconnue par l'UID de sa série et son début d'origine (une série
venue de Nextcloud peut donc revenir une fois). On ne choisit qu'un agenda
qu'on ouvre soi-même ; l'administrateur les voit tous. Chaque lecture le
revérifie, et les événements privés ne sont jamais lus. Le serveur CalDAV n'est
pas exigé : sans lui, la liste des agendas Odoo reste vide et la source le dit.

La connexion
------------

Aucun identifiant neuf. Le module réutilise la configuration de synchronisation
de calendrier déjà en place, c'est-à-dire l'adresse du serveur, le compte et le
mot de passe d'application déjà chiffrés dans la base.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    # ⚠️ `bf_contact_absence_mail` porte le modèle de suggestion, qui est la
    # forme commune de « quelque chose propose une absence ». Le pont en dépend
    # donc, ce qui entraîne la boîte unifiée. C'est un couplage assumé et
    # temporaire : la place juste du modèle est le socle, et l'y déplacer est le
    # rangement à faire quand la famille se stabilisera.
    #
    # 🔴 On ne dépend PAS du module de synchronisation de calendrier, bien
    # qu'on réutilise sa connexion. Il exige `googleapiclient`, que toutes les
    # images ne portent pas : en dépendre rendrait ce pont ININSTALLABLE là où
    # la bibliothèque manque, pour une adresse et un mot de passe. La
    # connexion est donc retrouvée à l'exécution, et le module le dit
    # clairement quand elle n'est pas là.
    "depends": [
        "bf_contact_absence",
        "bf_contact_absence_mail",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/bf_absence_calendar_cron.xml",
        "views/bf_absence_calendar_source_views.xml",
        "views/menu_views.xml",
    ],
    "installable": True,
    "application": False,
}
