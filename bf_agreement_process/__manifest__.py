{
    "name": "Service agreements and process maps",
    "version": "18.0.1.0.1",
    "category": "Services/Project",
    "summary": "Link a service agreement to the client's process maps it covers, "
    "and a mandate risk to the process it threatens",
    "description": """
Service agreements and process maps
===================================

Installs itself when both Service agreements and Process maps are installed.

- **Processes covered** on the agreement: the client's maps that the mandate
  works on, offered from the client's own maps;
- an **Agreements** button on a process map, to see which mandates cover it;
- a risk of the register can name the **process it threatens**, chosen among
  the processes the agreement covers.

The other direction, from a step of the firm's own onboarding map to the
agreement, needs no code: add a resource to the step that points to the
agreement types.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_agreement", "bf_process"],
    "data": [
        "views/bf_agreement_views.xml",
        "views/bf_process_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
