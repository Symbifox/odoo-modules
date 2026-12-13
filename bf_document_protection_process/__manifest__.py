{
    "name": "BF Document Protection - Process maps",
    # 18.0.1.0.0: The PDFs bf_process draws itself
    #   (reportlab, outside the report engine) leave a protected mandate locked
    #   by the profile of the « Process map » type: downloads, RPC exports,
    #   the client portal, the workshop QR pages; and the e-mails of a process
    #   map follow the e-mail attachment rules of bf_document_protection.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "Process map PDFs of a protected mandate leave with its "
    "password, watermark and restrictions",
    "description": """
Document protection: process maps
=================================

bf_process draws its PDFs itself (the map, one level, the workshop print,
the delta view, the deliverable), outside the report engine that
bf_document_protection protects. This bridge applies the same rule to them:

- a document type **Process map** (password, watermark, no modifying, like
  the default type) says how; without it, the default type does;
- the map of a **protected mandate** (its project) is locked when it is
  downloaded, exported through RPC or the client portal, and when the files
  of its steps are served on the workshop QR pages: one mandate per PDF,
  and a target process carries its current state's mandate too;
- the e-mails sent from a process map protect their PDF attachments like
  those of a project or a task (the « E-mail attachment » type);
- when the protection cannot be applied, or no document type is left,
  nothing is handed out.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection", "bf_process"],
    "data": [
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
