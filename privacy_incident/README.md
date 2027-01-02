# Confidentiality-incident register (`privacy_incident`)

[![Odoo Version](https://img.shields.io/badge/Odoo-18.0-purple.svg)](https://www.odoo.com)
[![License: LGPL-3](https://img.shields.io/badge/License-LGPL--3-blue.svg)](https://www.gnu.org/licenses/lgpl-3.0)

An Odoo 18 CE module covering the full life of a confidentiality incident under Quebec's
**Law 25**: declaration, risk assessment, notices, measures. It keeps the register the law
requires.

---

## The two texts behind this module

| Text | What it requires |
|---|---|
| **CQLR c. P-39.1**, ss. 3.5 to 3.8 | Definition of an incident (s. 3.6), reasonable measures, notice to the Commission d'accès à l'information and to the people concerned when there is a risk of serious injury, the register (s. 3.8) |
| **CQLR c. A-2.1, r. 3.1**, Regulation respecting confidentiality incidents | Content of the notice to the Commission (s. 3), of the notice to the person concerned (s. 5), of the register (s. 7), retention (s. 8) |

The regulation is filed under chapter A-2.1, even for private-sector organisations.

## The eight register items (s. 7) and their fields

| s. 7 | Prescribed item | Fields |
|---|---|---|
| 1° | Information concerned, or why it cannot be described | `pi_description`, `pi_description_unknown`, `pi_unknown_reason` |
| 2° | Brief description of the circumstances | `circumstances` |
| 3° | Date or period of occurrence, approximation accepted | `occurrence_date`, `occurrence_date_end`, `occurrence_is_approximate`, `occurrence_date_note` |
| 4° | Date or period of awareness | `awareness_date`, `awareness_date_end` |
| 5° | Number of people concerned, approximation accepted | `subject_count`, `subject_count_is_estimate` |
| 6° | What leads to conclude that there is, **or is not**, a risk of serious injury | `sensitivity_analysis`, `malicious_use_analysis`, `consequences_analysis`, `misuse_analysis`, `serious_harm_risk`, `risk_rationale` |
| 7° | If the risk is serious: dates of the notices, public notice and its reason | `cai_notification_date`, `subjects_notification_date`, `public_notice_given`, … |
| 8° | Brief description of the measures taken | `measure_ids` (`privacy.incident.measure`) |

`register_gaps` lists in plain words what is still missing, with the item number;
`register_complete` is true once all eight are covered.

## Three traps in the text

1. **The "or is not" of item 6° widens the register**: every incident is recorded,
   including those concluded to carry no risk of serious injury. `serious_harm_risk` is a
   conclusion documented both ways, never an entry filter.
2. **Occurrence and awareness are two distinct dates**, each of which may be a period.
   The five-year retention (s. 8) runs from **awareness**: `register_retention_until`.
3. **No numbered deadline exists.** The law says "promptly". `days_since_awareness` is a
   follow-up indicator and says so; it is not a regulatory countdown.

## A provider's notice

A service provider that holds your information (hosting provider, outsourcer) must notify
you without delay of any breach or attempted breach (s. 18.3). Its notice carries facts;
this is where they become an incident, or not.

The *Provider's notice* tab keeps the provenance: the provider, the reference and version
of its notice, the time of receipt (in principle your awareness date, s. 7, 4°), the PDF
received and its **SHA-256 fingerprint, computed from the bytes** and never copied over.
A notice received through federation is locked: its provenance cannot be edited, its PDF
can only be replaced by a higher version, and the stored PDF is guarded against direct
changes. The integrity check reads the bytes, also when the web client loads the form.

With `bf_federation_privacy`, a paired provider's notice creates the record by itself, and
its updates follow it without touching what you wrote.

## Client portal

- `/my/incidents`: the organisation's register
- `/my/incidents/<id>`: one entry, read-only
- `/my/incidents/declarer`: guided declaration, seven fields

No entry is added to `/my`: opening the portal to clients is the instance's decision.

## Isolation

- A record rule for `base.group_portal`, anchored on the user's commercial partner: an
  incident without an organisation is visible to no client.
- Internal content never reaches the portal: `internal_notes` is reserved to internal
  users (not even readable by RPC from the portal), and the thread is in no portal template.
- The portal cannot create on the model: the declaration goes through the controller with
  a whitelist of seven fields; the organisation and the provenance are set server-side.
- The followers of a register record are visible to the privacy role only, within the
  record's company, and notifications only reach the people named on a message and the
  record's followers. The rule is global, with the role exception in its domain: Odoo
  combines group rules on one model with OR, and another module's group rule on
  followers would reopen them. The notifications of a register message, which name its
  recipients, follow the same global rule; anyone still reads their own.
- A provider's PDF is attached to its record through the record only. An attachment never
  receives a binary field from a default (context or personal), even when Odoo creates it
  as superuser, as it does for the files of a chatter message.

## Not done yet

- The notices to the Commission (s. 3) and to the person concerned (s. 5) are not
  generated as documents; their fields are there.
- No register export beyond Odoo's standard export.

## A register that is kept, closed complete and copied (18.0.1.3.0)

**Retention.** An entry is neither deleted nor archived before its term, by anyone, superuser
included, and no context key opens this guard. The term is the later of two dates: five years
after the **end** of the period of becoming aware (regulation, s. 8, `register_retention_until`),
and five years after the entry was **recorded** (a rule of this register, not of the regulation:
without it, correcting a date would release the entry). The record and the copy of the register
show the date the guard applies (`register_kept_until`) and which of the two rules wins. The day
is judged in UTC. An entry is not born archived and cannot be duplicated.

**Closing.** An entry goes to "Closed" only when complete within the meaning of section 7; the
refusal names what is missing. Blank text is not content, the number of people is greater than
zero, and at least one measure must be **done** (8°: "measures taken"). If there is a risk of
serious injury, the notice to the people concerned stays due until it is dated: a public notice
given in one of the three circumstances of s. 6, para. 2 stands in for it; a public notice given
"to act quickly" (s. 6, para. 3) does not; deferral during an investigation (Act, s. 3.5, para. 3)
postpones it, it does not lift it.

**Closed entry.** No write removes an element from a closed entry: reopen it first. Its measures
are neither rewritten nor deleted, except by the person in charge of the protection of personal
information, and the entry's thread keeps the former content. Past the "Declared" stage, the
company and the organisation of an entry change only by that person, who is also the only one who
can bring an entry back to "Declared" or bring its term forward by correcting a date. The
organisation of an entry cannot be deleted, and merging contacts is reserved to that person as
soon as one of the records is the organisation of an entry.

**"Recorded in error".** An entry recorded by mistake (a duplicate, a test) is not deleted. The
person in charge marks it, with a mandatory reason that the thread keeps with its author and date.
The entry stays in the register and in its copy **with** the mention, leaves the default lists
(filter *Recorded in error*), produces no notice and need not be closed.

**Three documents** (Print menu of the record, and *Copy of the register* in the list):

| Document | Content | Refusal |
|---|---|---|
| Notice to the Commission d'accès à l'information | Regulation, s. 3 | Not produced without the prescribed content; the refusal names what is missing |
| Notice to the people concerned | Regulation, s. 5 | Same; its 4° lists the measures that reduce the risk, not those that prevent a recurrence |
| Copy of the register | Regulation, s. 7; Act, s. 3.8 | Always produced, writes "Not recorded" where an element is missing, and carries archived entries and those recorded in error |

Nothing is sent: the documents are handed over by the organisation's own means. The number of
people residing in Québec is printed only when **confirmed** (`subject_count_quebec_confirmed`,
zero included), and never exceeds the number of people concerned. The texts of the refusals and
documents are proposals, to be validated by the person in charge before a first real use.

**What the module does not do.** It sends nothing. Its guards live in the ORM: a direct SQL write,
a database restore or uninstalling the module go around them. Reopening a closed entry stays
allowed to the Privacy role (tracked, not refused). The portal form creates an entry at each
submission: a duplicate is marked "recorded in error", not deleted. ⚠️ A test entry created in
production stays five years; marking it "recorded in error" is the only way out.

## Changelog

- **18.0.1.3.0**: retention guard, complete closing, closed entries that keep their content,
  "recorded in error", and three printed documents (notice to the Commission, notice to the
  people concerned, copy of the register). See above.

- **18.0.1.2.0**: English source, French in `i18n/fr_CA.po`. Tracked status changes are
  written in the register's language, whoever makes them. The migration keeps tenant edits.
- **18.0.1.1.1**: the followers of a register record or a breach notice stay hidden
  whatever other modules are installed. The rule that hid them was a group rule, which
  Odoo combines with OR: next to another module's group rule on followers (a member
  register, for one), every employee read them again, and the privacy role read them
  outside its companies. It is now a global rule with the role exception in its domain.
  The notifications of a register record's or a notice's messages, which every employee
  could read, follow the same global rule; anyone still reads their own.
  A file posted in a record's chatter, which Odoo creates as superuser with the caller's
  defaults, could become the record's provider PDF through a `default_res_field` or a
  personal default; an attachment now never takes its binary field from a default.

## Dependencies

`privacy_consent`.

## Licence

LGPL-3, see `LICENSE`.
