{
    "name": "Jellyfin Server",
    "summary": "Connect Odoo to the organization's Jellyfin media server; the API "
               "key stays in Odoo and media are relayed in bounded byte ranges.",
    # 18.0.1.0.0 : Le serveur Jellyfin et son relais,
    #   tirés d'un module de salle d'attente pour servir à
    #   la fois l'écran de la salle d'attente et le lecteur des employés
    #   sans que l'un dépende de l'autre.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["base"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.model.access.csv",
        "security/jellyfin_security.xml",
        "views/jellyfin_server_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
