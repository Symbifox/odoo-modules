# Hour bank (`bf_hour_bank`)

An Odoo 18 module for automated tracking of client hour banks.

## Features

- **Per-client configuration**: included projects, company/partner/product filters, report recipients
- **Automatic balance calculation**: debits (timesheets) + credits (invoices) + manual adjustments
- **Manual adjustments**: credits or debits outside invoices and timesheets (rebilling, corrections, journal entries)
- **PDF report**: Symbifox branded, with banner, entry table (credits in green), per-project summary and monthly summary
- **Excel report**: 4 sheets (Timesheets, Per-project summary, Monthly summary, To be invoiced). The "To be invoiced" sheet lists the hours that credits (posted invoices, positive adjustments, corrections) do not cover yet, the oldest covered first, like "Generate the invoice"; unlike the wizard, it does not deduct the hours already in a draft invoice. An hour covered in part only shows its remainder. Its total equals the balance when the balance is negative, and the sheet is empty when it is positive
- **Email delivery**: a wizard with the PDF and Excel attached, in a Symbifox branded email
- **Preview**: PDF preview directly from the sending wizard
- **Automatic sending**: configurable cron (weekly, fortnightly, monthly) sending a branded report to the recipients
- **Notification thresholds**: proactive email alerts when consumption crosses a threshold (unbilled hours, % of an allocated budget, or balance below a floor) with the XLSX attached
- **Invoice from the bank**: a « Générer la facture » button that prepares a draft customer invoice with the right number of hours, split per project if wanted
- **Client portal**: a `/my/hour-banks` page for portal users, with self-service PDF/Excel download
- **In the reader's language**: emails, PDF, Excel and file names follow each recipient's language (English source, French in `fr_CA.po`)

## Dependencies

- `project`, `account`, `hr_timesheet`, `mail`, `portal`
- `bluefox_branding` (report header and brand palette)
- `bf_onboarding_base` (guided welcome panel)
- `openpyxl` (Python, for Excel generation)

## Calculation logic

```
Debits      = timesheets on the configured projects (account.analytic.line)
Credits     = posted customer invoice lines (account.move.line)
              filtered by company + partner + product (all optional),
              or linked to the bank; credit notes taken off
Adjustments = manual entries (positive = credit, negative = debit)

Balance = Σ credits + Σ adjustments - Σ debits
```

Entries are shown newest first in the PDF, the Excel file and the portal.

### Billing filters

Three independent levels of filtering are available in the Billing tab:

#### Company filter

| Mode | Behaviour |
|------|-----------|
| **All companies** (default) | No filtering by company |
| **Include only** | Only invoices from the selected companies count |
| **Exclude** | Every invoice except those from the selected companies |

#### Billing partner filter

An optional field to target specific partners instead of the automatic
`commercial_partner_id`. Useful when one commercial client has several billing
contacts (for example, an internal reorganisation). Left empty, the default
behaviour (every invoice of the commercial partner) is kept.

#### Product filter

| Mode | Behaviour |
|------|-----------|
| **All lines** (default) | Every invoice line of the client is included |
| **Include only** | Only lines carrying the listed products count |
| **Exclude** | Every line except those carrying the listed products |

### Report columns

| Column | Description |
|--------|-------------|
| Date | Date of the operation |
| Hours | Hours (negative = debit, positive = credit) |
| Running balance | Cumulative balance at that date |
| Description | Timesheet line name or invoice number |
| Project | Project name, or "Billed hours" / "Adjustment" |
| Task | Task name (timesheets only) |

## Structure

```
bf_hour_bank/
├── models/
│   ├── hour_bank_client.py            # Configuration + report generation + thresholds
│   ├── hour_bank_adjustment.py        # Manual adjustments
│   ├── hour_bank_threshold_line.py    # Threshold configuration
│   └── hour_bank_threshold_event.py   # Append-only alert history
├── wizard/
│   ├── hour_bank_send_wizard.py       # Email delivery (branded)
│   └── hour_bank_invoice_wizard.py    # Draft invoice from the bank
├── controllers/
│   └── portal.py                      # Client portal (/my/hour-banks)
├── report/
│   ├── hour_bank_paperformat.xml      # US Letter paper format
│   └── hour_bank_report_templates.xml # QWeb PDF template
├── views/
│   ├── hour_bank_client_views.xml     # Form, list, search
│   ├── hour_bank_threshold_views.xml  # Views for hour.bank.threshold.event
│   ├── hour_bank_portal_templates.xml # Portal pages
│   └── menu_views.xml                 # Application root menu
├── data/
│   ├── hour_bank_mail_template.xml
│   └── hour_bank_cron.xml             # Crons: periodic reports + thresholds
├── security/
│   ├── hour_bank_security.xml         # Access rules (internal + portal)
│   ├── bf_wizard_owner_rules.xml      # Wizards readable by their author only
│   └── ir.model.access.csv
├── tests/                             # thresholds, invoice, portal, legal links,
│                                      # wizard owner rules, reader's language
└── i18n/
    ├── bf_hour_bank.pot
    └── fr_CA.po
```

