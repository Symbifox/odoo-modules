# Letter Writer (`bf_letter_writer`)

Writing branded official letters in Odoo 18 — locked letterhead, merge fields,
reusable templates and text blocks.

## Overview

`bf_letter_writer` adds a **Letters** application to Odoo for producing official
letters whose letterhead (logo, colours, signatory, footer) is **driven by the
company** and **locked**: the author only controls the body text, which
guarantees the brand rules are respected. The module is **multi-company /
white-label** — each company issues its letters with its own visual identity.

## Features

### Branded letterhead (white-label) — 5 modes
Driven by `res.company`; each company issues its letters with its own identity.
The chrome is locked — the user only edits the body, the salutation and the
closing.

- **Dark banner** *(generated)* — dark header with logo, brand colours
  (`report_brand_primary` / `report_brand_dark` through `bf_lexend`), address,
  letterhead note and footer.
- **Understated classic** *(generated)* — light variant with a rule.
- **Uploaded image (PNG/JPG)** — the company's letterhead image is used as a
  full-page background; the body is offset to clear it.
- **Uploaded PDF (overlay)** — the body is *stamped* onto each page of the
  company's letterhead PDF (through PyPDF2). Vector quality.
- **No letterhead (pre-printed paper)** — no chrome; the body is offset by a
  configurable margin so it prints cleanly on already-printed letterhead paper.

The *image*, *PDF* and *pre-printed* modes use the company's configurable
`letter_body_top_margin` / `letter_body_bottom_margin` margins.

### Letter templates
- Reusable templates (`letter.template`) with subject and body.
- Merge fields: `{{ object.field }}` tokens (Word mail-merge style) and QWeb
  `<t t-out="object.field"/>` syntax for advanced cases.
- A merge-field legend built into the template editor. These fields render
  for every internal user, even without the "Mail Template Editor" right.
- Suggested text blocks attached to the template.
- A **Language** field (French or English): a letter only offers the templates
  and blocks of its own language, plus those that have none.

### Everyday business letter library
Twelve letters shipped, each in French and in English: meeting notice,
confirmation of employment, end of probation, employment verification,
recommendation, salary increase, acknowledgement of a complaint, request for
documents, change of service, overdue payment reminder, termination of an
agreement, cover letter for a deliverable. A "General letter" joins them as the
English counterpart of "Lettre générale".

- What is left to write sits between square brackets (`[deadline]`). The letter
  warns while one remains.
- Templates touching employment, a complaint, a payment or a termination carry
  a note saying they are not legal advice.
- Symbifox maintains these templates: every upgrade restores the shipped
  version. To adapt one, **duplicate it**; your copy is never touched, and
  neither is a letter already written.
- The batch merge writes to each recipient in their language when the template
  exists in both.

### Merge fields (mail merge)
- Applying a template to a letter renders the body with the recipient's values.
- **Batch merge**: one template, several recipients → one letter per recipient.
- An action on the contact list: "Create letters" from a selection.
- Detection of unfilled merge fields (non-blocking warning).

### Text blocks (quicktext)
- A library of reusable blocks (`letter.quicktext`), sorted by category, with a
  shortcut.
- Inserted into the body through a picker (at the start or at the end).
- Blocks can themselves contain merge fields.
- Twelve blocks per language: openings, follow-ups, closings, confidentiality
  and retention notices.

### Generation and sending
- Native branded PDF (QWeb), US Letter format.
- One-click PDF preview.
- Email delivery with the PDF attached, inside a branded email envelope.
- Native Odoo print button (report linked to the model).

### Lifecycle
- States: **Draft → Finalised → Sent**.
- Automatic numbering `LET-YYYY-NNN`.
- Recipient reference (name + address) frozen at finalisation.
- Chatter tracking and activities.
- **Archiving** of letters (`active` field plus an "Archived" filter).

