# -*- coding: utf-8 -*-
{
    "name": "Échéancier : porte Hébergement",
    # 18.0.1.0.1 : séquence 1, en tête de Maintenance pour de bon (à 5, elle
    #   tombait à égalité avec « Maintenance windows », départagée par l'id).
    "version": "18.0.1.0.1",
    "category": "Productivity",
    "summary": "L'échéancier dans le menu Hébergement > Maintenance",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    # S'installe dès que les deux modules sont là. ⚠️ Sur une base où ils le
    # sont déjà, il faut un -i explicite : auto_install ne joue qu'au moment
    # où l'une des dépendances s'installe.
    "auto_install": True,
    "depends": ["bf_echeancier", "hosting_management"],
    "description": """
Échéancier : porte Hébergement
==============================

Un seul menu : **Hébergement > Maintenance > Échéancier**, qui ouvre le même
écran que **Projet > Échéancier**.

Pourquoi un module à part : l'échéancier lit la maintenance d'hébergement
quand elle est là, mais ne l'exige pas. Un menu sous Hébergement, lui, a
besoin de ce module pour exister. Le mettre dans ``bf_echeancier`` rendrait
l'hébergement obligatoire chez tous les locataires.
""",
    "data": [
        "views/menus.xml",
    ],
}
