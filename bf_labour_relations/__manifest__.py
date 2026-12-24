{
    "name": "Labour Relations",
    "summary": "Certification, collective agreements, seniority, grievances and union dues, on the employer side as well as the union side",
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": True,
    "installable": True,
    "description": """
Labour relations
================

Odoo knows who works here. It does not know which agreement covers this
person, since when they have had seniority in their unit, or which time limit
is running on the grievance filed last week. This module adds that
half.

Nothing in Odoo Community deals with labour relations: `hr` knows the
person and the job position, never the unit that covers them.

What it adds
------------

* **The union** (`bf.labour.union`), backed by a partner: central labour body,
  local, contact persons.
* **The bargaining unit** (`bf.labour.unit`), held by a company, with its
  certification and the group of employees it covers. A group where each
  establishment is a separate company has as many units as
  establishments.
* **The agreement** (`bf.labour.agreement`) and its **articles**
  (`bf.labour.agreement.article`), each article carrying a *normalized topic*
  (wages, schedule, leave, seniority, discipline, grievance, posting,
  dues). This topic is what will make automation possible the day a
  payroll exists.
* **The unit membership** (`bf.labour.membership`), which holds **the unit
  seniority date**, and two deliberately separate statuses: *covered
  by the unit* and *union member*. They are not the same thing, and
  section 47 of the Labour Code is the reason.
* **The grievance** (`bf.labour.grievance`) and its **steps**
  (`bf.labour.grievance.step`), each step carrying its time limit from the
  agreement and its computed deadline. A grievance is lost on the calendar,
  not on the merits.
* **Dues**: one rule per agreement (`bf.labour.dues.rule`) that holds the
  fixed amount and the percentage together, and a remittance declared per
  period (`bf.labour.dues.remittance`).

What it does not do
-------------------

* **It does not compute payroll.** No payroll is installed, and the module
  assumes none. The wage clause is read, dues are declared and
  remitted. The day a payroll arrives, the normalized topics are already there
  to feed it.
* **It does not handle bargaining**: rounds, mandates, employer offers. A
  separate project.
* **It has nothing to do with a condominium's syndicate of co-owners**, which
  the `bf_property` suite already serves, nor with the corporate register,
  which `bf_corporate_governance` covers.
* **It does not take sides.** The base module describes the relationship; its
  vocabulary stays neutral, grieving party and respondent, because an employer
  grievance also exists. The two add-ons, employer and union, add fields and
  views to the same record, never a second grievance model.
""",
    "depends": [
        "hr",
        "mail",
    ],
    "data": [
        "security/labour_relations_security.xml",
        "security/ir.model.access.csv",
        "data/ir_sequence.xml",
        "views/union_views.xml",
        "views/unit_views.xml",
        "views/agreement_views.xml",
        "views/membership_views.xml",
        "views/grievance_views.xml",
        "views/dues_views.xml",
        "views/hr_employee_views.xml",
        "views/menuitems.xml",
    ],
}
