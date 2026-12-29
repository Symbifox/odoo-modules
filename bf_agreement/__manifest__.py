{
    "name": "Service agreements",
    "version": "18.0.1.3.1",
    "category": "Services/Project",
    "summary": "Service agreements as records: versioned clause catalogue, terms as "
    "fields, scope lines with hours and rates, mandate risk register, "
    "obligations armed on signature",
    "description": """
Service agreements
==================

A service agreement stops being a PDF produced outside the system and becomes a
record whose figures other modules can read.

- **Clause catalogue**: each article or paragraph is a versioned clause, written
  once by the firm, with merge fields (client, notice, rate...).
- **Agreement types**: an ordered set of clauses per kind of mandate
  (professional services, with hosting, referral, IT supplier, amendment).
- **Terms as fields**: effective date, go-live date, term and renewal, notice,
  hourly rate, payment terms, liability cap, acceptance period,
  non-solicitation, jurisdiction, insurance.
- **Deviations are visible**: a clause edited in one agreement is flagged as
  overridden, so a negotiated change never looks like a typo, and a typo never
  passes for a negotiation.
- **Scope lines** (schedule A): fixed-fee, capped-hours and recurring lines with
  hours, caps and rates. Hours become data the project can read.
- **Mandate risk register**: probability, impact, score, mitigation, owner and
  status, kept alive for the whole mandate.
- **Obligations armed on activation**: invoice due at go-live, renewal notice
  before the end of the term, timesheet transmission when the agreement
  promises it.
- **Payment schedule and schedules**: dated installments that arm invoicing
  activities, several schedules (scope, text, separate document, to come),
  share-of-sales lines, high estimates.
- Locked once sent for signature; printable as a PDF, marked « draft » on
  every page while it is one.

Bridges install themselves when their other dependency is present: signature
(bf_sign), process maps (bf_process).
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["mail", "project"],
    "data": [
        "security/bf_agreement_security.xml",
        "security/ir.model.access.csv",
        "data/ir_sequence.xml",
        "report/agreement_report.xml",
        "views/agreement_clause_views.xml",
        "views/agreement_type_views.xml",
        "views/agreement_views.xml",
        "views/agreement_risk_views.xml",
        "views/res_partner_views.xml",
        "views/project_project_views.xml",
        "views/res_company_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": True,
}
