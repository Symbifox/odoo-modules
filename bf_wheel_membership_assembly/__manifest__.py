# -*- coding: utf-8 -*-
{
    "name": "Roue de fortune : la présence à une assemblée",
    "version": "18.0.1.0.1",
    "category": "Association",
    "summary": "Le code QR de la roue note aussi la présence d'un membre à l'assemblée",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "application": False,
    "installable": True,
    "auto_install": True,
    "depends": ["bf_wheel", "bf_membership_assembly"],
    "data": [
        "views/bf_wheel_views.xml",
    ],
    "description": """
Roue de fortune : la présence à une assemblée
=============================================

Le pont entre la roue de fortune et l'assemblée des membres. Une roue qui tire
parmi les personnes présentes peut nommer une assemblée : un membre connecté à
son compte qui scanne le code QR de la roue est alors noté « sur place » à la
liste des votants, en plus d'entrer sur la roue.

Qui compte à l'assemblée
------------------------
Seule une personne connectée qui est la personne qui vote d'une ligne de la
liste (le membre lui-même, ou le délégué votant d'une organisation membre) est
notée présente. Une personne sans compte, ou dont le compte ne figure pas à la
liste, compte pour le tirage seulement : un nom donné à la porte ne prouve pas
qu'on est membre.

Ce que le code QR ne touche pas
-------------------------------
Une ligne déjà notée sur place ou à distance, et une procuration, ne changent
pas : la personne qui a donné sa procuration s'adresse au secrétariat pour
voter elle-même. Une assemblée close, annulée ou encore en brouillon ne reçoit
rien. Chaque présence notée par le code se trace au fil de l'assemblée.

Le retrait
----------
Quand l'animation retire une inscription de la roue, la présence que CE code
avait notée à l'assemblée revient à « Absence ». Une présence notée par le
secrétariat, elle, ne bouge pas.
""",
}
