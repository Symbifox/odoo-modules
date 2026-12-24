# Labour relations: union side (`bf_labour_relations_union`)

The counterpart of the employer add-on. The base module describes what the
relationship **is**; this one carries what the union **does**.

## The five objects

| Model | What it holds |
|---|---|
| `bf.labour.card` | The membership card, with signature, withdrawal and rejoining |
| `bf.labour.assembly` (+ `.vote`) | Meetings, attendance, votes |
| `bf.labour.delegate` (+ `.release`) | Stewards and their release time bank |
| `bf.labour.dues.receipt` | What was received, reconciled with what was declared |
| extension of `bf.labour.grievance` | The union mandate on the base module's grievance |

## 🔴 The right to vote follows MEMBERSHIP. The exact mirror of dues

This is the reason for the two separate statuses in the base module, taken
from the other end.

| | follows | never |
|---|---|---|
| **Dues** (base module, employer add-on) | `covered` | `is_member` |
| **The right to vote** (this add-on) | `is_member` | `covered` |

A covered person who has not joined **pays and does not vote**. If these two
numbers always matched, the two statuses would serve no purpose.

**Quorum** is therefore measured on members present, not on the covered
headcount. Computing it on covered people would make it systematically
unreachable where many people pay dues without joining.

And **joining does not change coverage**: coverage comes from the
certification, never from a card. A card that wrote `covered` would mix the
two statuses and dues would start following membership.

## ⚠️ Abstentions are not part of the majority basis

`share_for` is computed on `For + Against`, not on the total present.
Including abstentions makes votes fail that the meeting adopted, and it is the
classic calculation error on a strike mandate.

Results are **entered**: a vote is held by secret ballot or by show of hands,
and claiming to count it in Odoo would suggest an individual traceability that
nobody wants. What is recorded is the totals, the question and the threshold.
A guard refuses to count more votes than attendees entitled to vote: it is
what catches an entry made from memory a week later.

## 🔴 The dues difference is the only number that counts

`bf.labour.dues.receipt` exists **for reconciliation**. Recording the receipt
without comparing it to what was declared would just add one more accounting
register.

Three numbers answer each other: what the union received, what the employer
declares it remitted, and what the base module knows about the unit. A
statement that counts fewer people than the unit covers deserves a question
even if the amount balances.

A statement **with no linked remittance is never “Reconciled”**. Calling it
reconciled because the difference computes to zero would be the worst of false
greens: the absence of a comparison would read as a successful comparison.

A difference is not an accusation. A period offset, a person attached late or
a rate changed mid-period also produce one. The model shows it, it does not
judge it.

## Release time: the balance is what gets contested

What is contested is not the principle, it is **how much was left on the day
of the refusal**. Hence a dated bank rather than a counter.

🔴 A **refused** release counts for zero hours but stays on file: it is what
gets brought out in a grievance, and deleting it would erase the refusal.
Refusing requires a written reason. Exceeding the bank is **flagged, not
blocked**: it happens, and that is exactly what needs to be seen.

## The grievance: fields, never a second model

The union mandate, the contact person, the arbitration decision and its
estimated cost live on **the base module's grievance**. The day the two sides
stop reading the same case, the tool stops serving the purpose it exists for.

Not supporting a grievance requires a written reason: the duty of
representation is judged on this text, and the absence of a reason is what
turns against the union. An unsupported grievance stays on file, because it is
a refusal and not a disappearance.

Referring to arbitration **dates the mandate**: without that date, the case no
longer has the document that proves the decision was made, and when.

## Tests

38 tests. Proven by mutation: making the right to vote follow coverage,
including abstentions in the majority basis, and having the card write
`covered` make four named tests fail.

⚠️ Two of these tests did not bite on the first try, because the setup made
the mutation invisible: the person tested was already covered, and the two
counters happened to land on the same total. The setup now starts from a
person who is not covered and from two different totals.

## Languages

The interface is written in English; French (Canada) ships in `i18n/fr_CA.po`. Each user reads the module in their own language.
