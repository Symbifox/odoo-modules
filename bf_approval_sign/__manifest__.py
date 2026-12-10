{
    "name": "Approvals - Signature",
    "version": "18.0.1.0.1",  # 1.0.1 : icône définitive
    "category": "Productivity",
    "summary": "Let outside guests answer an approval request by signing the "
    "document with Sign, each on their own copy",
    "description": """
Approvals - Signature
=====================

Bridge between Approvals and Sign, installed automatically when both are.

- **A second way for outside guests to answer**: on each request, "How
  approvers answer" offers "Outside guests sign the document" next to the
  light page of Approvals.
- **One signature request per outside guest**: signing approves their line;
  declining to sign records a request for changes, with the reason given. A
  refusal stays on that person's line: the others still answer.
- **The same document**: the signature request carries the PDF fingerprinted
  when the approval request was sent. A signature on anything else is not
  counted.
- **Follow-up in one place**: the approvers list shows where each signature
  stands; "Send the link again" chases the signature request.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_approval", "bf_sign"],
    "data": [
        "data/ir_cron.xml",
        "views/approval_request_views.xml",
    ],
    "installable": True,
    "auto_install": True,
}
