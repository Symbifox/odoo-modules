# Employee Experience (`bf_employee_experience`)

The benefits catalogue: who is entitled to what, who actually uses it, and what
it costs.

## The problem

Odoo knows who works here. It does not know what that person is entitled to,
whether they use it, or what it costs.

The two Odoo tools that would serve retention best are out of reach on Community:
`hr_appraisal` is `uninstallable` under OEEL-1, and the salary-package configurator
is not in the image. This module does not replace them. It covers the benefit,
its eligibility, its usage and its cost.

One observation shaped the whole design: the catalogue mechanics already exist
elsewhere, on the wrong axis. `bf.gamification.reward` carries a "Benefit"
category and a full claim cycle, but it unlocks on XP that is **earned**. A
benefit is granted because someone is **entitled** to it. The two can coexist;
they do not replace each other.

## The five models

| Model | What it carries |
|---|---|
| `bf.ex.benefit` | the benefit: category, supplier, validity, one of three cost models |
| `bf.ex.eligibility.rule` | entitlement expressed as readable criteria, never as a raw domain |
| `bf.ex.entitlement` | the resolved right, computed by rule or granted by hand |
| `bf.ex.usage` | who used it, when, at what real cost |
| `bf.ex.claim` | the request, for benefits that require approval |

## Design rules

**A rule is an AND; the rules of one benefit are an OR.** A criterion left empty
constrains nothing. To cover two employment types, write two rules.

**Criteria are ticked, never written as an Odoo domain.** A domain is more
powerful and cannot be explained. Someone contesting their entitlement must be
able to hear why they do not have it, and `criteria_summary` states the rule in
one sentence.

**The rule computes the right; it does not replace it.** A right can be granted
by hand, with a mandatory written reason and the name of whoever granted it. The
cron never touches a manual right: the exception negotiated at hiring is exactly
what it must not undo.

**A lost right is closed, not deleted.** Without an end date, "what was she
entitled to last March" has no answer. A closure dated today still covers today.

**A confirmed usage line is frozen.** It belongs to the date it happened. The
note stays editable; the figures do not.

**The gateway to a claim is the entitlement**, not a points balance. With no open
right on the day of the request, it does not go through.

**A usage without a right is not blocked, it is flagged.** Blocking it would hide
the anomaly; flagging puts it in front of whoever administers the plan.

## Seniority requires `hr_contract`

⚠️ `hr.employee` carries `departure_date` and `departure_reason_id` but **no
arrival date**. `first_contract_date` belongs to `hr_contract` (LGPL-3, and so is
its whole dependency chain). Without it, neither seniority, nor median seniority,
nor turnover can be computed.

A person with no contract therefore has no known seniority and passes no
seniority criterion: an unknown seniority does not open a right.

## Who reads what

The usage register says things about a person's health: employee assistance
programme, insurance, sick leave. It is read by **the person concerned and by the
benefits administration** (`hr.group_hr_user`), never by the direct manager nor by
the rest of the company.

The catalogue itself is visible in full to all staff, with each person's
eligibility shown. "After a year you will be entitled to it" cannot be said if the
benefit is hidden. Its counters (entitled, users, take-up rate, cost) summarise the
whole register, which an ordinary employee cannot read: outside the benefits
administration they are zero and hidden, along with the eligibility rules, so the
list and the form open for everyone (18.0.1.1.1). Before, they raised an access
error on the rules for ordinary staff; computed on one's own lines, they would
have been wrong anyway. The take-up rate is on a 0 to 100 scale, like every rate
of the family, and is no longer shown through Odoo's percentage widget, which
multiplied it by a hundred.

No new groups: the two from `hr` already describe the roles.

## The six indicators

Take-up rate per benefit, cost per benefit, cost per person, median seniority,
turnover rate, and the list of benefits nobody uses.

`bf.ex.indicator` stores one reading **per month and per company**. A turnover
rate is not a number, it is a number over a period.

⚠️ The cost of a departure carries a **method**, not a sum. Real components and a
percentage of annual salary estimate the same thing; adding them would count the
same departure twice.

## The cost of a departure (18.0.1.1.0)

