# License MIT - see README.md for full license text.
{
    "name": "Gestion d'hébergement",
    "summary": "Gérer les services d'hébergement pour les clients avec suivi de versions et facturation",
    # 18.0.2.63.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.2.63.1: fenêtres de maintenance annoncées aux clients
    #   (hosting.maintenance.window), lues par l'avis et la page d'état.
    # 18.0.2.63.2: la fusion de contacts refuse, hors gestionnaire d'hébergement, de faire
    #   changer de client des services d'hébergement.
    # 18.0.2.64.0: destinataires hébergement par client (`hosting_recipient_ids`) : qui
    #   reçoit les avis de maintenance et, avec un compte portail, voit la page d'état ;
    #   l'avis de maintenance porte le lien de la page quand elle est publiée.
    # 18.0.2.65.0: la date de l'avis dans la langue du destinataire ; le paragraphe du lien
    #   d'état marqué pour être retiré à l'envoi ; sans le groupe hébergement, on ne change
    #   plus le courriel d'un destinataire nommé et on ne le fusionne plus.
    # 18.0.2.66.0: couverture des sauvegardes : une attente écrite par service
    #   (`backup_expectation`, motif obligatoire pour toute exemption), un statut
    #   croisé non stocké, le snapshot rattaché au service par le conteneur
    #   observé, les destinations inconnues du watchdog enregistrées « à
    #   reconnaître », et une tuile qui compte des services au lieu de dépôts.
    #   Seuil commun : `hosting.backup_stale_hours`.
    # 18.0.2.67.0: demander une sauvegarde maintenant depuis la fiche d'un service
    #   (`hosting.backup.request`). Odoo n'exécute rien et ne transmet aucune
    #   commande : il écrit une demande, et un agent minuté sur l'hôte vient la
    #   chercher puis résout lui-même quel script lancer, dans une table en dur.
    #   Jeton propre à ces deux routes, distinct de celui des rapports.
    # 18.0.2.67.1: le drapeau « demandée à la main » était posé dans la route de
    #   rapport ZIP et non dans celle de restic, la seule que l'agent appelle.
    # 18.0.2.68.0: la surveillance dit ce qu'elle MESURE. `health_kind` gagne `docker`
    #   (l'état du conteneur) et `container_agent` (la fraîcheur du dépôt de l'agent) ;
    #   `last_health_status` gagne `no_data` et `unknown` ; `health_coverage` (calculé,
    #   stocké) dit si une fiche est éprouvée, aveugle ou exemptée ; `health_exempt` et son
    #   motif obligatoire ; la route de dépôt de l'agent de conteneurs et ses cinq champs ;
    #   une tuile qui compte les services sans sonde au lieu de les noyer dans un taux.
    #   🔴 « Sans relevé » ne vaut plus « en ligne » : un service jamais sondé affichait
    #   100 % de disponibilité, un chiffre qui ne mesurait rien. Migration fournie : le
    #   calcul est STOCKÉ, donc Odoo ne le refait pas parce que le code a changé.
    # 18.0.2.68.1: les disponibilités d'une fenêtre sans relevé rendaient `None`, que le
    #   sérialiseur XML-RPC d'Odoo refuse : tout lecteur XML-RPC du tableau de bord tombait
    #   en faute, pendant que le navigateur, en JSON-RPC, acceptait `null`. Rendu `False`,
    #   qui se sérialise, se lit comme faux en JavaScript, et reste distinct de « zéro ».
    # 18.0.2.68.3: priorité de poussée ntfy par service (`health_ntfy_priority`, « par
    #   environnement » par défaut), et `Ntfy.send()` accepte un sujet : une panne de
    #   service client et un relevé quotidien n'ont plus à arriver au même endroit.
    # 18.0.2.68.4: garde d'adressage des assignés. Le repli ne choisit plus jamais un
    #   compte archivé, un compte portail ni un compte de service, et le défaut de
    #   `hosting.service.user_id` ferme le générateur : la route publique de
    #   provisionnement tourne en `env(user=1)` et créait des services dont le responsable
    #   était l'uid 1.
    # 18.0.2.68.5: le constat d'une sonde de conteneur porte le DÉTAIL déposé par
    #   l'agent. L'alerte poussée coupe le constat à quatre-vingts caractères : un compte
    #   de messages en attente placé après la phrase ne sortait jamais du téléphone, et
    #   l'opérateur apprenait qu'il faut regarder sans apprendre quoi. Et le vert de
    #   vivacité seule n'affirme plus que « rien n'est connu de ce qu'il sert » : l'agent
    #   lit la file des relais de courrier et dépose son compte dans ce même détail.
    # 18.0.2.68.10: le lien au contrat (champ, bouton, ligne d'export) sort
    #   dans le pont hosting_management_contract : la gestion d'hébergement
    #   ne dépend plus de `contract` (OCA, AGPL-3). Même champ, même colonne.
    # 18.0.2.69.0: témoin de la fraîcheur des images publiées (`health_kind`
    #   « oci_image »). Une chaîne de publication d'images peut rester gelée des
    #   semaines sans que rien ne le dise : `systemctl show` rend « succès » d'une
    #   unité déchargée, `is-enabled` rend « enabled » d'une minuterie arrêtée. La
    #   sonde ne juge donc pas la chaîne : elle lit l'ARTEFACT qu'elle produit, l'âge
    #   de construction que chaque image déclare dans son registre, sans en tirer
    #   aucune. Aucune voie ne rend « en ligne » faute de mesure, et un registre
    #   illisible se replie sur le dernier relevé complet. Une sonde qui lève ne
    #   tue plus la passe de santé : le service est porté à « on ne sait pas ».
    # 18.0.2.69.1: `oci_last_attempt_at` entre dans la vue : l'horloge qui explique
    #   la cadence de la sonde n'était lisible nulle part.
    # 18.0.2.69.2: l'anti-battement d'une sonde par dépôt compte des RELEVÉS
    #   distincts de l'agent, et non des contrôles : un seul relevé malade relu par
    #   trois contrôles faisait partir une alerte. Une alerte faite de services
    #   seulement dégradés ne dit plus « hors ligne ».
    # 18.0.2.69.3: une ligne de sauvegarde PARTIELLE ne compte plus comme une
    #   réussite. L'exécution passe en 'partial' (et non plus 'warning', titré
    #   « tous les backups réussis »), ce qui déclenche aussi l'alerte ntfy.
    # 18.0.2.69.4: l'alerte ntfy d'une exécution partielle NOMME le service et son
    #   erreur.
    # 18.0.2.69.5: tirets cadratins retirés de commentaires. Aucun changement de
    #   comportement.
    # 18.0.2.69.6: les assistants ne se lisent que par leur auteur (règles de
    #   propriétaire, publiées seules en 18.0.2.68.9).
    # 18.0.2.70.0: rejoint la lignée des installations. La sortie du contrat,
    #   publiée seule en 18.0.2.68.10, y est déjà ; s'y ajoutent les 18.0.2.69.x.
    # 18.0.2.71.0: licences à renouvellement automatique (`auto_renew`). Le digest
    #   des expirations les écarte tant que leur date n'est pas dépassée de plus
    #   de 14 jours ; passé ce délai, elles reviennent comme « Renewal not
    #   recorded ».
    # 18.0.2.71.9: le tableau de bord additionne un cumul horaire des relevés de
    #   santé au lieu de relire trente jours de brut, et garde votre dernier calcul
    #   quelques minutes (réglage).
    # 18.0.2.73.0: l'alerte et le rétabli ntfy des services partagent une
    #   séquence (chaque avis remplace le précédent et dit l'état entier) ; les
    #   filigranes des synchros passent en SQL, hors du cache de get_param.
    "version": "18.0.2.73.0",
    "category": "Services",
    'website': 'https://symbifox.com',
    "author": "Les services de consultation Blue Fox, Inc.",
    'license': 'Other proprietary',  # Odoo requires LGPL-3 or proprietary for Community modules
    "application": True,
    "installable": True,
    "depends": [
        "base",
        "mail",
        "contacts",
        "project",
        "account",
        "project_knowledge_matrix",
        "bluefox_branding",
        "bf_color",
    ],
    "data": [
        # Security
        "security/hosting_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        # Data
        "data/hosting_sequence.xml",
        "data/mail_activity_type.xml",
        "data/hosting_cron.xml",
        "data/hosting_voip_cron.xml",
        "data/hosting_export.xml",
        "data/hosting_digest_template.xml",
        "data/hosting_cron_update.xml",
        "data/hosting_server_data.xml",
        "data/hosting_software_extended.xml",
        "data/hosting_maintenance_template_data.xml",
        "data/hosting_backup_email_template.xml",
        "data/hosting_client_email_templates.xml",
        "data/hosting_accepted_http_code_data.xml",
        "data/hosting_domain_data.xml",
        "data/hosting_audit_cron.xml",
        # Views
        "views/hosting_software_views.xml",
        "views/hosting_software_version_views.xml",
        "views/hosting_service_tag_views.xml",
        "views/hosting_server_views.xml",
        "views/hosting_update_log_views.xml",
        "views/hosting_health_check_views.xml",
        "views/hosting_health_daily_snapshot_views.xml",
        "views/hosting_maintenance_schedule_views.xml",
        "views/hosting_maintenance_window_views.xml",
        "views/hosting_maintenance_template_views.xml",
        "views/hosting_service_views.xml",  # Must come after maintenance_schedule (references action)
        "views/hosting_dashboard_views.xml",
        "views/hosting_digest_views.xml",
        "views/hosting_backup_repository_views.xml",
        "views/hosting_backup_request_views.xml",
        "views/hosting_backup_snapshot_views.xml",
        "views/hosting_backup_views.xml",
        "views/hosting_saas_backup_views.xml",
        "views/hosting_domain_views.xml",
        "views/hosting_dmarc_report_views.xml",
        "views/hosting_audit_log_views.xml",
        "views/hosting_security_event_views.xml",
        "views/hosting_endpoint_views.xml",
        "views/hosting_endpoint_group_views.xml",
        "views/hosting_license_views.xml",
        "views/hosting_saas_reading_views.xml",  # inherits the license view: must come after it
        "views/hosting_voip_did_views.xml",
        "views/hosting_voip_cdr_views.xml",
        "views/hosting_voip_transaction_views.xml",
        "views/project_views.xml",
        "wizards/hosting_license_import_wizard_views.xml",
        "views/res_partner_views.xml",
        "views/res_config_settings_views.xml",
        "views/hosting_menu.xml",
        "data/bf_color_rules.xml",
    ],
    "demo": [
        "demo/hosting_demo.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "hosting_management/static/src/js/hosting_dashboard.js",
            "hosting_management/static/src/xml/hosting_dashboard.xml",
            "hosting_management/static/src/js/secret_key_field.js",
            "hosting_management/static/src/xml/secret_key_field.xml",
        ],
    },
}
