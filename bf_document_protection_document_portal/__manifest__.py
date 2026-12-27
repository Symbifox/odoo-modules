{
    "name": "BF Document Protection - Distributed documents portal",
    # 18.0.1.0.0: The document a distribution serves on
    #   the portal (/my/documents/<id>/document) leaves locked with the
    #   mandate's password when its project is a protected mandate.
    #   Its body written in Odoo is not shown on the page (/my/documents/<id>)
    #   to someone who is not an internal user: only its locked PDF.
    # 18.0.1.0.1: tests distribute a released version, as the "Distribute"
    #   button does (bf_document_portal 18.0.1.1.0 never serves the live
    #   draft body of a version in preparation). The locked PDF of the body
    #   follows the body the base serves (the distributed version's), never
    #   the attached file in its place; a test covers it.
    "version": "18.0.1.0.1",
    "category": "Productivity",
    "summary": "Distributed documents of a protected mandate leave the portal "
    "locked with its password",
    "description": """
Document protection: distributed documents on the portal
========================================================

bf_document_portal serves the document of a distribution (a policy, a
procedure) to its recipient: the PDF of its body written in Odoo, or the file
of its version. Without this bridge, it left in clear.

- the mandate is the distribution's project, else its document's;
- a PDF leaves locked under the e-mail attachments' type, as the files of the
  mandate's chatter on the portal (bf_document_protection_portal);
- a file that is not a PDF, or a signed PDF, leaves as it is and a note on
  the distribution names it once;
- a distribution whose project and document belong to two mandates, one of
  them protected, serves nothing;
- the body written in Odoo is not shown on the page: the reader downloads
  the locked PDF;
- internal users (an employee recipient) get the document as stored.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection_portal", "bf_document_portal"],
    "data": ["views/document_portal_templates.xml"],
    "installable": True,
    "application": False,
    "auto_install": True,
}
