{
    "name": "Insurance coverage: document requests",
    # 18.0.1.0.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_insurance_document_request).
    "version": "18.0.1.0.1",
    "category": "Productivity",
    "summary": "Ask a partner for its certificate of insurance through a "
    "document request, and get a reminder to record it once received",
    "description": """
Insurance coverage: document requests
=====================================

Bridge between Insurance coverage and Document requests. Install it where both are
installed.

- *Ask for a certificate*, on a partner's Insurance tab and on a certificate
  received, prepares a document request for a proof of insurance, addressed to
  the partner. The request stays a draft: the user reviews it and sends it.
- When the partner has uploaded the certificate, the requester gets an activity
  to record and check it.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_insurance", "bf_document_request"],
    "data": [
        "views/views.xml",
    ],
    "installable": True,
    "auto_install": False,
}
