{
    "name": "BF Import courriel (.eml)",
    # 18.0.1.5.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    "version": "18.0.1.5.1",
    "category": "Productivity/Email",
    "summary": "Importer des fichiers .eml dans le chatter Odoo",
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'LGPL-3',
    "depends": ["mail", "bf_onboarding_base", "bf_chatter_target"],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "wizard/mail_import_wizard_views.xml",
        "data/bf_onboarding.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_mail_import/static/src/js/chatter_import_patch.js",
            "bf_mail_import/static/src/xml/chatter_import_patch.xml",
        ],
    },
    "application": False,
    "installable": True,
}
