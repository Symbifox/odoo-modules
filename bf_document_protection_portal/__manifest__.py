{
    "name": "BF Document Protection - Portal",
    # 18.0.1.0.0: The files of a protected mandate's project
    #   or task that the portal serves (chatter, task page, project sharing,
    #   « download all », link with an access token) leave locked with the
    #   mandate's password, as the e-mail attachments do.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "PDFs of a protected mandate served on the portal leave locked "
    "with its password",
    "description": """
Document protection: portal
===========================

A portal user (a client, or whoever holds a link with an access token) reads
the chatter of a project or a task and downloads its files. Without this
bridge those files left in clear, whatever the mandate's protection.

- every file of a **protected mandate's project or task**, and of the
  messages of their chatter, served by Odoo's file routes to someone who is
  not an internal user (portal user, anonymous holder of a link): the task
  page of the portal, the chatter, project sharing, « download all »;
- a PDF leaves **locked** under the document type of the e-mail attachments
  (« E-mail attachment »: the mandate's password, no watermark): the same
  files, to the same client, as the e-mails of the mandate, under the same
  password;
- a file that is not a PDF, or a PDF whose signature covers the whole file,
  leaves as it is, and a note on the project or the task names it once;
- a PDF already locked leaves as it is; a PDF that cannot be read is not
  served;
- internal users still get the file as stored, and nothing changes for an
  open mandate.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection", "portal"],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": True,
}
