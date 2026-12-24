# Labour relations (`bf_labour_relations`)

Odoo knows who works here. It does not know which agreement covers this
person, since when they have had seniority in their unit, or which time limit
is running on the grievance filed last week.

Nothing in Odoo Community deals with labour relations: `hr` knows the
person and the job position, never the unit that covers them. This module adds
that half, and nothing else.

## The base module and its two add-ons

This module is the **base**. It describes what the relationship *is*, and both
sides read it the same way. Two add-ons build on it:

* **employer side**: obligations and reminders, posted seniority list,
  job postings and movements, remittance preparation, labour relations
  committee;
* **union side**: membership cards, dues received, meetings and votes,
  stewards and release time.

The add-ons add fields and views **to the models here**. There are never
two grievance models: the day the two sides stop talking about the
same case, the tool is useless.

## The models

| Model | What it holds |
|---|---|
| `bf.labour.union` | The union, backed by a partner: central labour body, local, contact persons |
| `bf.labour.unit` | The bargaining unit: company, certification, group covered, status |
| `bf.labour.agreement` | The agreement: effective date, expiry, superseded agreement |
| `bf.labour.agreement.article` | The article, and its **normalized topic** |
| `bf.labour.membership` | The link to the unit, **the seniority date**, and two separate statuses |
| `bf.labour.grievance` | The grievance: unit, article invoked, type, status, outcome |
| `bf.labour.grievance.step` | The step and **its time limit** |
| `bf.labour.dues.rule` | The dues rule, in both its forms |
| `bf.labour.dues.remittance` | The remittance declared per period, and its lines |

## Six decisions, and why

### 1. The agreement is held per company

`company_id` lives on the unit, and the agreement inherits it. A group where
each establishment is a separate company has as many agreements as
establishments, each with its own expiry. Carrying the unit on the “global”
employer would erase exactly what hurts in these cases.

### 2. No union is a status, not a gap

A company without a unit goes through every screen without breaking anything,
and no required field on `hr.employee` depends on a unit. In a mixed
group, non-unionized establishments are often half of it: treating
them as exceptions would make the module unusable where it is most needed.

### 3. Seniority lives on the unit membership, never derived from `hr_contract`

`hr_contract` holds `first_contract_date`, which `bf_employee_experience`
already reads to open benefits. **It is not the same seniority**: one gives
entitlement to insurance, the other decides a layoff. The two diverge as soon
as there has been an interruption, a transfer or a negotiated recognition, and
the agreement says which one counts.

The seniority date is entered, and **any date that differs from the unit entry
date requires a written reason**. A person who disputes their rank must be able
to hear why.

### 4. Two statuses, not one: covered and member

🔴 **Dues follow the unit, not union membership.** Section 47 of the Labour
Code requires the deduction from **every employee in the bargaining unit**,
whether a union member or not. `covered` decides dues, `is_member` decides the
right to vote. A single boolean for both would be wrong from the first payroll,
and fixing it afterwards would cost a data migration.

The button that adds the lines of a remittance therefore takes the **covered**
people, never the members.

### 5. The procedural time limit is the heart of the module

A grievance is not lost on the merits, it is lost on the calendar: filing time
limit, employer response time limit, time limit for referral to arbitration.
Each step carries its time limit from the agreement and its **computed and
stored deadline**, so it can be searched, so it can be monitored.

⚠️ A time limit of zero means “the agreement imposes none”, not
“the deadline is today”. Confusing the two would set off the alarm on
every step an agreement leaves open.

### 6. A grievance is sensitive data

Discipline, health, sometimes harassment. **Scope goes through record rules,
never through model access rights alone**: a read right opens the whole model.
An ordinary user sees only the grievances that concern them, and the limit also
applies to **steps**, because the calendar of a disciplinary case already says
a lot.

## What is computed, and what is stored

⚠️ Everything judged **against today's date** is computed without being stored:
`current_agreement_id`, `is_expired`, `is_current`, `seniority_years`,
`is_late`, `days_to_deadline`, and the `labour_*` fields of `hr.employee`. A
stored field that depends on today is true the day it is computed and false
the next day, with nothing to flag it.

What is stored depends only on its components: a step's deadline
(start + time limit), a grievance's next deadline (the minimum of its open
steps), a remittance's totals.

## What the module does not do

* **It does not compute payroll.** The module assumes no payroll
  module. The wage clause is read, dues are declared and
  remitted. `bf.labour.dues.rule.amount_for()` exists so that the rule can be
  checked and tested, and so that a future payroll has a single definition to
  call.
* **It does not handle bargaining**: rounds, mandates, employer offers.
* **It has nothing to do with a condominium's syndicate of co-owners**, served
  by the `bf_property` suite, nor with the corporate register, served by
  `bf_corporate_governance`.

## Tests

60 tests, including scope played **in the targeted role** and not as
administrator, with the cache invalidated before each read (the transaction
cache hides a refusal if the record has already been read as administrator).

```bash
odoo -d <base> -u bf_labour_relations --test-enable \
     --test-tags /bf_labour_relations --stop-after-init --http-port=8099
```

The tests were proven by mutation: making the remittance follow membership
rather than coverage, removing the requirement for a seniority reason, and
opening the grievance record rule make three named tests fail. A green that
would stay green on broken code checks nothing.

## Dependencies

`hr`, `mail`. Nothing else, and above all not `hr_contract`: the module never
reads seniority from the contract.

## Languages

The interface is written in English; French (Canada) ships in `i18n/fr_CA.po`. Each user reads the module in their own language.
