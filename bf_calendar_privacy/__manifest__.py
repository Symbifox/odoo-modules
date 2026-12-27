{
    "name": "Agenda — Consentement à l'enregistrement des invités",
    "summary": "Demander aux invités externes d'une rencontre s'ils acceptent "
               "qu'elle soit enregistrée : sur leur page d'invitation, et par "
               "une relance deux jours avant",
    # 18.0.1.0.0 : premier jet.
    # 18.0.1.1.0 : une rencontre synchronisée n'est plus écartée en
    #   bloc. Elle est concernée quand la synchro a lu son ORGANIZER
    #   (`x_sync_organizer`, calendar_nextcloud_sync 18.0.2.33.0) et que c'est
    #   l'organisateur interne lui-même. Une invitation acceptée dans un client
    #   d'agenda (bf_dav_server) est reconnue comme reçue par bf_calendar_invite
    #   18.0.7.7.0, qui lit aussi `x_imip_organizer`.
    # 18.0.1.2.0 : mode « avis et lien de refus », par société, éteint
    #   par défaut (`res.company.bf_recording_consent_mode`). L'invitation porte
    #   le texte de la version scellée de l'avis et le lien personnel de refus ;
    #   la page d'invitation offre les deux choix de refus et le retour sur un
    #   refus ; la trace de l'information est gardée sur l'invité ; l'accord
    #   implicite est consigné une fois la rencontre commencée ; le blocage se
    #   lit à un seul endroit (`bf_recording_blocked`,
    #   `bf_recording_block_lookup`) ; l'organisateur est avisé (notification,
    #   bandeau, rappel, refus de vive voix). En mode hérité, rien ne change.
    "version": "18.0.1.2.0",
    "category": "Services/Privacy",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    # Pont : il s'installe seul quand les deux côtés sont là, et l'agenda
    # fonctionne parfaitement sans lui. ⚠️ Sur une base existante,
    # `auto_install` ne pose rien tout seul : il faut un `-i`.
    "auto_install": True,
    "description": """
Agenda — Consentement à l'enregistrement des invités
===================================================

Le consentement à l'enregistrement d'une rencontre n'était demandé qu'aux
personnes qui réservent par la prise de rendez-vous. Les invités d'une
rencontre de l'agenda ne se faisaient rien demander, alors qu'un compte rendu
nomme souvent un participant externe qui n'a aucun consentement au dossier.

Au Canada, l'enregistrement exige le consentement d'une seule partie. Le
demander aux autres est une courtoisie, et la Loi 25 demande d'informer de la
collecte. Le module informe donc, offre de refuser, et ne bloque jamais rien :
un refus veut dire « pas d'enregistrement », jamais « pas de rencontre ».

Portée : les rencontres que l'organisation tient elle-même, organisées par un
usager interne actif. Une rencontre importée par une synchro (Nextcloud,
Google) n'est concernée que si la synchro a lu son organisateur et que c'est
cet usager : une invitation de client acceptée dans l'agenda ne doit pas
passer pour la nôtre. Une rencontre importée avant que la synchro lise
l'organisateur reste écartée.

Ce que le module fait
---------------------

1. **Sur la page d'invitation** de chaque invité externe
   (`/calendar/meeting/view?token=…`, le jeton est celui de l'invité), un bloc
   demande s'il accepte l'enregistrement. La réponse est consignée au registre
   des consentements, avec sa preuve (adresse, navigateur, version de l'avis),
   comme une réponse donnée sur la page publique du consentement.
2. **Deux jours avant la rencontre**, une demande de consentement part à
   chaque invité externe qui n'a encore rien répondu : le courriel de demande
   de `privacy_consent`, un par personne, chacun avec son propre lien.
   Interrupteur `bf_calendar_privacy.consent_auto_request`, fermé par défaut.

Qui est concerné
----------------

* Les rencontres que l'organisation tient elle-même. Une invitation REÇUE
  (`bf_calendar_invite` la reconnaît) est exclue : ses invités sont ceux de
  quelqu'un d'autre.
* Les invités externes seulement (`_bf_outside_guests` de
  `bf_calendar_invite`), qui n'ont pas décliné.
* On ne redemande jamais à quelqu'un qui a déjà répondu (accord valide,
  refus, retrait) ni à qui une demande est déjà en attente. Le consentement
  F-02 est général : une réponse vaut pour les rencontres suivantes.
* La relance respecte les préférences de contact : « ne pas contacter »,
  courriels de service refusés, et la liste noire en l'absence de fiche.
""",
    "depends": ["bf_calendar_invite", "privacy_consent"],
    "data": [
        "security/bf_recording_groups.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/ir_cron.xml",
        "views/calendar_invitation_templates.xml",
        "views/mail_body_templates.xml",
        "views/calendar_event_views.xml",
        "views/res_config_settings_views.xml",
    ],
}
