{
    "name": "Approvals - Document versions",
    "version": "18.0.1.0.1",  # 1.0.1 : icône définitive
    "category": "Productivity",
    "summary": "Ask colleagues and outside guests to approve a document "
    "version before it is approved or published",
    "description": """
Approvals - Document versions
=============================

Bridge between Approvals and Documents - Multi-party approval, installed
automatically when both are.

- **"Request approval" on a document version**: the request opens as a
  draft, with the version's approvers and its file already in place. Add
  outside guests, then send.
- **The version waits for the request**: while its latest approval request is
  not approved, the version is neither approved nor published.
- **On the same file**: an approval counts only for the file it was given.
  If the version's file changed since, the version waits for a new round.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_approval", "bf_document_approval"],
    "data": ["views/document_version_views.xml"],
    "installable": True,
    "auto_install": True,
}
