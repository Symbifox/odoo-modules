# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
{
    "name": "Symbifox Booking Core",
    # 18.0.2.0.0 : première version. Cœur de réservation de
    #   ressources écrit pour remplacer `resource_booking` (OCA, AGPL-3) sous la
    #   famille `bf_appointment`. Mêmes modèles, mêmes tables et mêmes
    #   identifiants de données que le module remplacé, pour que la bascule soit
    #   un renommage. Version au-dessus de 18.0.1.0.2 : la migration du cœur
    #   tourne sur une base qui portait l'ancien module.
    # 18.0.2.1.0 : le demandeur (`partner_id`) est stocké. Calculé, il
    #   valait `partner_ids[:1]`, dans l'ordre de `res.partner` (« Société, Nom ») et non
    #   l'ordre d'ajout : un participant dont le nom triait avant celui de la personne
    #   qui avait réservé recevait ses courriels. Il est maintenant le premier inscrit,
    #   gardé tant qu'il est participant ; le désigner l'ajoute aux participants sans
    #   retirer les autres ; la recherche sur `partner_id` ne trouve plus que le
    #   demandeur (`partner_ids` pour tous les participants). Migration : rempli d'après
    #   l'ordre d'insertion de la table des participants, invités exclus.
    # 18.0.2.2.0 : l'échéance d'une activité liée vaut le jour du début
    #   chez la personne ASSIGNÉE à l'activité, et non chez celle qui écrit (par l'API,
    #   America/Toronto : une réservation d'après-midi à Montréal tombait la veille à
    #   Auckland). Sans fuseau sur la fiche de l'assignée, celui du contexte, comme avant.
    #   Recalé aussi quand l'événement de la réservation est déplacé, réécrit ou change
    #   d'organisateur (Odoo y date les activités au jour de l'écrivain) : même règle que
    #   bf_activity_calendar_link 18.0.1.3.0, sans dépendre de lui (sauf la journée
    #   entière, qu'une réservation ne pose pas). Effet de bord : tout enregistrement de
    #   la réservation lie maintenant ses activités à l'événement (avant : seulement en
    #   écrivant le début ou l'événement). Aucune donnée reprise.
    #   Et deux restes du demandeur stocké : un participant créé dans la même
    #   écriture (Command.create) est retenu comme demandeur s'il est le premier inscrit
    #   (il était un NewId au precompute, sauté au profit du suivant) ; un demandeur
    #   archivé reste demandeur tant qu'il est participant (partner_ids cache les
    #   contacts archivés, et l'ORM retire le contact archivé de la valeur en cache
    #   d'une écriture, pas de la table).
    # 18.0.2.2.1 : le contrôle des réservations, quand on retouche une
    #   ressource ou un horaire, se fait en sudo : un usager sans groupe Réservations
    #   (agent RH qui crée un employé, administrateur qui crée une société) ne lève plus
    #   d'AccessError quand le cœur est installé sans bf_appointment, et le contrôle
    #   porte sur toutes les réservations en cause, pas seulement celles que l'usager
    #   voit. Qui ne peut pas lire toutes les réservations contrôlées reçoit un refus
    #   générique, qui n'en nomme aucune (même texte que bf_appointment).
    # 18.0.2.2.2 : les contrôles de la combinaison et du type passent
    #   aussi en sudo. Un gestionnaire d'une seule société imposait à une combinaison
    #   partagée un horaire qui délogeait, sans refus, la réservation d'une autre
    #   société ; il reçoit maintenant le refus générique.
    #   Et « Planifier » une réservation sans heure depuis l'agenda ne plante plus.
    #   La réservation recevait son événement avant sa combinaison. Une lecture en
    #   base pendant le choix de la combinaison écrivait la ligne à moitié, et la
    #   contrainte SQL `combination_required_if_event` la refusait (cœur seul, ou
    #   avec la famille dès qu'un autre événement occupait le créneau). Cette
    #   contrainte est retirée : `_check_scheduling` refuse déjà, avec un message, une
    #   réservation planifiée sans ressource, et Odoo le rejoue après chaque recalcul
    #   de la combinaison. Avec la famille, la synchronisation réécrivait aussi
    #   l'événement encore en création ; elle attend maintenant la fin de la création.
    #   Ce que la contrainte SQL gardait encore est repris par deux refus : supprimer
    #   une combinaison qui tient une réservation planifiée (la base vidait son
    #   `combination_id` sans passer par l'ORM), et lier à un nouvel événement une
    #   réservation déjà planifiée (l'agenda de « Planifier » garde la réservation en
    #   valeur par défaut : un deuxième événement la déplaçait).
    #   Rien à migrer : la montée retire la contrainte de la base.
    # 18.0.2.2.3 : supprimer une ressource (ou l'employé qui la porte)
    #   que tient une réservation planifiée est refusé. La base la retirait de sa
    #   combinaison sans passer par l'ORM, et le créneau ne la retenait plus.
    #   Et « Planifier » n'accepte plus d'office l'usager d'une combinaison attribuée
    #   automatiquement (cœur seul) : la synchronisation d'après création nomme ses
    #   réservations, comme une création ordinaire.
    # 18.0.2.2.4 : créer plusieurs événements liés à des réservations
    #   en un seul appel (API) synchronise chaque événement avec SES réservations.
    #   Le contexte nommait celles de tout le lot : l'usager d'une combinaison
    #   choisie à la main sur l'une était accepté d'office sur l'événement d'une
    #   autre. L'interface crée un événement à la fois : rien ne change pour elle.
    # 18.0.2.2.5 : archiver une ressource (ou l'employé qui la porte)
    #   que tient une réservation planifiée à venir ou en cours est refusé. Archivée,
    #   la ressource sortait de sa combinaison à la lecture : le rendez-vous restait
    #   pris en son nom, sans refus ni avis. Une réservation finie ne retient pas.
    #   Et retirer une ressource d'une combinaison sans la remplacer
    #   est refusé quand une réservation planifiée à venir ou en cours la tient : le
    #   créneau ne retenait plus la ressource retirée. Un remplacement passe par R12.
    # 18.0.2.2.6 : un seul appel (API) qui lie la même réservation à
    #   plusieurs événements est refusé avant d'en créer un seul. Elle finissait sur
    #   le dernier, et les autres restaient en base sans elle, leurs invitations
    #   parties. Même chose pour plusieurs événements créés sous la valeur par
    #   défaut de « Planifier ». L'interface crée un événement à la fois.
    #   Et une réservation archivée est annulée et ne retient
    #   rien, événement gardé ou non : son créneau se libère, la désarchiver repasse
    #   R12, et les gardes de 2.2.5 cessent de la compter. Une combinaison qui porte
    #   une ressource archivée n'est plus jamais libre (offre, attribution, R12).
    #   Remplacer la liste des ressources d'une combinaison ne retire plus celle que
    #   l'usager ne voit pas : la relecture en sudo de 2.2.5 la laissait au cache.
    # 18.0.2.2.7 : quand la combinaison change, la
    #   personne qui n'est plus engagée quitte l'événement (elle y restait). Le repli
    #   de 7.1 n'accepte plus d'office la personne d'une attribution automatique. La
    #   fin se calcule à la minute, comme l'agenda (20 min finissait 12 s trop tôt) ;
    #   une migration remet à la minute les fins déjà en base.
    # 18.0.2.2.8 : une réservation répétée dans un même appel (`write` par API
    #   sur des ids répétés) se synchronise une seule fois ; elle
    #   était refusée (« un seul événement ») ou envoyait deux avis de changement.
    #   Une combinaison choisie à la main fait accepter d'office son usager quelle
    #   que soit la forme qui lie la réservation (liste d'ids, tuple, recordset,
    #   `link`) ; seul `Command.set` le faisait.
    # 18.0.2.2.9 : une réservation créée avec son événement (`Command.create`)
    #   fait accepter d'office l'usager de sa combinaison choisie à la main,
    #   comme les autres formes. Elle acceptait le demandeur, qui n'avait pas
    #   répondu.
    "version": "18.0.2.2.9",
    "category": "Productivity",
    "summary": "Réservation de ressources combinées, avec agenda et portail",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["calendar", "mail", "portal", "resource", "web_calendar_slot_duration"],
    "data": [
        "security/bf_booking_security.xml",
        "security/ir.model.access.csv",
        "data/bf_booking_data.xml",
        "views/resource_booking_views.xml",
        "views/resource_booking_type_views.xml",
        "views/mail_activity_views.xml",
        "views/portal_templates.xml",
        "views/menus.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "bf_booking/static/src/js/portal_counters.js",
        ],
    },
    "installable": True,
    "application": True,
}