`bf.ex.departure.policy` holds one method per company, and the monthly reading
creates a `bf.ex.departure` line per person who left (voluntary, involuntary from
Odoo's dismissal reason, or regretted, in the sense of ISO/TS 30421). Three
methods, never added together: **real components** (notice and severance for an
involuntary departure, recruitment, training, supervision, interim, plus an
estimated ramp-up of the replacement), **a percentage of annual salary** by salary
band, or **hybrid** (measured direct costs, indirect estimated as a percentage).
The result is a range: the low end is what is measured, or the direct part; the
high end adds the estimated indirect part.

The cost of one departure is deduced from a salary, so nothing is shown for a
single person. The indicator sums departures over **twelve rolling months**, and
shows no amount below a minimum of departures, never fewer than three. The method
and the departure lines are reserved to HR managers (`hr.group_hr_manager`), who
already read contracts. Archived leavers still count in headcount and turnover:
Odoo's departure wizard archives the employee, and the turnover rate used to read
zero.

The amounts themselves (low, high, and per departure) are reserved to HR managers
too, on the model and in the views (18.0.1.1.2): the minimum hides a month taken
alone, but not the difference between two consecutive months, and the rolling sum
of a month with a single departure minus that of the month before gives that
departure's cost, hence a salary. An HR officer still sees the counts and whether
the amount is withheld.

## The starter catalogue

The module would install onto an empty screen. `_load_starter_catalogue()` creates
ten benefits that are common in Quebec, with their rules: group insurance after
three months, group RRSP after a year, assistance programme, floating days, remote
work, training budget, mobile phone, transit, fitness, and family-obligation leave.

It loads from the menu **Catalogue > Load a starter catalogue**, and automatically
in a demo database. Same method in both cases: one list to keep up to date. The
call is idempotent and never overwrites a benefit that is already present, even a
modified one.

The starter rules use only criteria available everywhere: seniority, employment
type, or nothing. None can depend on a department or a job position that might not
exist at a given installation.

## Bulk import is already there

"Bulk CSV import" needs no code: Odoo's native importer works on any model. To
load a usage history, first export three `bf.ex.usage` lines to get the headers,
then re-import. Lines arrive as drafts; they are confirmed in bulk afterwards.

## The satellites

| Module | What it adds |
|---|---|
| `bf_employee_experience_expense` | an approved expense becomes a confirmed usage, at real cost. Auto-installs with `hr_expense` |
| `bf_employee_experience_dashboard` | take-up tile and a count of benefits nobody claims. Auto-installs with `bf_dashboard` |
| `bf_employee_experience_digest` | a "Benefits" section in the daily digest. Auto-installs with `daily_todo_digest` |
| `bf_employee_experience_health` | allergies and food allergies, declared by each person, with an anonymous catering list |
| `bf_employee_experience_privacy` | purpose, retention rule, and the anonymised aggregate that survives destruction. Auto-installs with `privacy_consent` |
| `bf_employee_experience_health_privacy` | a separate regime for allergies: express consent, destruction on departure |

## Destroying without losing the measurement

The usage register is what lets you say "we pay for this and nobody takes it".
Destroyed at term, it cannot be reconstituted, and the company loses the
measurement along with the personal data. Yet it only needs the measurement.

`bf_employee_experience_privacy` keeps, per benefit and per year, the number of
distinct people, the number of usages, the cost and the take-up rate. No names.
And it enforces the order: a campaign targeting a usage line whose year has not
been aggregated **raises**, destroying nothing and certifying nothing.

## What it does not do

* No measurement of lived experience. That is `bf_employee_experience_pulse`,
  which keeps the invitation register and the answer register apart, flushes
  answers in shuffled batches, and withholds a score below three respondents and
  a written comment below five. Mixing the two in one model is how an
  "anonymous" survey ends up joinable back to a person.

## Tests

118 tests across the family, 57 of them on the base module. Fresh install from an
empty database, views loaded under a real account for each role (never uid 1,
which has no groups), and parity between declared columns and
`information_schema` with zero missing.

Every access rule that masks carries a **counter-proof**: its domain is replaced
by `[(1, '=', 1)]` and the test verifies that the leak appears. Without it, a
green test would not say whether that rule is what masks.

```
odoo -d <database> -u bf_employee_experience --test-enable \
     --test-tags /bf_employee_experience --stop-after-init --http-port=8180
```

## Version 18.0.1.1.3

The *Used by* (« S'en servent ») and uptake columns of the benefits list get an
explicit width: an integer column is narrow by default, and its label was cut
off even on a wide screen.

## Licence

Business Source License 1.1. Each published version converts to LGPL-3.0-or-later on its
Change Date, four years after its release. See `LICENSE`.