## Access

### Backend (internal)
- **Hour bank > Clients** (a dedicated application, with its own icon)
- Read: `project.group_project_user`
- Full management: `project.group_project_manager`

### Client portal
- **My account > Hour bank** (`/my/hour-banks`)
- Access: `base.group_portal` (restricted to the client's `commercial_partner_id`)
- Available routes:
  - `/my/hour-banks` — list of hour banks
  - `/my/hour-banks/<id>` — detail with table, balance, per-project summary
  - `/my/hour-banks/<id>/pdf` — PDF download
  - `/my/hour-banks/<id>/xlsx` — Excel download

## Automatic sending (cron)

The `Hour bank: automatic report sending` cron runs daily at 08:00 and sends
reports according to the configured frequency:

| Frequency | Trigger |
|-----------|---------|
| Weekly | Every Monday |
| Fortnightly | Mondays of even ISO weeks |
| Monthly | 1st of the month |

## Notification thresholds

A **Thresholds** tab on the bank record. Three mutually exclusive modes,
disabled by default.

### Modes

| Mode | Measure | Rearming |
|------|---------|----------|
| **Unbilled hours** | Hours that credits do not cover yet, oldest covered first (18.0.1.19.0) | A new posted invoice |
| **% of allocated budget** | `unbilled hours / allocated budget × 100` | A change to `Allocated budget (h)` on the bank |
| **Remaining balance below a floor** | Current cumulative balance | The balance rising back above `floor + 0.5h` (hysteresis) |

The floor may be **negative**, which is the useful form on a postpaid account:
there the client buys nothing up front, hours pile up as a debt and each invoice
lifts the balance back towards zero. A floor of `-12` alerts once the debt passes
twelve hours, and rearms on the next invoice. Before 18.0.1.19.0, **Unbilled hours**
counted from the last credit entry only and dropped what an invoice left
uncovered; it now measures the uncovered remainder, like the « To bill » sheet. Zero is rejected, so that a threshold line saved without a value
cannot silently alert on the first empty balance. Below zero the line reads
"Dette de 12.0h" (debt of) rather than "balance below -12.0h", which is also the
wording the client sees in the alert subject.

### Configuration

1. Choose the **Threshold mode**
2. For `% of budget`: fill in **Allocated budget (h)**
3. Add one or more **Thresholds to watch** lines (the `value` field — hours or
   percentage depending on the mode)
4. **Alert recipients**: leave empty to reuse the periodic report's recipients,
   or set a distinct Many2many for specific alert recipients
5. **Notify internal followers** (on by default): also posts a `message_notify`
   on the chatter so the bank's internal followers are warned

### Triggering

- The **`Hour bank: check notification thresholds`** cron, daily at 08:30 UTC
- A manual **"Check thresholds now"** button in the form header
- For each active line: if the current measure reaches the threshold AND the
  line is armed (a period key different from the last trigger), a branded email
  is sent with the XLSX attached

### Audit

Every trigger creates an append-only `hour.bank.threshold.event` record with a
snapshot of the mode, the threshold value, the measured value, the period key,
the recipients, the XLSX attachment and a link to the chatter message. An
**"Alerts sent"** smart button on the form opens the filtered list.

### Behaviour when switching thresholds on

If you enable thresholds on a bank that is already past several of them,
**every crossed threshold fires on the next check**. The cascade is logically
correct but can be noisy. To avoid it when configuring mid-engagement: add the
thresholds with `active=False` first, or plan to absorb the initial batch in the
next day's cron.

### Effect on install/update

Installing or updating the module **creates no reminder, no activity and no
email** on existing banks: the default `threshold_mode` is `disabled`, and the
cron already filters on `threshold_mode != 'disabled'`. To switch the feature
on, the operator has to configure each bank manually.

## Invoice generated from the bank

The **Générer la facture** button on the bank form (shown to the Billing group) opens a
wizard that prepares a **draft** customer invoice. The module never posts it and never
sends it: the bank only counts an invoice once it is posted.

Bank settings (Facturation tab, « Facture générée depuis la banque » group):

| Field | Purpose |
|---|---|
| **Mode de facturation** | Postpaid: bill the hours consumed. Prepaid: bill a block of hours in advance |
| **Tranche (h)** | Hours billed at each renewal, in prepaid mode |
| **Produit facturé** | Must be a product the bank credits (product filter); the form refuses any other |
| **Taux horaire** | The one on the client's record: changing it here changes it there (see « Client hourly rate ») |
| **Ventiler par projet** | Wizard default: one line per project, or a single line for the period |

Hours proposed in postpaid mode: the **uncovered** hours logged up to the cut-off date,
**minus those already in a draft** the bank will count. Credits (posted invoices,
positive adjustments, negative timesheets, then drafts) cover the oldest timesheets
first, so what is left to bill, and its per-project split, comes from the most recent
ones. A second click therefore never proposes hours that are already in a draft. When the
lines are split per project, the rounding remainder goes to the largest line, so the
total matches the single-line form.

The wizard also proposes the invoiced contact (the one of the last counted invoice), the
product and the rate; everything is editable, lines included, and changing the product
keeps edited lines. Line labels are written in the invoiced contact's language. On
creation it refuses a product, a contact or a company the bank would not count, takes the
journal, currency, taxes and account from the last counted line on the same product, and
checks that every line of the new draft is one the bank will count once posted (otherwise
nothing is created). The bank's PDF report is attached to the draft, and an internal note
on the bank records the generated invoice.

## Languages

Since 18.0.1.17.0 the source is English and the French lives in `i18n/fr_CA.po`.
Odoo 18 never translates into `en_US`, so a French source left English readers with a
French interface; the reverse arrangement serves both.

What a client receives follows **the client's language**, not the sender's:

- the automatic report and the threshold alert are sent **once per language** among the
  recipients, each with its own subject, body, PDF and Excel (sheet names, headers and file
  names included, `Hour_bank_…` or `Banque_heures_…`);
- the sending wizard is prefilled in the client's language, and the files it attaches
  follow it;
- the invoice wizard attaches the report in the invoiced contact's language;
- hours are formatted for the language (`16,20 h` in French, `16.20 h` in English);
- threshold labels are computed in the reader's language when an email reads them.

Only active languages count: a contact left on a deactivated language falls back on the
client's, then on the company's. A scheduled job that runs with no language in its context
uses the company's.

The update to 18.0.1.17.0 keeps what a database already holds. The report template's body
is `noupdate`: its French text segments are switched to English only if every delivered
segment is still there (the tenant's colours and contact details are kept), and the old
text becomes the French translation. The four record rules are renamed to English only if
they still carry their delivered French name.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `hour.bank.invoice.wizard`
- `hour.bank.invoice.wizard.line`
- `hour.bank.send.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Client hourly rate (18.0.1.20.0)

The rate agreed with a client is kept in **one place**: the **Hourly rate** field of the client's record
(« Sales & Purchase » tab), whether the client has an hour bank or not. It is read on the company, never on
its contacts. The contacts filter « With an hourly rate » gives the full register.

| Where | What happens |
|---|---|
| Hour bank | Shows the client's rate and writes it on the client's record; keeps no copy |
| New invoice line | The rate replaces the catalogue price on an hours product; it can still be changed |
| New quotation line | Same, with the `bf_hour_bank_sale` module |
| Existing lines | Never recomputed when the rate changes |

An **hours product** is a sold service whose unit is the hour, or the product invoiced by an active bank of
the client. A line in days carries the rate of a day. Without a rate, the product's own price applies. Two
banks of the same client therefore share one rate.

On update, the rates kept on existing banks move to the clients' records. When two banks of a client had
different rates, the oldest active one wins and the log names the others. The update also installs
`bf_hour_bank_sale` when Sales is installed and the module's folder is in the addons path.

## Several banks per client (18.0.1.19.0)

A client may have several banks (for instance a prepaid support bank and a postpaid project). Each
bank has an editable **Name**: left at the client's name, it follows the client; a chosen name stays.
Emptied, it takes the client's name back. When it differs from the client's name, the report, the
portal and the file names read « Client — Name ».

Which bank an invoice credits is decided by the invoice's **Hour bank** field (« Other info » tab):

| Situation | Bank credited |
|---|---|
| Invoice linked to a bank | That bank only (product and company filters still apply) |
| Unlinked invoice, client with a **single** active bank | That bank, per its filters (as before) |
| Unlinked invoice, client with **several** active banks | None: choose the bank on the invoice |

The link is set automatically when a single active bank of the client would count the invoice (billed
contact, company and products accepted); when several would, the invoice says so at the top and the
choice is left to whoever enters it. **Generate the invoice** always sets its own bank. An invoice
added to a bank's « Extra invoices » is linked to it; removed, it goes back to the common rule. A
credit note follows the link of the invoice it reverses, even when that link changes later. A link
already set, by hand or by the wizard, stays as long as its bank still counts a line of the invoice;
otherwise (product changed, invoice duplicated then edited) it is set again by the common rule. On the
update to 18.0.1.19.0, existing invoices are linked by the same rule: balances do not move. When a
client goes from one active bank to several (bank created, duplicated, unarchived or moved to it), the
unlinked invoices its single bank counted are linked to it: it keeps its history, and the new bank takes
none of it. Duplicating a bank does not copy its extra invoices.

**Limits.** An invoice credits one bank only: an invoice mixing the products of two banks (support and
project) only credits the one it is linked to; make one invoice per bank. The link is chosen among the
banks of the invoice's client; an invoice addressed to another client is attached through « Extra
invoices ». A credit note takes back the quantity of its lines: a discount entered on the hours product
(1 × $50) takes back one hour; enter it on another product.

**Payment terms** (top of the record): used by « Generate the invoice ». Empty: those of the billed
contact.

**Credit notes**: a posted credit note takes its hours back off the bank, whether it reverses a linked
invoice, an invoice of the client or an extra invoice.

**Bank list**: name, client, billing mode, balance in red below zero; « Prepaid » and « Postpaid »
filters, grouping by mode or by client. The **Invoices** button on the record opens the invoices and
credit notes the bank counts.

## Installation

```bash
docker exec <container> odoo -d <db> -i bf_hour_bank --stop-after-init --no-http
```

## Changelog

### 18.0.1.20.0

- The hourly rate lives on the client's record (`res.partner.bf_hourly_rate`) and nowhere else. Banks show
  it and write it there; new invoice lines on an hours product offer it instead of the catalogue price.
  Existing rates are moved on update; no existing line changes. New companion module `bf_hour_bank_sale`
  does the same on quotations.

### 18.0.1.19.0

- Several banks per client: an editable name, and an invoice → bank link (`account.move.hour_bank_id`).
  A linked invoice only credits its bank; an unlinked one credits the client's bank only while the
  client has a single active bank. The link is set automatically when a single bank would count the
  invoice (a warning shows when several would), by « Generate the invoice », by listing the invoice
  under « Extra invoices », or by hand. Existing invoices are linked on update; balances do not move.
  A credit note follows the link of the invoice it reverses. When a client goes from one active bank
  to several, the single bank keeps the unlinked invoices it counted.
  A named bank reads « Client — Name » on its report, portal page and file names.
- Payment terms on the bank, used by « Generate the invoice » (otherwise the billed contact's).
- Bank list: name, billing mode, balance coloured by sign; prepaid / postpaid filters and grouping.
  An « Invoices » button on the record.
- A posted credit note takes back the hours of the invoice it reverses (it used to leave them credited).
- « Unbilled hours » and « % of allocated budget » thresholds measure the hours credits do not cover
  yet, oldest covered first (as the « To bill » sheet). Counting « since the last credit » dropped what
  a partial invoice left uncovered.
- Per-project and monthly totals, and the current balance, are rounded: no more « −0.00 ».

### 18.0.1.18.2

- The « To be invoiced » sheet of the Excel report lists the hours that credits (posted
  invoices, positive adjustments, corrections) do not cover yet, the oldest covered
  first, like « Generate the invoice » (which also deducts the hours already in a draft
  invoice). It used to list the hours logged before the FIRST invoice, so it claimed hours
  already invoiced as soon as an invoice followed other hours. An hour covered in part
  only shows its remainder; a remainder that rounds to 0.00 h is left out.
- The running balance of each line, and the remaining balance at the top of the PDF and
  of the portal page, are rounded to two decimals: a balance that falls to −0.0033 h
  reads « 0.00 », no longer « −0.00 » in red. The balance itself is not rounded (the
  thresholds and the invoice wizard read it as is).

### 18.0.1.18.1

- The emails go out in the common layout. The « Hour bank: report » template and the
  envelope of the three real sends (scheduled report, send wizard, threshold alert) drew
  their own shell (600 px card, logo, brand footer, legal links). They now carry their
  content only (an `<h2>` title, the message, the contact line and the « Hour bank by … »
  footer in small grey text), and `bf_onboarding_base.bf_mail_layout` dresses them, read
  for the bank's company. The website, logo, legal links and colours are therefore the
  layout's, which checks their shape (with `bluefox_branding` 18.0.3.34.1 or later).
- The template is `noupdate`: an `end-` migration cuts the shell out of every stored
  language, keeping a local edit of the text; a language whose shell cannot be read
  leaves the template as it is. The `body_html` entries of the catalogue follow.

### 18.0.1.17.3

- Escaping alone does not make an attribute safe, so the email envelope also checks the
  shape of what it reads from the company. The website and the legal links (privacy
  policy, terms) go into a link only when they are `http` or `https`; anything else
  (`javascript:` and the like) falls back to the instance's base address, or the link is
  left out. The brand colours go into a `style` only as a hexadecimal colour; anything
  else falls back to the default colours. The same colour check now covers the
  "Open the bank in Odoo" link of the threshold alert email.

### 18.0.1.17.2

- The branded email envelope escapes every value it reads from the company (name, email,
  phone, website, brand colours). The template used to be formatted first and wrapped as
  markup afterwards, so an administrator's company name or colour went into the HTML
  as is.

### 18.0.1.17.1

- The « Configure » onboarding step opens the list of banks and describes what can be set
  there (alert thresholds, billing mode, periodic reports). It used to promise rollover
  rules, which the module does not have.
- Each wizard is readable by its author only (see « Wizards are owner-scoped »).

### 18.0.1.17.0

- English source, French in `fr_CA.po` (see « Languages »): emails, PDF, Excel and file
  names in each reader's language, one send per language.
- Record rule names, paper format and portal template names in English.
- Update migrations that switch the stored template body and rule names without touching
  a tenant's own edits.

### 18.0.1.16.1 and 18.0.1.16.2

- Threshold alerts format hours for the reader's language (decimal comma in French).
- The « Notify internal followers » help no longer names a specific company.
- Portal: credit rows and the balance card use translucent colours that keep their
  contrast on a dark theme; dates no longer wrap on their hyphen.

### 18.0.1.16.0

- New « Générer la facture » wizard: a draft invoice from the bank, postpaid (uncovered
  hours at a cut-off date, minus hours already in a draft) or prepaid (a block of hours),
  optionally split per project. Never posted nor sent by the module; the bank's PDF is
  attached and a note is left on the bank.
- New bank fields: billing mode, block size, invoiced product (restricted to products the
  bank credits), hourly rate, split-per-project default. The update prefills the product
  and rate of existing banks from their last counted invoice line, hourly products only.
- Fix: the bank's configuration (projects, company, product and partner filters, extra
  invoices) is read with superuser rights. Read with the user's rights, a private project
  or a company unticked in the switcher silently dropped hours from the balance, the PDF
  and the Excel for that user. The portal and the automatic sends already read it this way.

### 18.0.1.15.4

- The PDF and the portal write hours with the decimal separator of the reader's
  language (`16,20` in French) and the last update time without seconds. The PDF
  is dated in the client's time zone (else the default one), never in the time
  zone of whoever sends it or of the system user that runs the automatic send.
- The send assistant's email wrapper follows the same rule as the template: it
  shows only the legal links the company declared, and the company's own email
  tagline. Automatic sends and threshold alerts are signed with the company's
  name.

### 18.0.1.15.3

- The email template no longer falls back on the publisher's name, website and
  legal links: the company's name, its website (else the database's address),
  and only the privacy and terms links it declares (`brand_privacy_url`,
  `brand_terms_url`). The upgrade applies the same corrections to the templates
  stored in the database, in every language, replacing only those literals so a
  tenant's own edits are kept.

### 18.0.1.15.2

- Report brand colours read the document's company (`doc.company_id`), not `env.company`.
