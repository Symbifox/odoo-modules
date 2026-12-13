{
    "name": "BF Document Protection - Registry export to Nextcloud",
    # 18.0.1.0.0: the copy of the registry deposited on Nextcloud carries the
    #   PDFs of a protected mandate's documents locked with its password, and
    #   their fingerprint follows the protection, so that turning it on or
    #   renewing the password deposits a locked copy again. Needs
    #   bf_document_export 18.0.1.1.5 (the manifest names each file's
    #   document).
    "version": "18.0.1.0.0",
    "category": "Services/Project",
    "summary": "A protected mandate's documents reach Nextcloud locked when "
    "the registry is exported there",
    "description": """
Document protection: registry export to Nextcloud
=================================================

The registry export (bf_document_export) deposits a copy of the policies and
procedures on Nextcloud (bf_document_export_nextcloud). With this bridge, the
documents of a protected mandate (a project whose document protection is on)
reach Nextcloud locked:

- every PDF of such a document (the document, its archived versions) is
  locked with the mandate's password, by the profile of the « Nextcloud
  deposit » document type;
- the deposit compares a fingerprint that includes the protection: turning
  it on, renewing the password or changing the type writes the document
  again, locked; an unchanged document is not written again;
- the document's text rendered by Odoo (sections in HTML, record in JSON)
  is not deposited; a file the user provided that is not a PDF (a Word
  body) is deposited as it is, and an internal note on the document names
  it;
- when a PDF cannot be protected, or no document type is left, the
  document is not deposited, and what Nextcloud holds of it is kept.

The ZIP kept in Odoo, and downloaded from it, is not changed.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_document_protection_nextcloud", "bf_document_export_nextcloud"],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": True,
}
