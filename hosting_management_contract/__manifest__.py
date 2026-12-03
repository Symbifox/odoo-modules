{
    "name": "Hosting Management: Contracts",
    "summary": "Links a hosted service to the contract that bills it (OCA contract module)",
    "description": """
Hosting Management: Contracts
=============================

Installs itself where Hosting Management and the OCA `contract` module meet. It adds
the Contract field to the hosted service, the button that opens the linked contract,
and the contract column of the full export template.

These three pieces lived in `hosting_management` up to its version 18.0.2.68.9.
They moved here so that Hosting Management installs without `contract`. The field
keeps its name and its column: no data moves.
""",
    "version": "18.0.1.0.0",
    "category": "Services",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["hosting_management", "contract"],
    "data": [
        "views/hosting_service_views.xml",
        "data/hosting_export.xml",
    ],
    "pre_init_hook": "pre_init_hook",
    "installable": True,
    "application": False,
    "auto_install": True,
}
