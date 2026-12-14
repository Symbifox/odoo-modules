{
    "name": "SMS & Calls",
    "summary": "Messagerie SMS/MMS live via VOIP.ms + archivage de SMS et journaux d'appels Android",
    # 18.0.5.26.0 : le contenu d'un SMS archivé
    #   ne se réécrit plus hors superutilisateur (un co-usager de la ligne
    #   partagée réécrivait le corps) ; une pièce MMS ne s'ajoute qu'à ses
    #   propres messages et ne se modifie plus ; l'endpoint de poussée ne se
    #   reprend au nom d'un autre usager qu'avec les clés du même abonnement, et
    #   un abonnement désactivé se réactive ; l'empreinte de dédoublonnage vaut
    #   par fil (UNIQUE(thread_id, message_hash)) : le même SMS reçu par deux
    #   personnes n'est plus avalé chez la deuxième. Hors
    #   superutilisateur, un SMS ne se crée que dans ses propres fils (un
    #   co-usager forgeait un SMS « reçu » dans le fil de la propriétaire), et
    #   `push_subscribe` dit au client qu'il a été refusé. 18.0.5.25.0 n'a
    #   jamais été publiée.
    # 18.0.5.26.1: le bouton SMS du systray ne retient plus l'affichage du client web : ses appels
    #   partent sans être attendus dans onWillStart. Loin du serveur,
    #   chaque aller-retour en chaîne retardait l'écran demandé.
    # 18.0.5.27.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.5.27.1: le manifeste PWA et les erreurs VOIP.ms suivent la langue
    #   du lecteur.
    # 18.0.5.27.3: la recherche « Rattacher » sous une bulle garde la saisie.
    # 18.0.5.27.4: un fil d'appel se rattache au contact dont la fiche porte le
    #   numéro formaté (« 418 555-0101 » : l'ilike sur dix chiffres ne le
    #   trouvait jamais), seulement s'il y en a UN (ou l'entreprise dont c'est le
    #   standard) ; la fiche contact montre ses appels (bouton « Appels ») ; la
    #   montée rattache les fils restés sans contact.
    # 18.0.5.27.6: l'import des MMS par un usager SMS qui n'est pas gestionnaire
    #   rattache de nouveau la pièce à sa partie. Odoo 18.0.20261124 contrôle
    #   l'écriture sur la cible quand seul res_id change, et le rattachement
    #   tombait en silence. Une partie qui échoue ne laisse plus de pièce
    #   orpheline, et le bilan la compte.
    # 18.0.5.27.9: les assistants ne sont lisibles que par leur auteur.
    # 18.0.5.28.0: un fil sans fiche prend le nom que lui donnent les carnets
    #   personnels de son propriétaire (bf_dav_server, s'il est installé).
    # 18.0.5.29.0: un texto entre deux lignes de l'instance se livre en local
    #   (VOIP.ms répondait « success » et ne le livrait jamais).
    # 18.0.5.30.0: le webhook écarte un jeton « {MEDIA} » non remplacé et la
    #   montée répare les faux MMS ; la poussée vers les appareils part après
    #   le commit, dans un fil à elle, sans retenir la réponse du webhook.
    # 18.0.5.30.1: un MMS livré en local respecte les plafonds de l'appli
    #   (3 pièces, 1 Mo chacune, 2 Mo en tout, aucune vide) et se refuse avant
    #   tout archivage ; deux lignes ne portent plus le même numéro écrit
    #   autrement (UNIQUE(did_normalized)), et la synchro des lignes VOIP.ms les
    #   retrouve sur ce numéro. La Messagerie web affiche le motif d'un envoi
    #   refusé.
    # 18.0.5.30.2: les destinataires proposés à un nouveau message viennent des
    #   fiches ET des carnets personnels, numéros toujours en chaîne.
    # 18.0.5.31.0: le bouton SMS du systray ouvre la messagerie dans un
    #   panneau ajustable (40 à 100 %, poignée, Échap, pleine page), comme le
    #   bouton Courriels ; menu « Toujours en panneau / Toujours en pleine
    #   page », retenu par navigateur et par usager, défaut de la base dans
    #   Paramètres SMS. Pleine page sur téléphone. Le brouillon d'un fil se
    #   garde à la frappe, par usager ; les brouillons d'avant, sans usager,
    #   sont retirés.
    # 18.0.5.32.0: la montée installe le pont optionnel des carnets
    #   (bf_sms_dav) là où bf_dav_server est installé et où l'arbre le porte.
    # 18.0.5.33.0: la société. Une ligne appartient à une société (par défaut
    #   la société principale de son propriétaire, un gestionnaire SMS la
    #   change) ; ses fils, messages, pièces MMS et rattachements la suivent.
    #   Règles multi-sociétés globales : le sélecteur de société filtre la
    #   Messagerie, gestionnaire compris ; un fil importé sans ligne reste sans
    #   société (visible partout, sous les règles de propriétaire). L'appli
    #   mobile et XML-RPC voient toutes les sociétés de l'usager. Le
    #   propriétaire et les usagers partagés d'une ligne doivent avoir sa
    #   société. Le journal d'appels n'est pas touché. Pré-migration en SQL.
    # 18.0.5.34.0: dans la liste et la fiche des conversations, « Non lus » et
    #   « Messages » (colonnes, lignes en gras, filtre « Non lus », bouton
    #   « Messages ») ne comptent que les messages que l'usager peut lire sous
    #   les sociétés cochées, comme la Messagerie ; les agrégats stockés de
    #   tout le fil restent pour le code. Ces deux colonnes ne se trient plus
    #   (calcul non stocké). La montée installe le pont optionnel du clavier
    #   (bf_softphone_dav) là où bf_softphone et bf_dav_server sont installés
    #   et où l'arbre le porte. La règle multi-sociétés du fil garde son sens
    #   et change de forme : la feuille « un de ses messages est d'une société
    #   cochée » passe par le champ non stocké message_company_ids (une
    #   requête par lot de fils) au lieu de message_ids.company_id, qu'Odoo
    #   évaluait en Python message par message à chaque lecture d'un fil.
    # 18.0.5.34.1: les suggestions de destinataires se coupent après leur tri
    #   sans accents (en collation C, « Éric » était coupé après « Zoé »),
    #   fiches et cartes de carnet ; la synchro des lignes cherche hors des
    #   règles et laisse la ligne d'une société qu'on ne voit pas, au lieu de
    #   tomber sur UNIQUE(did). Le nom tiré des carnets ne dépend plus de
    #   l'ordre physique de la table (ORDER BY id).
    "version": "18.0.5.34.1",
    "category": "Tools",
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'Other proprietary',
    "application": True,
    "installable": True,
    "depends": [
        "base",
        "mail",
        "project",
        "bf_onboarding_base",
        "bf_chatter_target",
    ],
    "external_dependencies": {
        "python": ["defusedxml", "requests", "pywebpush"],
    },
    "post_init_hook": "post_init_hook",
    "data": [
        "security/sms_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "report/sms_paperformat.xml",
        "report/sms_report_templates.xml",
        "wizard/import_wizard_views.xml",
        "wizard/post_to_task_wizard_views.xml",
        "views/sms_thread_views.xml",
        "views/sms_link_views.xml",
        "views/sms_message_views.xml",
        "views/call_views.xml",
        "views/sms_dashboard_views.xml",
        "views/menu_views.xml",
        "views/sms_device_views.xml",
        "views/sms_line_views.xml",
        "views/res_config_settings_views.xml",
        "views/sms_messenger_views.xml",
        "views/project_task_views.xml",
        "views/res_partner_views.xml",
        # Data
        "data/sms_nc_watch_cron.xml",
        "data/voipms_poll_cron.xml",
        "data/bf_onboarding.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_sms_archive/static/src/js/sms_dashboard.js",
            "bf_sms_archive/static/src/xml/sms_dashboard.xml",
            "bf_sms_archive/static/src/messenger/messenger.js",
            "bf_sms_archive/static/src/messenger/messenger.xml",
            "bf_sms_archive/static/src/messenger/messenger.scss",
            "bf_sms_archive/static/src/systray/sms_panel.js",
            "bf_sms_archive/static/src/systray/sms_systray.js",
            "bf_sms_archive/static/src/systray/sms_systray.xml",
            "bf_sms_archive/static/src/systray/sms_systray.scss",
        ],
    },
}
