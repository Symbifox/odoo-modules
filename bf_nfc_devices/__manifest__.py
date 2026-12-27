{
    "name": "Pastilles NFC : appareils appariés",
    "version": "18.0.1.0.1",
    "category": "Technical",
    "summary": "Les pastilles apparaissent dans « Mes appareils », avec les autres",
    "description": """
Pastilles NFC : appareils appariés
==================================

Un pont, et rien d'autre. Il ajoute le registre d'appareils des pastilles à la
page « Mes appareils », pour que la révocation vive à un seul endroit.

Sans lui, l'application des pastilles s'apparie très bien, mais son téléphone
n'apparaît nulle part dans la liste des appareils : on ne peut pas le révoquer
depuis le site, seulement se déconnecter depuis le téléphone. Deux gestes qui
prétendent la même chose sans faire la même chose sont une trappe.

Il s'installe tout seul dès que les deux modules sont là, et il n'existe pas
autrement : ni ``bf_nfc`` ni ``bf_devices`` ne dépend de l'autre.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_nfc", "bf_devices"],
    "installable": True,
    "application": False,
    "auto_install": True,
}
