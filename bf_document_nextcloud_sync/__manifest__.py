{
    "name": "Document Nextcloud Sync",
    "summary": "Synchronisation documents Odoo-Nextcloud via WebDAV",
    # 18.0.1.6.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.6.1: la traduction française retrouve ses accents (« modifié », « Vérification »,
    #   « téléversé »…), rechargée en écrasant à la montée, nom du travail planifié compris.
    # 18.0.1.6.2: typographie de la traduction française : une espace avant le deux-points, « ex. »,
    #   et des coquilles (« ID de fichier Nextcloud », « Archivé », « Connexion réussie. »,
    #   nom du travail planifié).
    # 18.0.1.7.0 (non publiée) et 18.0.1.7.1: le travail planifié compare le CONTENU d'un dossier (un PROPFIND
    #   depth=1, puis le nom, la taille et l'etag de chaque enfant) au lieu de l'etag
    #   du dossier, qui bouge à tout geste dans l'arbre — une copie sortante comprise.
    #   Il n'ouvre plus de version brouillon : il pose une to-do qui NOMME ce qui a
    #   bougé et laisse la même trace au fil du document. L'empreinte est rangée
    #   dans le MÊME geste que l'etag — travail,
    #   bouton « Rafraîchir », assistant de téléversement — et effacée quand le
    #   chemin change; un dossier vide n'est plus pris pour un listage coupé, ni un
    #   dossier lu vide pour un dossier vide; l'alerte est posée AVANT l'écriture et
    #   la to-do ne peut plus emporter la note au fil; l'état de la configuration
    #   porte un seul message à quatre nombres, et « error » n'est rendu que si tous
    #   les documents ont erré.
    # 18.0.1.7.1: les assistants ne se lisent que par leur auteur (publié dès
    #   18.0.1.6.4).
    "version": "18.0.1.7.1",
    "category": "Services/Project",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "application": False,
    "installable": True,
    "depends": [
        "project_knowledge_matrix",
        "bf_onboarding_base",
    ],
    "external_dependencies": {
        "python": ["cryptography", "defusedxml", "requests"],
    },
    "data": [
        # Security
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        # Wizard
        "wizard/document_nc_upload_wizard_views.xml",
        # Views
        "views/nextcloud_document_config_views.xml",
        "views/project_document_views.xml",
        "views/project_views.xml",
        "views/res_config_settings_views.xml",
        "views/menu.xml",
        # Data
        "data/nextcloud_sync_cron.xml",
        "data/bf_onboarding.xml",
    ],
}
