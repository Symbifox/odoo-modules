{
    "name": "Approvals - Meeting notes",
    # 1.0.1 : icône définitive. 1.1.0 : une approbation
    # partie compte parmi les sollicitations du compte rendu (bf_meeting 3.85.0).
    "version": "18.0.1.1.0",
    "category": "Productivity",
    "summary": "Ask the participants of a meeting, outside guests included, "
    "to approve its notes",
    "description": """
Approvals - Meeting notes
=========================

Bridge between Approvals and Meetings, installed automatically when both are.

- **"Request approval from participants" on meeting notes**: the request
  opens as a draft, with the participants as approvers and the notes as a
  PDF. Review, then send.
- **Everyone answers on the same text**: the PDF is fingerprinted when the
  request is sent. Notes corrected afterwards need a new round.
- **Follow-up from the notes**: a button shows where the approval stands.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_approval", "bf_meeting"],
    "data": ["views/meeting_record_views.xml"],
    "installable": True,
    "auto_install": True,
}
