# Service agreements (`bf_agreement`)

A service agreement usually lives as a PDF produced outside the system: a word
processor file, or a script that types the clauses again for each client. Its
figures (rate, hours, notice, term) are then nowhere a machine can read them,
and what it promises (an invoice at go-live, a renewal notice, timesheets sent
to the client) is followed from memory. This module makes the agreement a
record.

## What it adds

**A clause catalogue** (Agreements > Configuration > Clause catalogue)

- Each article or paragraph is written once, with a heading, a category, a
  language and a version. Section titles (« Article 10: Term and termination »)
  open a group of clauses.
- A clause may use merge fields between double braces: `{{client}}`,
  `{{client_signatory}}`, `{{effective_date}}`, `{{hourly_rate}}`,
  `{{jurisdiction}}`... Numbers come in figures (`{{notice_days}}`) or in words
  as contracts write them (`{{notice_days_words}}` prints « ten (10) » in the
  agreement's language). The full list is under the text of each clause.
- Only administrators edit the catalogue: the contract text is a decision of
  the firm, not of each mandate.

**Agreement types**: an ordered set of clauses per kind of mandate
(professional services, with hosting, referral, amendment...). A clause can be
marked required for the type.

**The agreement**

- Client, signatory, project, type, language, and every term as a field:
  effective date, go-live date, term and renewal, non-renewal notice,
  termination notice, hourly rate, payment terms, acceptance period,
  non-solicitation, liability cap, insurance, judicial district. A new
  agreement starts with common values (termination notice of 10 business days,
  payment in 30 days, acceptance in 5 days, non-solicitation of 12 months,
  liability capped at 6 months of fees) and the judicial district set on the
  company: review them before sending.
- **Load the type's clauses** copies the catalogue text into the agreement.
  Editing the catalogue later never rewrites an agreement already drafted or
  signed.
- **Deviations are visible.** A clause whose wording differs from the
  catalogue text it was loaded from is flagged, counted in the list, and
  announced on the form. A negotiated change is never confused with a typo.
  Spacing and markup alone are not a deviation. *Restore the catalogue text*
  undoes one.
- **Schedule A**: scope lines, fixed fee, hours worked with a cap, hours worked
  without a cap, recurring service, each with hours, cap, rate, price and
  discount. The agreement totals the fixed-fee hours, the hours caps included
  (the most it allows without an amendment) and the amounts.
- **Mandate risk register**: risk, category, probability and impact (score and
  level), mitigation, who carries it, follow-up, next review, status, and
  whether a clause allocates it. It can be printed as a schedule.
- **A prepared PDF** can be attached when the document was produced elsewhere:
  it is then the document that goes to signature.

**The lifecycle**

Draft, sent for signature, signed, in force, ended (or cancelled).

- Sending refuses an agreement whose clauses use a merge field without a value
  on the agreement, and names the fields.
- **Once sent, what was offered is frozen**: the clauses, the scope lines and
  every term. Dates of the lifecycle, the risk register and the notes stay
  writable. A sent agreement returns to draft through an administrator; a
  signed one changes through an amendment. The status changes only through
  the buttons, and where a clause comes from (catalogue text, version,
  required) only through loading the agreement type, by RPC as well.
- **Putting it in force arms what it promises**, once, as activities for the
  responsible person: invoice the recurring service at go-live, decide the
  indexation and notify the client a month before the non-renewal notice
  deadline, send the first timesheets at the end of the first month when the
  agreement promises a monthly transmission. With Timesheets installed, it also fills the project's
  allocated hours from the scope lines, only when the project has none.

**The printed agreement**: parties, clauses, signature block, schedule A, risk
register.

- The parties are named the way the clauses name them. Set, on the company
  (Settings > Companies, Agreements tab), the legal name the firm signs under,
  the short name its clauses use (« hereinafter Example »), who signs its
  agreements and with which title. Each of them falls back on the company name
  or the contact's job position when empty.
- Each agreement starts with the company's signatory, and can name another one
  while it is a draft.
- The signature block gives, for each party, the name, the title, where and
  when it was signed, and the signature line.
- A section title is never left alone at the foot of a page: it moves to the
  next page with the clause under it.
- The firm's legal name and signatory are also merge fields:
  `{{company_legal_name}}`, `{{firm_signatory}}`, `{{firm_signatory_title}}`.

- The client is printed under its legal name when it differs from the
  contact's name (« 9999-0000 Québec inc., doing business as Example »): the
  agreement's *Client legal name*, else the contact's legal name when a module
  adds one, else its name. It is frozen when the agreement is sent. Merge
  fields `{{client_legal_name}}`, `{{client_registry}}`, `{{company_registry}}`.

**Scope, payments and schedules (18.0.1.3.0)**

- A capped or hourly line can carry a high estimate between its estimate and
  its cap; the schedule prints « 40 to 60 » hours.
- A *Share of sales* line pays a percentage of the net sales for a number of
  months. It enters no total, and feeds `{{revenue_share_percent}}`,
  `{{revenue_share_months}}` and `{{revenue_share_months_words}}`.
- A dated payment schedule (amounts, and a balance that settles the hours
  actually worked) is printed with the scope lines, frozen once sent, and arms
  one invoicing activity per installment when the agreement is put in force.
- Several schedules (A, B, C…): scope lines, a text, a separate document
  initialled by the parties, or a schedule to come by amendment. Each line
  prints in its schedule, or in the first scope schedule. Without schedules, a
  single schedule A as before. The order of precedence stays in the clauses.
- While the agreement is a draft, every page of the PDF carries a light
  diagonal « DRAFT: not valid for signature ». The signature request renders
  it once sent, so the client never signs a marked copy.

- 18.0.1.3.1: the risk category « Schedule » is now « Timeline », so that a
  scope line's schedule and the schedule form read « Annexe » in French; a
  migration fixes the translation already in the database.

**Elsewhere**: an Agreements button on the client and on the project.

## Bridges

Each installs itself when both of its modules are installed.

- `bf_agreement_process` (with Process maps): the client's process maps an
  agreement covers, and the process a risk threatens.
- `bf_agreement_sign` (with Electronic signature): send the agreement for
  signature from its form; the client's signature marks it signed.

## Not in this version

- A bridge to a client onboarding cockpit (« Agreement sent » and « Agreement
  signed » steps before the kickoff): it will be published with that cockpit.
- Annexing the firm's terms and privacy policy to the printed agreement.
- Electronic signature by the firm: *Send for signature* (`bf_agreement_sign`)
  invites the client's signatory only. The firm's signature block is printed
  with its signatory's name and title, and is signed by hand.
