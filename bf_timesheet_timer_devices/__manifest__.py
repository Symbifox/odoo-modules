{
    "name": "Chronomètre : appareils appariés",
    "version": "18.0.1.0.0",
    "category": "Technical",
    "summary": "Les téléphones du chronomètre apparaissent dans « Mes appareils », avec les autres",
    "description": """
Chronomètre : appareils appariés
================================

Un pont, et rien d'autre. Il ajoute le registre d'appareils de Symbifox
Chronomètre à la page « Mes appareils », pour que la révocation vive à un seul
endroit.

Sans lui, l'application s'apparie très bien, mais son téléphone n'apparaît nulle
part dans la liste des appareils : on ne peut pas le révoquer depuis le site,
seulement se déconnecter depuis le téléphone. Deux gestes qui prétendent la même
chose sans faire la même chose sont une trappe.

Il s'installe tout seul dès que les deux modules sont là, et il n'existe pas
autrement : ni ``bf_timesheet_timer_mobile`` ni ``bf_devices`` ne dépend de
l'autre.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_timesheet_timer_mobile", "bf_devices"],
    "installable": True,
    "application": False,
    "auto_install": True,
}
