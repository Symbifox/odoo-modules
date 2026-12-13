{
    "name": "BF Document Protection - Timelines",
    # 18.0.1.0.0: The timeline PDF bf_gantt draws itself
    #   (reportlab, outside the report engine) leaves a protected mandate locked
    #   by the profile of the « Timeline » type: download, attachment, portal;
    #   and the e-mails of a standalone plan follow the e-mail attachment rules.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "Timeline PDFs of a protected mandate leave with its password, "
    "watermark and restrictions",
    "description": """
Document protection: timelines
==============================

bf_gantt draws its PDF itself, outside the report engine that
bf_document_protection protects. This bridge applies the same rule to it:

- a document type **Timeline** (password, watermark, no modifying, like the
  default type) says how; without it, the default type does;
- the timeline PDF of a **protected mandate** (a project, or a standalone
  plan whose referenced project is protected) is locked when it is
  downloaded, attached to the record, or opened on the portal;
- PNG, SVG, Excel and MS Project files are not PDFs: they leave as before;
- the e-mails sent from a standalone plan protect their PDF attachments like
  those of a project or a task (the « E-mail attachment » type);
- when the protection cannot be applied, or no document type is left,
  nothing is produced.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection", "bf_gantt"],
    "data": [
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
