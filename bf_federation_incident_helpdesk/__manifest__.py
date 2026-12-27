{
    "name": "Federation: instant ticket, helpdesk bridge",
    # 18.0.1.0.2: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.0.3 : un message rejoué n'est noté qu'une fois au billet ; l'adresse de la
    #   personne est normalisée avant d'être cherchée ou écrite.
    "version": "18.0.1.0.3",
    "category": "Productivity",
    "summary": "On the IT provider's side, each instant ticket a client sends becomes a helpdesk "
               "ticket, one per distinct error, and its progress goes back to whoever reported it",
    "description": """
Federation: instant ticket, helpdesk bridge
===========================================

Installed by itself where both the instant ticket and the helpdesk are.

* **One ticket per distinct error**: a report whose fingerprint matches an open
  ticket from the same client joins it, with a note, instead of opening another.
* **The team is chosen per client**, on the peer. A team with automatic triage
  queues the ticket for it on creation, like any other ticket.
* **The contact is the person who reported it**, found or created inside the
  client's own organisation, never matched against another client's contacts.
* **The ticket's number and stage go back** to the person who reported it, and
  every stage change after that.
* **What the person writes on their report** afterwards lands on the ticket.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_federation_incident", "helpdesk_mgmt"],
    "data": [
        "security/ir.model.access.csv",
        "security/incident_helpdesk_security.xml",
        "data/helpdesk_channel.xml",
        "views/federation_peer_views.xml",
        "views/helpdesk_ticket_views.xml",
        "views/federation_incident_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