### Convenience
- **Automatic title**: "Letter to [recipient]" as soon as a recipient is chosen
  (replaced by the template's subject when a template is applied).
- **Letterhead preview**: a thumbnail of the letterhead image on the company
  record and on the letter in image mode.
- Distinct **Preview PDF** (opens) and **Download PDF** buttons.
- Letters with unfilled merge fields are **highlighted** in the list.

### Optional integrations (detected at runtime)
- **`bf_persona`**: prefills the salutation and closing from the recipient's
  persona.
- **`bf_claude_chat`**: a "Review with Claude" button that opens the assistant
  with the letter in context.
- No hard dependency: the module works on its own, and the buttons disappear
  when those modules are not installed.

### Guided setup
- A 3-step onboarding panel: letterhead → templates → first letter.

## Models

| Model | Role |
|---|---|
| `letter.document` | The letter (instance) |
| `letter.template` | Reusable letter template |
| `letter.quicktext` | Reusable text block |
| `letter.merge.wizard` | Batch merge wizard |
| `letter.send.wizard` | Email sending wizard |
| `letter.quicktext.picker` | Block insertion wizard |

## Available merge fields

`{{ object.partner_id.name }}`, `{{ object.partner_id.parent_id.name }}`,
`{{ object.recipient_name }}`, `{{ object.letter_date_display }}` (the date
written out in the letter's language), `{{ object.reference }}`,
`{{ object.company_id.name }}`, `{{ object.signatory_id.name }}`,
`{{ object.signatory_function }}`.

Odoo renders only seven expressions for a user who is not a "Mail Template
Editor", compared on the whole string. The module declares these eight fields
(`mail_allowed_qweb_expressions`); any other expression, `{{ object.x or "y" }}`
included, stops the template from being applied for that user. QWeb
`<t t-out="..."/>` expressions remain for template editors.

## Configuration

**Company** record → **Letters** tab:
- **Default letterhead** applied to new letters, plus top/bottom body margins
  (modes without a generated letterhead).
- **Letterhead image** (PNG/JPG) and **letterhead PDF**, both uploadable.
- Default **signatory**, function, signature image.
- **Letterhead note** and **footer** (generated modes).

Brand colours come from `bf_lexend`.

## Security

- Any internal user can write letters (create / edit).
- The **Letter writer / Manager** group manages templates, text blocks and the
  letterhead configuration.
- Multi-company rules on letters and text blocks.
- Letter templates and text blocks are **sanitized on save**, like Odoo's
  outgoing email templates: scripts, event handlers and `javascript:` links are
  removed, while formatting and QWeb merge fields (`<t t-out>`) are kept.
  Templates, text blocks and letters written before 18.0.2.0.2 are sanitized
  once at upgrade, and each changed record is logged.

## Dependencies

- Odoo: `base`, `mail`, `bf_lexend`, `bf_onboarding_base`.
- Python: `PyPDF2` (the "uploaded PDF" mode — shipped in the BF Odoo image).

## Technical notes

- The merge uses `mail.render.mixin` (the `mail.template` engine): an
  `inline_template` pass for `{{ }}` tokens, then a `qweb` pass if any
  `<t t-out>` remain. The result is wrapped in `Markup`.
- The PDF is a standalone QWeb template (not `web.external_layout`), like the
  other Symbifox branded reports; colours are injected from `doc.company_id`.
- `pdf_overlay` mode: `_get_pdf_binary()` renders the body without chrome, then
  `_stamp_on_letterhead()` overlays it on each page of the letterhead PDF
  through PyPDF2.
- `image` mode: full-page background (known limitation — it covers the first
  page; prefer `pdf_overlay` for multi-page letters).
- Optional modules are detected through `ir.module.module` (`installed` state).
- The generated letterheads (banner and classic) write the company address in its
  country's format (`_display_address`, for instance "Montréal QC  H2W 2R2"),
  skipping empty lines, and reserve room at the bottom of the page so a long body
  never runs under the footer and the footer never lands on the signature
  (18.0.2.1.1).
- BUSL-1.1 licence; converts to LGPL-3.0-or-later on 2030-11-29.

## Languages (v18.0.2.1.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. A new letter's default title and the automatic title *Letter to <recipient>* are written in the reader's language: the letter's own language, else the recipient's, else the writer's, among the installed languages, else English. A title still holding an automatic name, in any installed language or in the French of earlier versions, follows a change of recipient; a title typed by hand is kept. The body of the email that sends a letter follows the same rule. The sample template and quick texts delivered with the module stay in French. On upgrade, the onboarding texts still carrying the delivered French switch to English; edited ones are kept.

## Tests

A `TransactionCase` suite in `tests/test_letter_writer.py` covering each
advertised feature. To run:

```bash
odoo -c <conf> -d <db> -u bf_letter_writer --test-enable --test-tags /bf_letter_writer --stop-after-init
```

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `letter.merge.wizard`
- `letter.quicktext.picker`
- `letter.send.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
