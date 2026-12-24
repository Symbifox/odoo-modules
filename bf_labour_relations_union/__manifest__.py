{
    "name": "Labour Relations: union side",
    "summary": "Membership cards, dues received and reconciliation, meetings and votes, stewards and release time, the grievance as seen by the grieving party",
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "description": """
Labour relations: union side
============================

The counterpart of the employer add-on. The base module describes what the
relationship **is**; this one carries what the union **does**.

What it adds
------------

* **Membership cards** (`bf.labour.card`), with signature, withdrawal and
  rejoining. A person leaves and comes back; the history remains, because it
  is what answers “since when has this person been a member”.
* **Dues reconciliation** (`bf.labour.dues.receipt`): what the union
  received, against what the employer declared it remitted. **The difference
  is the interesting number**, and it is the model's only reason to exist.
* **Meetings and votes** (`bf.labour.assembly`, `bf.labour.assembly.vote`).
  🔴 The right to vote follows MEMBERSHIP, never coverage: it is the exact
  mirror of dues, which follow coverage and never membership. The two
  statuses of the base module serve opposite purposes here, and that is why
  there are two.
* **Stewards and their release time** (`bf.labour.delegate`), with the hours
  provided by the agreement and the hours taken.
* **The grievance as seen by the grieving party**: mandate, contact person,
  decision to refer to arbitration. Fields on the base module's grievance,
  never a second grievance.

What it does not do
-------------------

* It does not duplicate the grievance. Both sides read the same case,
  otherwise they stop talking about the same thing.
* It does not compute dues. It records what was received and compares it to
  what the employer declares.
""",
    "depends": [
        "bf_labour_relations",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/union_security.xml",
        "views/card_views.xml",
        "views/assembly_views.xml",
        "views/delegate_views.xml",
        "views/dues_receipt_views.xml",
        "views/grievance_views.xml",
        "views/menuitems.xml",
    ],
}
