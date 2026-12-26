# Persona des contacts (`bf_persona`)

What to know before writing to a contact: register, salutation, the people who
belong in copy, and what the mail you exchange actually says about the
relationship. Everything shows up where it is useful, in the mail composer, and
is measured rather than declared.

## What it does

### Per-contact persona record

A `contact.persona` extends `res.partner` with:

| Field area | Purpose |
|---|---|
| Register and forms | `tu` vs. `vous`, preferred salutation and closing, language |
| What to know before writing | Free text repeated in the composer and in the AI context: the address to use, attachments rather than links, why this person is on first-name terms |
| Copy rules | Who goes in copy with this contact, and who must never be put in copy |
| Relationship, measured | Last message each way, volumes over 90 days, messages of ours left unanswered, median length of our last ten messages |
| Payer behaviour | Average payment delay computed from `account.move` history; persona managers only |
| Tone and KPIs | Observed tone both ways, custom KPIs, knowledge-matrix items shared with the contact |

A persona can be kept on a person or on a company; a company persona covers
everyone who works there.

### Composer integration

The banner reads the **recipients** of the message, in To and in Cc, plus the
persona of their company. For each of them: register, salutation, closing, and
the facts worth knowing before writing (a relationship to watch, messages left
unanswered, our own messages running long).

Then the copy rules of all those personas:

- **Missing mandatory copy** in red: someone who must be in copy and is not;
- **Usually included**: someone who is normally on this conversation;
- **Do not put in copy**: someone who asked not to be.

`Apply persona` does what can be done automatically: it greets and closes when
there is a single recipient to greet, adds the missing mandatory copies **in the
Cc field**, removes the people who must not be there, and reopens the composer so
the result is visible.

### Copy rules, suggested rather than guessed

A weekly cron reads the messages actually sent and proposes a rule when someone
is on at least four of them and on at least half. A suggestion does nothing
until a person confirms it in **Contacts → Personas → Copy rules**; a rejected
suggestion is never proposed again. What was measured is written next to the
rule, so the decision can be made on evidence.

### Seeding, and who is left out

The monthly seed creates personas for the people you correspond with: those who
wrote at least three times over ninety days, and those you wrote to as often,
counted **person by person** rather than by company. It leaves out your own
internal users, your own company, shared role mailboxes that name nobody (a
director writing from `info@` is a person, not a mailbox), and records whose
name is a raw email header. A persona archived by hand is never recreated.

### The relationship, measured

A daily cron records, for each persona: the last message received and sent, the
volumes over ninety days, the number of our messages sent since their last one,
and the median length of our last ten messages with quotes, signature and link
addresses excluded. A relationship is flagged **to watch** when at least two of
our messages have gone unanswered for at least a fortnight, or when a bridge
module raises a signal. Traffic going quiet is not, by itself, a degrading
relationship: a project that ends well ends quietly too.

### Background workers

| Cron | Cadence | Effect |
|---|---|---|
| Measure relationships | Daily | Recompute the measured facts and the relationship state |
| Recompute payment delay | Daily | Average delay from `account.move` history |
| Flag stale tones | Daily | Mark personas whose tone assessment is older than six months |
| Seed personas | Monthly | Create personas for active correspondents (at most 100 per run) |
| Suggest copy rules | Weekly | Propose rules from the messages actually sent |

### Dashboard

A kanban view at **Contacts → Personas → Dashboard** groups personas by
relationship state, with the reason, the unanswered count and the length of our
messages. The reason is rebuilt in the reader's language from the same signals the
daily measure uses (the stored `health_reason` is written once, in the company's
language, for notifications and bridge modules).

### AI context

`claude_context_summary` is computed on read and hands an assistant the register,
the forms, what to know before writing, the copy rules and the measured facts in
a few lines.
It carries no payer rating, and the chat assistant only receives it for a user
who holds the persona role.

### Who sees what

| Data | Readable by |
|---|---|
| Persona form, its mirror on the contact (`persona_summary`), the ticket panel | Persona user |
| Payer rating, payment notes, average payment delay, accounting KPIs | Persona manager only |
| Personal details | Persona manager only |

## Dependencies

| Module | Why |
|---|---|
| `contacts`, `mail`, `account` | Core Odoo |
| `project_knowledge_matrix` | KPIs link to knowledge items |
| `bf_onboarding_base` | Onboarding panel scaffolding |
| `bf_color` | Free colors on persona categories |

