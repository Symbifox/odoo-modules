{
    "name": "Federation: instant ticket",
    # 18.0.1.0.1: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.0.2 : chaque côté n'écrit que le sien (la carte sur le miroir reçu, le billet sur le
    #   rapport envoyé) ; le fournisseur de la société active ; la page sans requête ni ancre ;
    #   les chefs de projet ne créent plus de rapport à la main.
    "version": "18.0.1.0.2",
    "category": "Productivity",
    "summary": "An error on a managed instance becomes a ticket at its IT provider in one click: "
               "« ⚡ Instant ticket with X » in the error dialog",
    "description": """
Federation: instant ticket
==========================

When Odoo shows an error to someone on a managed instance, the error dialog
offers **« ⚡ Instant ticket with X »**, X being the IT provider this instance
has designated. One click, and the report travels to the provider through the
signed federation channel.

* **No provider is built in.** The provider is a federation peer the instance
  paired with and ticked as "our IT provider". Any IT service company running
  its own Symbifox can be that peer.
* **Opt-in, off by default**, one provider per company, and crashes only
  unless the administrator also opens warnings (validation, access refused).
* **What travels is what the dialog already showed**, minus what looks like
  personal data: e-mail addresses, long numbers, postal codes, the values a
  database constraint quotes back. The message and stack are capped.
* **Delivered on the spot** when the provider answers; otherwise it waits in
  the federation outbox and leaves as soon as the provider is back.
* **Repeats don't pile up**: the same error from the same person within ten
  minutes is the same ticket, and a person can send at most twenty an hour.
* **The ticket's progress comes back**: the provider's ticket number and stage
  reach the person who reported it, in their inbox.
* On the provider's side, `bf_federation_incident_helpdesk` turns each report
  into a helpdesk ticket (one per distinct error) on the team chosen for that
  client; without it, reports land in a list and notify the peer's contact.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_federation", "web"],
    "data": [
        "security/ir.model.access.csv",
        "security/federation_incident_security.xml",
        "views/federation_incident_views.xml",
        "views/federation_peer_views.xml",
        "views/federation_incident_menu.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_federation_incident/static/src/**/*",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
