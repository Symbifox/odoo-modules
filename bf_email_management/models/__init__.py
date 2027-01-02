from . import bf_email_autoconfig
from . import bf_email_oauth
from . import bf_email_account
# Identités d'expédition — _inherit bf.email.account, donc après lui.
from . import bf_email_identity
from . import bf_email
from . import bf_email_dashboard
from . import bf_email_rule_condition
from . import bf_email_auto_log
from . import bf_email_absence
from . import bf_email_rule
# Surface RPC de l'action cliente « Boîte de réception » — _inherit bf.email.
from . import bf_email_thread_mute
from . import bf_email_image_sender
from . import bf_email_unsubscribe
from . import bf_email_awaiting
from . import bf_email_gestes
from . import bf_email_subscriptions
from . import bf_email_gen
from . import bf_email_conversations
from . import bf_email_search
# Les adresses de chaque courriel, et « les courriels de cette fiche ».
from . import bf_email_contact
from . import bf_email_inbox
# Mobile API layer — must load after bf_email (it _inherit's it).
from . import bf_email_mobile_device
from . import bf_email_mobile_device_dav
from . import bf_email_mobile_send
from . import push_transport
from . import popup_transport
from . import bf_email_mobile
from . import bf_email_extension
from . import bf_email_navigateur
from . import bf_email_cadre_navigateur
from . import calendar_alarm_manager
from . import calendar_attendee
from . import calendar_event
from . import calendar_recurrence
from . import bf_calendar_reminder_ack
# Mode « ne pas déranger ». Après l'accusé de rappel :
# la file de retenue emprunte sa clé stable. Consulté par
# popup_transport et calendar_alarm_manager, à l'exécution seulement.
from . import bf_dnd
# inherit_account_move / inherit_project_task / inherit_res_partner ont été
# retirés en 18.0.8.2.0 : ils surchargeaient `name_search` sous le drapeau de
# contexte `bf_email_reroute_search`, que seule l'ancienne liste déroulante du
# sorcier de re-routage posait. Le sélecteur `bf_chatter_target` ne passe plus
# par `name_search` sur la cible : les trois surcharges étaient devenues mortes.
# Groupes de destinataires. Avant le composeur : celui-ci
# référence le modèle dans un Many2many.
from . import bf_recipient_group
from . import mail_compose_message
from . import mail_message
# Garde de routage : une réponse qui vise une rangée de la boîte est
# redirigée vers le dossier du fil. Voir mail_thread.py.
from . import mail_thread
from . import mail_notification
from . import mail_scheduled_message
from . import onboarding_onboarding
from . import res_config_settings
from . import res_partner
from . import res_users
from . import ir_mail_server
from . import owner_guard_parents
# Signaler un pourriel (après bf_email et bf_email_account, dont il hérite).
from . import bf_email_report
# Les anciens courriels retenus à l'ingestion.
from . import bf_email_held
# Registre des Message-ID de l'INBOX, que le miroir lit au lieu du serveur.
from . import bf_email_imap_index
# « Traité » sans attendre le serveur IMAP.
from . import bf_email_writeback_pending
from . import bf_email_suivi
# Les envois automatiques dans l'historique d'un contact. En dernier :
# il surcharge `_mobile_filter_sql` (bf_email_mobile) et `mail.mail`.
from . import bf_email_avis
# Le rattrapage des en-têtes bruts (après bf_email).
from . import bf_email_entetes
# Le dépôt IMAP des avis qu'on ne reçoit plus par courriel.
from . import bf_email_depot
# Le bruit et sa revue hebdomadaire. En dernier : il surcharge
# `_inbox_folder_defs`, `_inbox_row`, `inbox_run_action` et `action_unhandle`.
from . import bf_email_noise
# « À répondre » qui veut dire quelque chose, « Clients en attente ».
# Après bf_email_noise : surcharge aussi `_inbox_folder_defs`.
from . import bf_email_attente
# Carte d'invitation dans l'aperçu (surcharge `inbox_get_body`).
from . import bf_email_invitation_carte
# Appariement approuvé depuis un appareil déjà apparié.
from . import bf_email_pairing_request
# La marque des crons, que les gardes de bf.email lisent au lieu de `request`.
from . import ir_cron
# Le ruban de la boîte dans la fiche d'un courriel.
from . import bf_email_form_ribbon