`bf_persona_cx` plugs the customer-experience module in when both are installed.

**Optional: `mail_composer_cc_bcc` (OCA).** It adds the composer's Cc and Bcc fields. When it is installed, the copy rules propose their recipients in Cc and the banner recomputes when Cc or Bcc changes; without it, the banner reads the To field only, and applying a persona adds the mandatory copies to the To field, where every recipient sees them. It is no longer a dependency since 18.0.3.3.3: the module never extended it, and the dependency tied a BUSL-1.1 module to an AGPL-3 one.

## Languages (v18.0.3.3.1)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The name of a CC rule shows its type in the reader's language (one cached name per language).

Since 18.0.3.3.2 the composer banner (register, greeting, sign-off, wrong-register warning, copy rules, "… and N more", and the colon after each name) and the reason on the dashboard cards also follow the reader's language. The French reads exactly as before.

## Changelog

### 18.0.3.3.4

The text Gen receives (tab "What Gen receives") follows the reader's language; it was written in French for everyone. The French text is unchanged, word for word.

### 18.0.3.3.3
- **`mail_composer_cc_bcc` (OCA, AGPL-3) is no longer a dependency.** The banner's `@api.depends` keeps only the fields the composer has, so the module installs without it; where it is installed, nothing changes. The tests that need Cc skip without it, and a new test checks that Cc and Bcc enter the banner's dependencies exactly when they exist.

### 18.0.3.3.2
- **Banner and dashboard in the reader's language.** The composer banner still wrote some sentences in French for every user; they now go through the translation, and the French reads exactly as before. The dashboard cards, the form and the list show a new non-stored field, *Reason* (`health_reason_display`), rebuilt in the reader's language; a bridge whose signals fail falls back to the stored reason instead of breaking the board.
- **Gen no longer hears the unanswered emails twice** when the reader is set to English: the duplicate was told apart by French words, now by its condition.

### 18.0.3.3.1
- **Source language.** Labels and messages are written in English; the French ships in `i18n/fr_CA.po`. A CC rule's name shows its type in the reader's language. See Languages.

### 18.0.3.3.0
- The contact's mirror of the persona (`persona_summary`) is restricted to the
  persona role. It used to be readable by any internal user and, through RPC, by a
  portal user on their own contact.
- Payer rating, payment notes and average payment delay are restricted to persona
  managers, like personal details, in every view and in search.
- So is the payment-delay KPI drawn from accounting, the same rating under
  another name; a persona user can no longer set the payer rating when creating
  a persona.
- The AI context no longer carries the payer rating.

### 18.0.3.2.1
- The category list shows the *Couleur affichée* (displayed color), which opens
  "My color", a shade only you see.

### 18.0.3.2.0
- Persona categories take a free color from `bf_color`: any hex instead of
  Odoo's twelve.

### 18.0.3.1.0
- The assistant is told how long our mail to this contact usually runs, as a
  ceiling rather than a target. Above the long-message threshold it is asked to
  write shorter than that; below it, not to run past the measured median.
  Previously the figure only reached the assistant when we were already
  over-writing.

### 18.0.3.0.1
- Every field carries an explicit label. Half the form used to render in
  English on a French screen ("Partner", "Addressing Style",
  "Relationship Health"), because Odoo derives a label from the field name
  when none is given.

### 18.0.3.0.0
- The composer banner reads every recipient (To and Cc) and their company's
  persona, instead of the contact of the record it was opened on.
- Copy rules: mandatory or usual copies, and people who must never be copied;
  the category no longer gates them. `Apply persona` writes in the Cc field and
  reopens the composer.
- Copy rules suggested from the messages sent, with their evidence; nothing
  applies before confirmation.
- Seeding counts people rather than companies, and leaves out internal users,
  companies, role mailboxes and malformed records.
- Register, salutation and closing inferred from **our own** messages first.
- The relationship is measured daily on the messages themselves; the former
  traffic-drift detector and the automatic "last interaction" KPI rows are gone.
- New field: what to know before writing, repeated in the banner and the AI
  context.

### 18.0.2.2.1
- The banner rendered its own markup as text; register detection no longer
  counts words that merely start like `tu`.

## License


Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2028-12-25, this version converts automatically to
  **LGPL-3.0-or-later**.
