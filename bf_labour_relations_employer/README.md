# Labour relations: employer side (`bf_labour_relations_employer`)

The base module describes what the relationship **is**. This add-on carries
what the employer **must do**, and when.

## The five objects

| Model | What it holds |
|---|---|
| `bf.labour.obligation` | What the agreement or the law imposes, with deadline, recurrence and reminder |
| `bf.labour.seniority.list` (+ `.line`) | The **posted** seniority list, frozen |
| `bf.labour.posting` (+ `.bid`) | Postings, bumping, recalls, and the ranked bids |
| `bf.labour.committee` (+ `.meeting`) | The labour relations committee and its frequency |
| extension of `bf.labour.dues.remittance` | The basis entered and the rule applied to it |

## 🔴 Without a union too: the company carries the scope

A company without a union still has legal obligations (posting of labour
standards, harassment prevention policy, pay equity), a health and safety
committee and internal postings. Requiring a unit forced it to invent a union
to use the module.

The bargaining unit is therefore **optional** on obligations, committees and
postings (`bf.labour.employer.scope`). Without a unit, the **company** carries
the scope: `company_id` is required, takes the active company at creation, and
the multi-company record rules apply to it. With a unit, the company **follows
the unit**, and a guard refuses to let them diverge.

| | With a unit | Without a unit |
|---|---|---|
| Obligation | Agreement and article can be cited | The **legal basis** is cited (`legal_basis`: law, regulation, policy); no agreement |
| Committee | Union representatives, grievances discussed | Employee representatives; grievances are not attached to it |
| Posting | Ranked by the unit's posted list | Internal: nothing is proposed, the ranking is **entered** |
| Seniority list, remittance | Per unit | **Do not exist**: seniority and dues are agreement concepts |

### Ranking a posting without a unit

Without a unit, no posted list is authoritative and no unit membership carries a
seniority date. The module does not take it from the contract either: the hire
date lives in `hr_contract`, which the module family does not depend on, on
purpose (the seniority of an agreement is not the seniority of the contract).

The ranking is therefore **the one the employer enters** on the bid, rank or
date, according to its policy:

* if it enters one, the top-ranked bid is computed as for a unit (rank first,
  date second), and setting it aside **requires a written reason**, as for an
  award out of rank;
* if it enters none, there is no top of the list, and the award only requires
  the selected bid.

⚠️ A bid without a date is not compared to the others by date: it does not go
ahead, and it no longer breaks the computation (dates mixed with blanks raised
a `TypeError`).

⚠️ The company has no `default=`: a default on an editable computed field takes
precedence over the computation, and a record created with the unit of a
company other than the active company would get the wrong company. It is also
**copied** (`copy=True`): without it, the renewal of an obligation without a
unit would fall into the active company of the person who marks it done.

## 🔴 The posted list is a SNAPSHOT, not a view

This is the decision the whole module rests on. The unit membership lives and
changes; the list posted on March 1 is the one **against which ranks are
contested**. Each line therefore carries its own `seniority_date`, copied when
the ranks are built, never read live from the unit membership.

A list that recomputed itself would retroactively prove the employer right in
every rank grievance: a seniority correction made after the fact would erase
the error being contested.

A posted list is no longer rebuilt and its lines are no longer rewritten. An
error is corrected by **posting a corrected, dated list**, which leaves a trace
of the correction. Only the “Contested” flag stays open: contesting is not
rewriting.

## 🔴 Awarding out of rank is not forbidden, it must be put in writing

An employer has the right to set aside the most senior person. It does not
have the right to do so without a reason. `action_award()` therefore blocks
an award to a less senior bid **as long as `award_reason` is empty**, and that
text is what will be reread in a grievance.

Withdrawn bids and bids judged not eligible do not count in the computation: a
person who withdrew was not skipped. And setting aside a bid also requires a
written reason.

As with the list, **a bid's rank is copied**: a bid from March is judged with
March's ranks.

## ⚠️ The reminder, and why it carries a flag

An obligation nobody is warned about is a missed obligation. A daily cron
posts a `mail.activity` on the responsible person, `reminder_days` before the
deadline.

The filter is on `reminder_posted`, **not on whether an activity exists**: an
activity that someone cancelled by hand must not come back at every run,
otherwise the reminder becomes noise that people stop reading.

A `reminder_days` of zero means “no reminder”, not “reminder on the same day”.

A recurring obligation **creates** the next one instead of moving: moving would
erase the compliance history on the first run, and that history is precisely
what a union brings out.

## The remittance: the basis is entered, the rule is applied

The module does not guess the basis, it waits for it. What it guarantees is
that the agreement's rule is applied **uniformly**, which is exactly what a
union audit checks.

🔴 `_applicable_rule()` takes the rule **in force at the end of the period**,
not the last one entered. A rate that changes during the agreement leaves two
dated rules; taking the most recent would give the wrong amount on every
period before the change, and this kind of error only shows up in an audit.

The difference between the entered and the computed amount is **shown, never
silently corrected**: erasing it would remove what an audit looks for.
`action_apply_rule()` is an explicit action, and it is refused on a remittance
already declared.

## ⚠️ What is public, and what is not

The **posted** list can be read by all staff of the company: it is a posting,
and without that no challenge is possible. A list still in draft cannot,
otherwise it would be posted before being posted.

**Bids**, on the other hand, are not public. Knowing who bid on what can be
turned against people, and the agreement does not make it a posting. Each
person sees their own, administrators see all of them.

## Tests

59 tests. Proven by mutation: making the posted list read live from the unit
membership, removing the requirement for an award reason, and taking the
latest dues rule instead of the one for the period make three named tests
fail.

The 15 tests without a unit (`test_without_unit.py`) run in the role of an HR
manager at a non-unionized firm, with only its allowed companies. Five
mutations make them fail by name: removing `copy=True` from the company,
giving it back a `default=`, removing the unit/company guard, reverting to the
old sort by date, and opening the company rule on obligations.

## History

### 18.0.1.2.0

- **English source.** Labels, messages and menus are written in English; French (Canada) ships in
  `i18n/fr_CA.po`, so each user reads the module in their own language. The reminder job's name follows.

### 18.0.1.1.0

- **The unit becomes optional on obligations, committees and
  postings.** A non-unionized employer records its legal obligations, its
  health and safety committee and its internal postings there without
  inventing a unit. The company then carries the scope, multi-company rules
  included.
- With a unit, the company follows the unit; a guard refuses to let them
  diverge, and an agreement or a reference list can only be cited with
  its unit.
- New **Legal basis** field on the obligation (law, regulation, policy).
- Posting without a unit: ranking entered by hand, written reason guard as
  soon as a ranking exists. A bid without a date no longer breaks the
  top-of-list computation.
- Views: “no unit” filters and grouping by company, employee representatives
  on a committee without a unit, grievances limited to the company.
- Migration: the company of existing records is taken from their unit before
  the column becomes required; each record keeps its unit.

### 18.0.1.0.0

- First published version.

## Languages

The interface is written in English; French (Canada) ships in `i18n/fr_CA.po`. Each user reads the module in their own language.
