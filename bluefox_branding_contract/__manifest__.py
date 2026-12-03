{
    "name": "Branding: Contract Emails",
    "summary": "Rebrands the two contract emails (contract sent, contract changed) of the OCA contract module",
    "description": """
Branding: Contract Emails
=========================

Installs itself where `bluefox_branding` and the OCA `contract` module meet. It rewrites
the two contract emails (contract sent, contract changed) in the brand, in French and in English.

`bluefox_branding` rewrote these templates itself up to its version 18.0.3.34.1.
On a database where that was done, the bridge rewrites nothing: a template changed
since its creation keeps its text.
""",
    "version": "18.0.1.0.0",
    "category": "Hidden",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "depends": ["bluefox_branding", "contract"],
    "data": [],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": True,
}
