{
    "name": "Branding: Helpdesk Emails",
    "summary": "Rebrands the three ticket emails (assignment, stage change, closing) of the OCA helpdesk_mgmt module",
    "description": """
Branding: Helpdesk Emails
=========================

Installs itself where `bluefox_branding` and the OCA `helpdesk_mgmt` module meet. It rewrites
the three ticket emails (assignment, stage change, closing) in the brand, in French and in English.

`bluefox_branding` rewrote these templates itself up to its version 18.0.3.34.1.
On a database where that was done, the bridge rewrites nothing: a template changed
since its creation keeps its text.
""",
    "version": "18.0.1.0.0",
    "category": "Hidden",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "depends": ["bluefox_branding", "helpdesk_mgmt"],
    "data": [],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": True,
}
