{
    "name": "BF Calendar Held Slots",
    "summary": "Hold several candidate slots for a meeting that has to move, "
               "see them on the meeting and in their own colour, and move the "
               "meeting to the one that is chosen: the others are released.",
    # 18.0.1.0.0 : plages retenues pour déplacer une rencontre.
    #   Avant ce module, une plage se posait à la main (« RÉSERVÉ pour
    #   déplacer la rencontre ») : aucune reliée à sa
    #   rencontre, et la plage restait par-dessus la rencontre une fois
    #   celle-ci déplacée (cas du 2026-10-10). Une plage retenue est un
    #   événement ordinaire, lié à sa rencontre, au statut Tentative (hachures
    #   de bf_calendar_invite), occupé (la prise de rendez-vous ne l'offre
    #   plus), sans invité ni rappel, et d'une couleur à elle (règle bf_color
    #   livrée, modifiable). « Choisir cette plage » déplace la rencontre
    #   (OdJ, invités et visio suivent ; occurrence de série comprise) et
    #   libère les autres. Arbitrage du 2026-10-11 : choix par
    #   l'organisateur seul, couleur dédiée.
    # 18.0.1.0.1 : la liste des plages de la rencontre suit l'ordre du calendrier et
    #   affiche les heures à la minute.
    # 18.0.1.0.2 : une plage suit la confidentialité de sa rencontre quand elle
    #   change après coup et quand elle y est rattachée par écriture (elle n'était
    #   copiée qu'à la création), jusque dans Nextcloud ; .pot et fr.po livrés
    #   avec le fr_CA.po.
    # 18.0.1.0.3 : choisir une plage ne retire plus les autres d'un agenda Google
    #   dont la synchro est archivée : l'appel partait
    #   directement au backend Google, sans la garde de la synchro.
    # 18.0.1.1.0 : les HEURES PROPOSÉES. Une contre-proposition reçue par
    #   courriel (iMIP COUNTER, le « Proposer un nouvel horaire » de Google
    #   Agenda), que bf_email_management lit, devient une plage retenue à
    #   l'heure ET à la durée proposées, sans invité, avec une note au fil et une
    #   activité « Répondre à la proposition » pour l'organisateur. Une boîte
    #   « Répondre » accepte (la rencontre y va en un geste, puis la boîte d'avis
    #   de bf_calendar_invite s'ouvre préremplie avec la note) ou refuse (plage
    #   libérée, courriel brandé à l'invité avec la note et un .ics
    #   METHOD:DECLINECOUNTER). Côté invité, la plage de l'heure que J'AI
    #   proposée à l'organisateur d'une invitation reçue, libérée quand il
    #   déplace la rencontre ou refuse.
    # 18.0.1.1.1 : une proposition qui tombe sur l'heure que la rencontre a
    #   DÉJÀ (l'organisateur l'a déplacée avant la lecture du courriel) ne pose
    #   plus de plage par-dessus ni d'activité « Répondre » : notée au fil, rien
    #   à trancher. La note du refus ne commence plus par une ligne vide.
    # 18.0.1.1.2 : la note « rien à répondre » sortait en anglais : son entrée de
    #   traduction n'avait pas le marqueur « #. odoo-python », sans lequel
    #   Odoo 18 ne lit pas une traduction de code.
    # 18.0.1.1.3 : la proposition que J'ENVOIE à l'organisateur part au gabarit
    #   de la marque, signée, l'heure écrite au format court avec le fuseau
    #   nommé (gabarit mail_template_counter_sent, appelé par
    #   bf_email_management 18.0.11.81.2). Elle partait nue, « 08:00 » sans
    #   fuseau. Les notes et la boîte « Répondre » écrivent l'heure « 15 h 30 ».
    # 18.0.1.1.4 : la boîte « Répondre » (bf.calendar.hold.answer) est fermée
    #   aux collègues par une règle globale sur create_uid, comme les autres
    #   assistants du dépôt.
    "version": "18.0.1.1.4",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": [
        "calendar",
        # Le statut Tentative et ses hachures dans la grille.
        "bf_calendar_invite",
        # La couleur libre d'un événement et sa règle automatique.
        "bf_color",
        # Porte bf.color.mixin sur calendar.event et le patch de la grille qui
        # lit `color_resolved` ; pousse aussi les plages vers Nextcloud.
        "calendar_nextcloud_sync",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/bf_color_rule.xml",
        "data/ir_cron.xml",
        "data/mail_proposal.xml",
        "views/calendar_event_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_calendar_hold/static/src/js/hold_popover.js",
            "bf_calendar_hold/static/src/xml/hold_popover.xml",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
