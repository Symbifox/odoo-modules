{
    "name": "Insurance coverage: service agreements",
    # 18.0.1.0.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_insurance_agreement).
    "version": "18.0.1.0.1",
    "category": "Productivity",
    "summary": "The insurance a service agreement requires, compared with the "
    "company's policies in force, and the certificate to give the client",
    "description": """
Insurance coverage: service agreements
======================================

Bridge between Insurance coverage and Service agreements. Install it where both are
installed.

- An agreement states the insurance it requires as a requirement profile, frozen
  with its other terms once it is sent.
- The agreement shows what the company's policies in force miss against it.
- When the agreement comes into force, a certificate to obtain from the broker
  is prepared for the client, with an activity.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_insurance", "bf_agreement"],
    "data": [
        "security/ir.model.access.csv",
        "views/views.xml",
    ],
    "installable": True,
    "auto_install": False,
}
