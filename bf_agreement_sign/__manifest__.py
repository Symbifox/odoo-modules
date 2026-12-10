{
    "name": "Service agreements signed with bf_sign",
    "version": "18.0.1.0.1",
    "category": "Services/Project",
    "summary": "Send a service agreement for electronic signature, and mark it "
    "signed when the client signs",
    "description": """
Service agreements signed with bf_sign
======================================

Installs itself when both Service agreements and Electronic signature are
installed.

- **Send for signature** on a draft agreement: it checks the agreement as
  « Mark as sent » does (clauses or prepared PDF, no merge field left without a
  value), marks it sent, and opens the signature request. The document is the
  prepared PDF when one is attached, otherwise the printed agreement.
- The signer offered is the client's signatory, or the client when there is
  none.
- When every signer has signed, the agreement becomes **signed** on its own,
  dated from the signature. It is not put in force: that stays a decision,
  since it arms the obligations and the project's hours.
- A refusal is recorded on the agreement, which stays sent.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_agreement", "bf_sign"],
    "data": [
        "security/bf_agreement_sign_security.xml",
        "views/bf_agreement_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
    "uninstall_hook": "uninstall_hook",
}
