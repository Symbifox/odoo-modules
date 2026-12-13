{
    "name": "BF Document Protection - Nextcloud file browser",
    # 18.0.1.0.0: What the Nextcloud file browser sends
    #   for a protected mandate (from its records, or into its folder) leaves
    #   with its PDFs locked with the mandate's password.
    "version": "18.0.1.0.0",
    "category": "Services/Project",
    "summary": "A protected mandate's PDFs leave locked when the Nextcloud "
    "file browser sends them",
    "description": """
Document protection: Nextcloud file browser
===========================================

The Nextcloud file browser (bf_nextcloud_browser) sends files from Odoo to
Nextcloud. With this bridge, what it sends for a protected mandate
(bf_document_protection) leaves with its PDFs locked with the mandate's
password, by the profile of the « Nextcloud deposit » document type:

- a file sent from a record of a protected mandate (the project, a task, a
  project document...), dropped in a folder or copied from its chatter;
- a file that lands in the Nextcloud folder of a protected mandate, whoever
  sends it and from wherever (top-bar panel, standalone browser, a contact,
  a project sharing the client's folder). The deepest project folder
  decides; an open project with its own subfolder sends in clear.

A file that is not a PDF, or a PDF whose signature covers the whole file,
is sent as it is, and an internal note names it. A PDF that cannot be
protected is not sent: the upload fails, or the copy reports it among the
pieces that failed. The attachment kept in Odoo stays in clear.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection_nextcloud", "bf_nextcloud_browser"],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": True,
}
