{
    "name": "Référencement du site web",
    "summary": "Réglages de référencement par site, sans mode développeur, et une passe "
               "mensuelle qui dit quoi corriger, page par page",
    "version": "18.0.2.2.0",
    "category": "Website/Website",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "description": """
Référencement du site web
=========================

Des réglages de référencement par site, sans mode développeur :

* exclusions du plan du site (un chemin seul, ou un chemin et ses sous-pages) :
  les pages restent en ligne, seul le plan du site cesse de les annoncer ;
* titres et descriptions traduisibles pour les pages sans champs de
  référencement (/terms, /appointment...) ;
* cartes de partage (Open Graph, Twitter) alignées sur le titre et la
  description de la page ;
* données structurées (JSON-LD) : l'entreprise sur l'accueil, un BlogPosting
  sur chaque billet ;
* reCAPTCHA différé au premier geste dans un formulaire, en option ;
* la langue par défaut du site pour tout visiteur dont ni l'adresse (/en/...)
  ni le choix du sélecteur de langue ne disent autre chose : la langue de son
  navigateur ne décide plus.

Une passe mensuelle lit le plan du site en HTTP, comme un robot de moteur de
recherche, et consigne des constats (description, titre, lien canonique,
hreflang, H1, texte de remplacement, liens morts...) que les concepteurs du
site corrigent ou acceptent avec un motif. Le responsable du référencement
reçoit après chaque passe une activité qui résume en une ligne ce qui reste à
faire.
""",
    "depends": ["website", "google_recaptcha", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "security/security.xml",
        "data/ir_cron.xml",
        "views/website_templates.xml",
        "views/website_seo_finding_views.xml",
        "views/website_seo_check_run_views.xml",
        "views/website_seo_settings_views.xml",
        "views/res_config_settings_views.xml",
        "wizard/website_seo_finding_accept_views.xml",
        "views/menus.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "bf_website_seo/static/src/js/recaptcha_deferred.js",
        ],
    },
}
