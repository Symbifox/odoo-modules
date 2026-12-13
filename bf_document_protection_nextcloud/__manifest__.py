{
    "name": "BF Document Protection - Nextcloud",
    # 18.0.1.0.0: Nothing of a protected mandate reaches the
    #   client's Nextcloud in clear: a PDF deposited from Odoo leaves locked
    #   with the mandate's password, by the profile of the « Nextcloud deposit »
    #   type. Here the type and the upload wizard of project documents; the
    #   registry export and the file browser have their own bridges.
    #   Also the guard
    #   Gen's tools ask before writing on Nextcloud (bf_nc_guard_deposit).
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "PDFs of a protected mandate leave locked when Odoo deposits "
    "them on Nextcloud",
    "description": """
Document protection: Nextcloud deposits
=======================================

A protected mandate's PDFs are locked when printed or e-mailed
(bf_document_protection). This bridge does the same when Odoo deposits a
file on Nextcloud:

- a document type **Nextcloud deposit** (the password, no watermark, nothing
  restricted) says how; without it, the default type does;
- the **upload wizard** of a project document (« Upload a new version »)
  sends a PDF of a protected mandate, or one written into a protected
  mandate's folder, locked with its password; the copy kept in Odoo stays
  in clear;
- a file that is not a PDF, or a PDF whose signature covers the whole file,
  is deposited as it is, and an internal note on the document names it;
- when a PDF cannot be protected, or no document type is left, nothing is
  deposited;
- tools that write on Nextcloud from outside Odoo (Gen's assistant) ask
  first, and receive the PDF locked, or a refusal: the password never
  leaves Odoo.

Two other bridges use it: the registry export to Nextcloud
(bf_document_protection_export_nextcloud) and the Nextcloud file browser
(bf_document_protection_nextcloud_browser).
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection", "bf_document_nextcloud_sync"],
    "data": [
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
