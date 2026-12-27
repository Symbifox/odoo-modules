{
    "name": "Référencement du site web — blogue",
    "summary": "Le nom du blogue devient le titre de premier niveau (H1) de sa page d'index",
    "version": "18.0.1.0.0",
    "category": "Website/Website",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Référencement du site web — blogue
==================================

Pont entre le référencement du site web et le blogue d'Odoo. La page d'index
d'un blogue affiche son nom dans la bannière, mais dans un simple bloc : la page
n'a aucun titre de premier niveau (H1), et les moteurs de recherche n'y lisent
pas son sujet. Ce module fait de ce nom le H1 de la page, sans en changer
l'apparence.
""",
    "depends": ["bf_website_seo", "website_blog"],
    "data": [
        "views/website_blog_templates.xml",
    ],
}
