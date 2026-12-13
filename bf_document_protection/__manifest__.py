{
    "name": "BF Document Protection",
    # 18.0.1.0.0: a random password per mandate (the project), overridable
    #   per document type; a protection profile per type (encryption,
    #   watermark, restrictions) applied under the report engine.
    # 18.0.2.0.0: model renamed bf.document.protection.type.
    # 18.0.2.1.0: Show displays the mandate's passwords, with a note.
    # 18.0.2.2.0: the PDFs an e-mail of a project or a task carries
    #   (attached or turned into download links): a type « E-mail attachment »,
    #   password only; files that are not PDFs, and signed PDFs, leave as they
    #   are with a note on the record.
    # 18.0.2.3.0: a PDF signed over the whole file AND restricted by
    #   an owner password only is a signed PDF (left as it is, with a note):
    #   it was rewritten, and its signature broken (pdf_tools read no
    #   signature of an encrypted PDF). Such a PDF whose integrity code
    #   (PDF 2.0 MAC) no longer matches is unreadable (refused): it was taken
    #   for one that needs a password, and left in clear.
    "version": "18.0.2.3.0",
    "category": "Productivity",
    "summary": "Password, watermark and restrictions on the PDFs of a "
    "mandate, by document type",
    "description": """
Document protection
===================

A consulting mandate produces documents that should not travel in clear:
reports, minutes, quotes, questionnaire results. Agreeing on a password with
each client and typing it on every file does not last.

- **One password per mandate** (the project), drawn at random when its
  protection is turned on. It can be typed by hand instead, renewed, and
  replaced for a given document type.
- **Document types**, each with its protection profile: encryption,
  watermark (mandate, who printed, when), no copying, no modifying, printing
  allowed or not. The default type covers the reports of projects and tasks;
  any other report (quotes, minutes, project documents…) is protected once a
  type lists it, and then follows the mandate of its project.
- **Applied under the report engine**: print buttons, portal, and the PDFs
  an e-mail template attaches. AES-256 (PDF 2.0).
- **And to the PDFs an e-mail carries**, when it leaves a project or a task
  of a protected mandate: files attached by hand, PDFs already in the
  chatter, and the links of the body that serve a file (they serve a
  protected copy). They follow the « E-mail attachment » type: the password,
  no watermark. A file that is not a PDF, or a PDF with an intact signature,
  leaves as it is, and a note on the record names it.
- **Never in clear by mistake**: when the protection cannot be applied,
  printing stops with an error.
- **Nothing changes on install**: protection is off on every project until a
  manager turns it on, or the company turns it on for new projects.
- Survey responses carry no project: their PDFs keep the password of their
  survey (bf_survey_export).
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["project"],
    "external_dependencies": {"python": ["reportlab"]},
    "data": [
        "security/ir.model.access.csv",
        "security/bf_document_protection_security.xml",
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
        "views/project_project_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
