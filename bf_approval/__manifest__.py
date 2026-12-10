{
    "name": "Approvals",
    "version": "18.0.1.1.2",  # 1.1.2 : point final dans le courriel du code (le deux-points ne prenait pas son espace en français) ; 1.1.1 : icône définitive
    "category": "Productivity",
    "summary": "Ask several people, inside or outside the company, to approve "
    "any record, and follow who has answered without a spreadsheet",
    "description": """
Approvals
=========

Making sure everyone agrees with a document, meeting notes or a decision
usually ends up in a spreadsheet: one row per person, a column for the answer,
another for the date, and someone who chases the late ones. This module keeps
that table in Odoo, next to the record being approved.

- **An approval request on any record**: a document version, meeting notes, a
  quote... An administrator chooses the models where "Request approval"
  appears in the Action menu.
- **Approvers are contacts**: colleagues with an account, or outside guests
  who have none.
- **Outside guests answer through a personal link**, without an account: an
  email brings them to a page in their language, in the company's colours,
  with the document and its fingerprint. Optionally, a code emailed to them
  confirms that it is them. Reminders go out a few days apart until they
  answer.
- **Each person gives their own answer**: "Approve" or "Request changes" with a
  reason. No one answers for someone else, and an answer given is kept.
- **A request for changes does not stop the round**: everyone still answers;
  the request stays unapproved as long as a request for changes stands. To
  start over, a new round copies the approvers.
- **What was approved is frozen**: an attached file is fingerprinted (SHA-256)
  when the request is sent.
- **One table for everything**: who still has to answer, on what, since when,
  and what is overdue. Colleagues get an activity in their to-do list.
- **A lock for other modules**: a host model can refuse a step (publish,
  close) until its latest request is approved.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["mail", "bf_onboarding_base"],
    "data": [
        "security/bf_approval_security.xml",
        "security/ir.model.access.csv",
        "data/ir_sequence.xml",
        "data/mail_templates.xml",
        "data/ir_cron.xml",
        "views/approval_answer_views.xml",
        "views/approval_request_views.xml",
        "views/approval_line_views.xml",
        "views/approval_target_views.xml",
        "views/menus.xml",
        "views/approval_link_templates.xml",
    ],
    "installable": True,
    "application": True,
}
