{
    "name": "Labour Relations: employer side",
    "summary": "Obligations and reminders, posted seniority list, job postings and movements, remittance preparation, committee",
    "version": "18.0.1.2.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "description": """
Labour relations: employer side
===============================

The base module describes what the relationship **is**. This add-on carries
what the employer **must do**, and when.

What it adds
------------

* **Obligations** (`bf.labour.obligation`): what the agreement or the law
  imposes on the employer, with its deadline and its reminder. Sending the
  seniority list, posting a job within the time limits, convening the
  committee, remitting dues. A scheduled action posts the activity before the
  deadline, because an obligation nobody is warned about is a missed
  obligation.
* **The posted seniority list** (`bf.labour.seniority.list`), which is a
  **frozen snapshot**, not a view. That is the distinction that matters: ranks
  are contested against the list posted on a given date, not against today's
  state. A posted list is never rewritten.
* **Job postings and movements** (`bf.labour.posting`), with the job bids
  ranked by seniority **at the time of posting**. Regular posting, bumping,
  recall: three different doors to the same position.
* **Remittance preparation**: the agreement's dues rule is applied to an
  entered basis, line by line. The module does not guess the basis, it waits
  for it; what it guarantees is that the rule is applied uniformly.
* **The labour relations committee** (`bf.labour.committee`) and its
  meetings, because most agreements set how often it meets.

Without a union too
-------------------

The bargaining unit is **optional** on obligations, committees and postings:
the **company** then carries the scope. A non-unionized employer records its
legal obligations there (posting of labour standards, harassment policy, pay
equity), its health and safety committee and its internal postings, without
inventing a unit. The seniority list and the dues remittance remain specific
to a unit.

What it does not do
-------------------

* It does not create a second grievance model. The grievance lives in the
  base module, and both sides read the same case.
* It does not compute payroll. The dues basis is entered; it is the rule that
  is applied, not the wage that is produced.
""",
    "depends": [
        "bf_labour_relations",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/employer_security.xml",
        "data/ir_cron.xml",
        "views/obligation_views.xml",
        "views/seniority_list_views.xml",
        "views/posting_views.xml",
        "views/committee_views.xml",
        "views/dues_remittance_views.xml",
        "views/menuitems.xml",
    ],
}
