# Consent tracking (Law 25)

[![Odoo Version](https://img.shields.io/badge/Odoo-18.0-purple.svg)](https://www.odoo.com)
[![License: BUSL-1.1](https://img.shields.io/badge/License-BUSL--1.1-blue.svg)](https://mariadb.com/bsl11/)

An Odoo 18 CE module for privacy management under Quebec's **Law 25** on the
protection of personal information: consents, document destruction and
anonymisation.

Since **v18.0.4.0.0** the engine is **multi-framework**: Law 25 is built in by
default, and optional companion modules add **GDPR (EU)**, **UK GDPR**,
**PIPEDA (Canada)** and the **Privacy Act 2020 (New Zealand)**.

---

## Table of contents

- [Overview](#overview)
- [Documentation](#documentation)
- [Features](#features)
  - [Consents](#consent-management)
  - [Document destruction](#document-destruction-and-anonymisation-v1800300)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Technical architecture](#technical-architecture)
- [Security and compliance](#security-and-compliance)
- [Client portal](#client-portal)
- [Automations](#automations)
- [Dependencies](#dependencies)
- [Licence](#licence)
- [Support](#support)

---

## Overview

**Law 25** (formerly Bill 64) modernises Quebec's legal framework for the
protection of personal information. It places new obligations on
organisations, notably to:

- Obtain **manifest, free, informed and specific consent** for each purpose
- Present consent requests in **clear and simple language**
- Document and **trace** every consent obtained
- Allow consent to be **withdrawn** at any time
- Manage **expiries** and renewals

This module provides:

**Consents**: a unified register linking the data subject, the purpose, the
context and the evidence, with a tamper-evident history and automations.

**Destruction and anonymisation** (v18.0.3.0.0): a retention calendar per
document type, classification of personal information, an immutable destruction
register (s. 3.2 of the Private Sector Act), batch destruction campaigns,
anonymisation assessments against the 3 criteria of Regulation A-2.1, r. 0.1,
and the right to erasure (s. 28.1).

**Multiple regulatory frameworks** (v18.0.4.0.0): a `privacy.framework` record
carries the statutory facts (supervisory authority, officer title, age of
consent, incident reporting deadlines, data subject rights, legal citations).
Each company picks its default framework, overridable per record (consent,
notice, retention calendar, assessment). Emails and certificates adapt
automatically to the applicable framework. **Law 25** is built in; **GDPR**,
**UK GDPR**, **PIPEDA** and the **Privacy Act 2020 (NZ)** are added through
`privacy_framework_*` companion modules (see [Dependencies](#dependencies)).

---

## Documentation

### User manual

A **complete user manual** in French is available for end users:

📖 **[User manual (French)](doc/MANUEL_UTILISATEUR.md)**

The manual covers:

- **Navigation**: menu structure and access by role
- **Dashboard**: key indicators and quick actions
- **Operations**: managing consents, pending requests, destructions
- **Configuration**: purposes, notices, preferences, retention policies, email sequences, DocuSeal
- **Client portal**: access and features for clients
- **Integrations**: contacts, projects, marketing
- **Life cycle**: a complete state diagram with transitions
- **Evidence and traceability**: evidence types and forensic data
- **Automations**: cron jobs and automatic activities
- **Roles and permissions**: access levels (User, Manager, Officer)
- **Legal compliance**: Law 25, GDPR
- **Glossary**: definitions of key terms

---

## Features

### Purpose management

- Purposes defined with a unique code and a plain-language description
- The required consent type is configurable (express opt-in or implied)
- A configurable default validity period
- Scope by channel (email, SMS, phone, video, in person)
- Scope by context (project, marketing, meeting, CRM)

**Purposes included by default (18):**

*General purposes (consulting, hosting, marketing):*

| Code | Purpose | Express opt-in | Default validity |
|------|---------|----------------|------------------|
| `marketing` | Marketing communications and newsletters | Yes | 730 days |
| `recording` | One-off meeting recording | Yes | 365 days |
| `recording_audio` | Audio recording | Yes | 365 days |
| `transcription` | Transcription of communications | Yes | 365 days |
| `training` | Internal training | Yes | 365 days |
| `reference` | Use as a client reference | No | 1095 days (3 years) |
| `logo` | Use of the logo | No | 1095 days (3 years) |
| `case_study` | Case study | Yes | 1825 days (5 years) |
| `service` | Service communications | Consent not required | Unlimited |
| `third_party` | Sharing with third parties | No | 365 days |
| `agent` | Installing a software agent (CASL) | Yes | Unlimited (for the duration of the engagement) |
| `sensibles` | High-risk processing and sensitive data | Yes | 365 days |

*Sector-specific purposes — childcare centres:*

| Code | Purpose | Express opt-in | Default validity |
|------|---------|----------------|------------------|
| `medicaments` | Administering medication | Yes | 365 days |
| `sorties` | Educational outings and excursions | Yes | 365 days |
| `baignades` | Swimming and water activities | Yes | 365 days |
| `transport` | Transporting children | Yes | 365 days |
| `depart` | People authorised to collect the child | No | 365 days |
| `surveillance` | Video surveillance of the premises | Consent not required | Unlimited (recordings kept 30 days) |

> Purposes are **extensible**: every organisation can add, change or deactivate
> them for its own sector. The last six are sector templates for childcare
> centres.

### Notice management

- Bilingual notice templates (French/English)
- **Automatic versioning** with a SHA256 hash
- Full traceability: which version was presented, and when
- A version already in use cannot be modified (immutability)

### Recording consents

- A complete workflow: Draft → Pending → Granted/Refused → Withdrawn/Expired
- A link to the **contact** (the data subject)
- An optional link to a **representative** (for minors under 14)
- A contextual link to a **project** or another record
- A traceable collection method (portal, email, signature, verbal, import)
- Timestamping of every state change
- **Built-in chatter** for the complete history

### Evidence management

- Attachments (signed PDF, screenshot, document)
- Verbal confirmation notes
- Technical metadata (IP address, user agent) for the portal
- Traceability: who collected it, when and how

### Contact preferences

- Granular management per channel:
  - Service email / marketing email
  - Phone / SMS
- A **Do not contact** flag (a global kill switch)
- Preferred language and preferred contact hours
- A categorised opt-out reason
- A change history through the chatter

### Document destruction and anonymisation (v18.0.3.0.0)

#### Retention calendar

- Retention rules per document type (contracts, invoices, HR files, projects, and so on)
- A mandatory legal basis for each rule (e.g. art. 2925 C.C.Q.)
- Active and semi-active retention periods in years
- A configurable final disposition: destroy, anonymise, archive permanently, transfer
- Built-in annual review with date tracking

**Rules included by default:**

| Code | Document type | Retention | Legal basis |
|------|---------------|-----------|-------------|
| `CTR-001` | Contracts | 6 years | Art. 2925 C.C.Q. |
| `FIN-001` | Invoices and tax documents | 7 years (6+1) | Tax Administration Act |
| `RH-001` | Employee files | 5 years (3+2) | Labour standards |
| `PRJ-001` | Project files | 5 years | Art. 2925 C.C.Q. |
| `COR-001` | Correspondence | 3 years | Practice |
| `MED-001` | Medical documents | 7 years | Health records regulation (OHS Act) |
| `SEC-001` | Credentials and passwords | 0 years | Security |
| `CST-001` | Consent registers | 3 years | Law 25 |

#### Document classification

- Classifies any Odoo record with its personal information categories
- 10 categories of personal information (identification, medical, financial, biometric, and so on)
- 4 sensitivity levels (public, internal, confidential, highly confidential)
- Direct and indirect identifiers
- A retention expiry date computed automatically
- **A model allowlist**: only models that can hold personal information may be classified (security)

#### Destruction register (immutable)

- A destruction register compliant with section 3.2 of the Private Sector Act
- **Total immutability**: no modification (except notes) and no deletion
- **SHA-256 chain**: each entry embeds the previous entry's hash — altering or deleting any link breaks the chain and becomes detectable
- **An integrity verification cron**: walks the register in order and reports any broken hash (v18.0.3.1)
- Automatic numbering (REG-YYYY-NNNNN)
- Links to destruction requests and campaigns
- Double protection: Python (`write()`/`unlink()` overrides) plus ORM record rules

#### Batch destruction campaigns

- A complete workflow: Draft → Scan → Review → Approval → Execution → Done
- Automatic scanning for documents past their retention under the calendar
- Per-line execution with individual error handling (no global abort)
- Automatic creation of destruction register entries for each destroyed document
- The option to skip individual documents

#### Anonymisation assessments (Regulation A-2.1, r. 0.1)

- Assessment against the 3 criteria of the anonymisation regulation (May 2024):
  1. **Individualisation**: can a person be singled out?
  2. **Correlation**: can data sets be linked?
  3. **Inference**: can personal information be deduced?
- Overall risk computed automatically (the highest of the 3)
- Automatic determination of whether the data is effectively anonymous
- Scheduled periodic reassessments with an automatic alert
- A reassessment chain (parent/child)

#### Right to erasure (s. 28.1)

- A server action from the contact record: "Request erasure of the data"
- Automatic creation of a destruction request covering all of the contact's classifications
- Secure destruction of credentials (cryptographic overwrite)
- An activity created for manually deleting the Nextcloud folder

#### Anonymisation is a contract (v18.0.6.0.0)

"Anonymise" used to archive the record and leave its fields in place, while the register
certified a destruction. It is now a contract between the engine and the model:

- the engine asks the model to anonymise itself (`_privacy_anonymize()`, which returns the
  fields it cleared) and **raises** when the model does not declare the method, or when it
  clears nothing. The document lands in "Documents NOT destroyed" with its reason, and
  nothing is certified;
- three anonymisers ship with the module — `ir.attachment` (payload emptied, and the file
  name replaced, since the name itself identifies), `res.partner` (name replaced, contact
  details, address, tax ids, comment and image cleared, record archived) and
  `privacy.consent.evidence` (file, note, IP address, user agent, snapshot, signature).
  `privacy.consent` refuses, because its subject is a required field: the person would
  stay named;
- `res.partner` also **refuses** when the record carries a user account, or an accounted
  journal entry that names it: clearing the record would rename the account and archive
  the record without removing a single access;
- the register receives the real scope. An anonymisation is recorded as a **partial**
  scope with the cleared fields listed, from the campaign path as from the request path,
  and a guard on `create()` refuses an "Anonymisation" entry that claims a whole record,
  or a partial scope that names no field. The entry carries the record's name **after**
  anonymisation: a register is immutable, and copying the old name into it would let it
  outlive its own erasure;
- **nothing is certified for nothing.** A request whose execution had no effect is no
  longer certified; a campaign line whose method removes nothing is skipped instead of
  being recorded, its classification staying to be handled; and the certificate counts
  only the categories actually reached, naming under "NOT destroyed" what was refused and
  why. An execution that removed nothing writes **nothing** to the immutable register —
  "Archive", "Manual review" and a request whose documents were all refused keep their
  trace in the execution log, the request's thread and a review activity, which can be
  corrected, rather than in a sealed table.

**Migration.** `migrations/18.0.6.0.0/post-migrate.py` switches the shipped retention rule
for consent registers (`CST-001`) from "Anonymise" to "Delete", only where it still holds
the shipped value: a tenant that chose its own disposition is left alone, and the change is
logged. Without it, a consent classified under that rule failed the same campaign line
every month, the consent anonymiser always raising, and the obligation was never met.

### The register keeps the person's word (v18.0.6.5.0)

The register of consents is a record of what each person said, and it now behaves
like one.

- **A refusal or a withdrawal stays the person's last word.** Archiving an entry no
  longer takes it out of the register: an archived refusal still counts wherever the
  register is read. An entry recorded by mistake is **voided for error** instead
  (button *Void for error*, privacy officer and privacy managers only): a reason is
  required, the entry keeps its status, dates and proofs, and it gains who voided it,
  when and why. A voided entry stays voided, nothing more is done from it, and what it
  had set off (blacklist, contact preference) is flagged by a to-do, not undone.
- **Decided facts are frozen.** Once a consent is granted, refused, withdrawn or
  expired, who it is about, its purpose and notice, how and when it was collected no
  longer change; a refused, withdrawn or expired consent never comes back (renew it or
  make a new request, which creates a new entry). The public link of a consent (token
  and term) is written by the system only.
- **"Done by the person" is proven.** A gesture is recorded as the person's own only
  when it arrives through one of the listed public pages (portal, signed link) and the
  subject is the person of the session. Unsubscribing from mailings counts as the
  person's choice only on those pages.
- **Ticking "marketing" again does not lift the blacklist** when the person's last word
  is a refusal or a withdrawal: a to-do goes to someone who can act.
- **Form of the consent.** Each consent records whether it is express or implied
  (`consent_form`). A purpose that requires express opt-in refuses an implied consent.
- **A request left unanswered is not an agreement.** An expired request does not lift
  the refusal before it.
- **Minors.** A person under 14 never answers alone, by any of the three paths (portal,
  signed link, staff): the person with parental authority does.

### Expiry set at grant (v18.0.6.4.0)

A consent that is born granted, or becomes granted, receives the expiry of its purpose
at that moment. The 30-day warning goes to someone who can open the consent: when the
author is the public account (a booking page, a form), it goes to a responsible user.

### Requests from persons concerned (v18.0.6.5.0)

A register of the requests a person makes about their information
(`privacy.rights.request`, menu *Privacy > Requests from persons*): access,
rectification, portability, withdrawal of consent, cessation of dissemination or
de-indexation, deletion, and complaints.

- A request moves from *Received* to *Identity verified*, *Being processed*, then
  *Answered*, *Declined* or *Closed without response*. A request is processed or
  answered only once the applicant's identity is verified and the way it was
  established is noted (a complaint excepted).
- The response is due 30 days after receipt; past that date, the Act deems the request
  refused. A daily job puts someone in charge, reminds them before the deadline
  (7 days by default) and flags what is overdue, as internal activities only. The
  dashboard counts open requests, those due within 7 days, and those closed late over
  the past year.
- The written response is a report. A refusal states its reasons, the provision it
  relies on and the remedies open to the person.
- Computerised information collected from the person can be exported in a structured,
  commonly used format.
- An intake route, `POST /privacy/rights/intake`, lets a form service file requests. It
  is **off by default** and answers 404 until both system parameters are set:
  `privacy_consent.rights_intake_enabled` to 1 and `privacy_consent.rights_intake_token`
  to a secret of at least 32 characters. It accepts one JSON object of at most 16 KiB,
  never links the request to a contact, and opens at most
  `privacy_consent.rights_intake_hourly_cap` requests an hour (20 by default).

### Privacy impact assessments (v18.0.6.5.0)

A register of the assessments that were made (`privacy.impact.assessment`), not a tool
to write them: the document is attached, with what shows the assessment was done, when,
on what and with whom. Two triggers: a project to acquire, develop or overhaul an
information system or an electronic service involving personal information, and a
communication of personal information outside the jurisdiction.

### Destruction keeps the proof (v18.0.6.5.0)

- **A consent that still justifies something is not destroyed.** A consent is the
  proof that a processing was allowed: while a document made under it remains (a
  meeting record, for instance), the consent and its evidence stay. The rule is held at
  `unlink()`, for everyone, the system account included; bridges declare what a consent
  still justifies (`_privacy_still_justifies()`).
- **The approval is recorded.** A destruction request keeps who approved it and the
  method approved; it is executed with that method. A request approved before approvals
  were recorded must be approved again.
- **Nothing destroyed, nothing certified.** A request that destroyed nothing because a
  document is held back for a reason that can be lifted (no valid anonymisation
  assessment, a consent kept as proof) raises and stays approved.
- **Anonymisation only when it is safe.** A right-to-erasure request without a valid
  anonymisation assessment deletes instead of anonymising, and says so before approval.
  An assessment allows anonymisation only when all three criteria are rated *very low*.
  The reassessment interval is capped at 60 months.
- Follow-up to-dos of the destruction register go to the privacy officer of the
  entries' company.

### Contacts integration

- A new **"Privacy (Law 25)"** tab on the contact record
- **Visual badges**: Marketing ✓/✗, Recording ✓/✗, Reference ✓/✗
- A list of active consents
- Quick action buttons:
  - Request a consent
  - View/edit the preferences

### Designated privacy officer (v18.0.5.6.0)

On an **organisation** contact, the "Privacy (Law 25)" tab records who is in charge of the
protection of personal information for that organisation, as Law 25 (s. 3.1) requires
every organisation to designate and publish:

- the **designated person** (a contact), the **reception address** where notices are
  sent, and the **public page** where the organisation publishes those details;
- changes are tracked in the chatter and reserved to *Privacy / Manager*; the fields are
  not copied when a contact is duplicated;
- a contact that designates, or is designated as, a privacy officer cannot be deleted
  while referenced, nor merged except by an administrator.

The address is never guessed: a module that sends a legal notice (such as
`privacy_breach_notice`) reads the designation as recorded and refuses to send without it.
For the company's own emails, the designated address is preferred to the system parameter
and to the company's general address.

### Projects integration

- A new **"Consents"** tab on the project record
- An overall status indicator (None / Pending / Partial / Complete)
- A list of consents linked to the project
- A button to request consents from the project's contacts

### Client portal (preference centre)

- A **"My privacy preferences"** page at `/my/privacy/preferences`, for people with a portal account and a session
- Consent emails do not lead there: they open the consent's public token page, which needs no account
- Self-service management of communication preferences
- Consent history
- Responses to pending consent requests
- A bilingual French/English interface

---

## Installation

### Prerequisites

- Odoo 18.0 Community Edition
- Dependent modules: `base`, `mail`, `project`, `portal`, `bluefox_branding`

### Procedure

1. **Copy the module** into your `addons` directory:
   ```bash
   cp -r privacy_consent /path/to/odoo/addons/
   ```

2. **Restart Odoo**:
   ```bash
   ./odoo-bin -c odoo.conf -u base
   ```

3. **Install the module**:
   - Go to *Apps*
   - Click *Update Apps List*
   - Search for "Consent tracking" or "privacy_consent"
   - Click *Install*

---

## Configuration

### 1. Configure the purposes

Go to **Privacy > Configuration > Purposes**

For each purpose, define:
- **Code**: a unique technical identifier
- **Name**: the displayed label
- **Plain-language summary**: the text presented to data subjects
- **Consent required**: yes/no
- **Express opt-in required**: for sensitive purposes
- **Default validity**: number of days (0 = unlimited)

### 2. Create the consent notices

Go to **Privacy > Configuration > Notices**

For each notice:
1. Associate a purpose
2. Write the content in French and English
3. Click **"Create a new version"**

### 3. Configure the security groups

| Group | Access |
|-------|--------|
| **Privacy User** | Read consents, classifications, register |
| **Privacy Manager** | CRUD on consents, classifications, campaigns. Can create destruction requests |
| **Privacy Officer** | Full administration. Can approve and execute destructions and assessments |

Users are assigned to groups through *Settings > Users*.

---

## Usage

### Requesting a consent

**From a contact:**
1. Open the contact record
2. Go to the "Privacy (Law 25)" tab
3. Click **"Request a consent"**
4. Select the purpose and the notice
5. Choose whether an email should be sent
6. Confirm

**From the Privacy menu:**
1. Go to **Privacy > Operations > Consents**
2. Click **Create**
3. Fill in the information and save
4. Click **"Send the request"**

### Granting a consent

- From the **client portal**: the contact responds directly
- From the **backend**: a user can click "Grant"
- The expiry date is computed automatically

### Withdrawing a consent

1. Open the granted consent
2. Click **"Withdraw"**
3. Select the withdrawal reason
4. Optionally, update the contact preferences
5. Confirm

### Reviewing the history

Every consent has a **chatter** showing:
- Status changes
- Emails sent
- Notes added
- Date changes

---

## Technical architecture

### Data models

**Consents:**
```
privacy.purpose               # Consent purposes
privacy.notice                # Notice templates
privacy.notice.version        # Immutable versions with a SHA256 hash
privacy.consent               # Consent records (mail.thread)
privacy.consent.evidence      # Evidence and attachments
privacy.contact.preference    # Communication preferences
privacy.consent.group         # Consent groups
privacy.dashboard             # Dashboard with KPIs (transient)
```

**Destruction and anonymisation:**
```
privacy.retention.policy             # Retention policies (per consent)
privacy.retention.calendar           # Retention calendar (per document type)
privacy.document.classification      # Document classification (personal information)
privacy.destruction.request          # Destruction requests (mail.thread)
privacy.destruction.register         # Immutable destruction register
privacy.destruction.campaign         # Batch destruction campaigns (mail.thread)
privacy.destruction.campaign.line    # Campaign lines
privacy.anonymization.assessment     # Anonymisation assessments (mail.thread)
```

**Electronic signatures:**
```
privacy.docuseal.config        # DocuSeal configuration
privacy.docuseal.template      # DocuSeal templates
privacy.libresign.config       # LibreSign configuration
privacy.libresign.template     # LibreSign templates
```

**Extensions:**
```
res.partner              # Privacy tab + badges + counters
project.project          # Consents tab + overall status
```

### File structure

```
privacy_consent/
├── __init__.py
├── __manifest__.py
├── controllers/
│   ├── portal.py
│   ├── docuseal_webhook.py
│   └── libresign_webhook.py
├── data/
│   ├── mail_template.xml
│   ├── mail_template_sequence.xml
│   ├── mail_activity_type.xml
│   ├── privacy_cron.xml
│   ├── privacy_retention_cron.xml
│   ├── privacy_retention_calendar_data.xml
│   ├── privacy_destruction_register_cron.xml
│   ├── privacy_purpose_data.xml
│   └── privacy_notice_data.xml
├── doc/
│   └── MANUEL_UTILISATEUR.md
├── models/
│   ├── mail_blacklist.py
│   ├── privacy_consent.py
│   ├── privacy_consent_evidence.py
│   ├── privacy_consent_group.py
│   ├── privacy_contact_preference.py
│   ├── privacy_notice.py
│   ├── privacy_notice_version.py
│   ├── privacy_purpose.py
│   ├── privacy_dashboard.py
│   ├── privacy_retention.py
│   ├── privacy_retention_calendar.py
│   ├── privacy_document_classification.py
│   ├── privacy_destruction.py
│   ├── privacy_destruction_register.py
│   ├── privacy_destruction_campaign.py
│   ├── privacy_anonymization_assessment.py
│   ├── privacy_email_sequence.py
│   ├── privacy_docuseal_config.py
│   ├── privacy_docuseal_interface.py
│   ├── privacy_docuseal_template.py
│   ├── privacy_libresign_config.py
│   ├── privacy_libresign_interface.py
│   ├── privacy_libresign_template.py
│   ├── project_project.py
│   └── res_partner.py
├── report/
│   ├── privacy_destruction_certificate.xml
│   └── privacy_consent_certificate.xml
├── security/
│   ├── ir.model.access.csv          # 55 ACLs
│   └── privacy_security.xml         # 3 groups, 14 record rules
├── views/
│   ├── menu_views.xml
│   ├── portal_templates.xml
│   ├── privacy_consent_views.xml
│   ├── privacy_consent_group_views.xml
│   ├── privacy_dashboard_views.xml
│   ├── privacy_destruction_views.xml
│   ├── privacy_destruction_register_views.xml
│   ├── privacy_destruction_campaign_views.xml
│   ├── privacy_anonymization_assessment_views.xml
│   ├── privacy_retention_views.xml
│   ├── privacy_retention_calendar_views.xml
│   ├── privacy_document_classification_views.xml
│   ├── privacy_email_sequence_views.xml
│   ├── privacy_docuseal_views.xml
│   ├── privacy_libresign_views.xml
│   ├── privacy_evidence_views.xml
│   ├── privacy_notice_views.xml
│   ├── privacy_preference_views.xml
│   ├── privacy_purpose_views.xml
│   ├── project_views.xml
│   └── res_partner_views.xml
├── tests/
│   ├── test_privacy_dashboard.py
│   ├── test_privacy_docuseal.py
│   ├── test_privacy_email.py
│   ├── test_privacy_portal.py
│   └── test_privacy_retention.py
└── wizards/
    ├── privacy_consent_request_wizard.py
    ├── privacy_consent_request_wizard_views.xml
    ├── privacy_consent_withdraw_wizard.py
    ├── privacy_consent_withdraw_wizard_views.xml
    ├── privacy_docuseal_send_wizard.py
    └── privacy_libresign_send_wizard.py
```

---

## Security and compliance

### Audit trail

- All the main models inherit `mail.thread`
- Critical fields (`status`, `expires_at`, and so on) carry `tracking=True`
- Every change is logged in the chatter

### Notice integrity

- Notice versions are **immutable** once used
- A **SHA256** hash is generated automatically
- The content of a version linked to consents cannot be modified

### Data isolation

- Per-**company** security rules (multi-company) on every model
- **Portal** users see only their own data
- Graduated access by group (User < Manager < Officer)

### Security hardening (v18.0.3.0.0)

- **Immutable register**: double protection, Python plus ORM rules (no unlink)
- **A model allowlist** for document classification
- **Access rights verified** before any `sudo()` operation in destructions
- **Python group checks** on every sensitive action (approve, execute)
- **State transition constraints** on anonymisation assessments
- **Validation of destruction methods** (unexpected values rejected)
- **Secured cron approval**: only requests with a policy are auto-approved
- **Per-company isolation** for destruction requests and classifications

### Law 25 compliance

| Requirement | Implementation |
|-------------|----------------|
| Manifest consent (s. 14) | An explicit workflow with timestamping |
| Clear language (s. 14) | A mandatory "plain-language summary" field |
| Per purpose (s. 14) | One purpose = one consent record |
| Evidence (s. 14) | The `privacy.consent.evidence` model with attachments |
| Withdrawal (s. 14) | A wizard with a reason and propagation to the preferences |
| Expiry | A daily cron plus alerts 30 days ahead |
| Minors under 14 (s. 14) | A "given by" field for the legal representative |
| Destruction (s. 23) | Destruction requests plus an immutable register |
| Governance (s. 3.2) | A retention calendar plus a destruction register |
| Right to erasure (s. 28.1) | A server action from the contact record |
| Anonymisation (Reg. A-2.1) | Assessment against the 3 criteria with periodic reassessment |

---

## Client portal

### Available URLs

| URL | Description |
|-----|-------------|
| `/my/privacy/preferences` | Preference centre |
| `/my/privacy/consents` | Consent history |
| `/my/privacy/consent/<id>` | A consent's detail |
| `/my/privacy/consent/<id>/respond` | Responding to a request |

### Features

- **Preference management**: turning communications on/off per channel
- **A "Do not contact" button**: global opt-out
- **History**: seeing every past and present consent
- **Responding to requests**: granting or refusing directly

---

## Automations

### Scheduled jobs (cron)

| Job | Frequency | Action |
|-----|-----------|--------|
| Expiry check | Daily | Creates a to-do 30 days before expiry, once per expiry date; skipped when the renewal is already granted |
| Marking expiries | Daily | Moves the status to "Expired" |
| Auto-expiry of pending requests | Daily | Expires consents left unanswered |
| Processing email sequences | Daily | Sends the scheduled reminders and renewals |
| Creating destruction requests | Daily | Creates requests according to the retention policies |
| Processing scheduled destructions | Daily | Approves and executes the due requests |
| Reassessment check | Daily | Flags anonymisation assessments that are due |
| Register integrity check | Daily | Recomputes the SHA-256 chain and alerts on alteration |

### Email templates

- **Consent request**: sent on a new request
- **Expiry warning**: available for manual or automated sending
- **Automated sequences**: configurable email sequences (reminders, renewals)
- **Your link**: the consent's link, worded for its state; sent from an expired link's page and by the "Envoyer lien portail" button

Since 18.0.5.3.0 these six emails carry only their content, in both languages:
the shared mail layout (`bf_onboarding_base.bf_mail_layout`, which
`bluefox_branding` replaces with its own) dresses them at sending time, through
the template's `email_layout_xmlid`. The title of the former header becomes an
eyebrow, and the "Preferences" link to the person's portal stays under the
content. The templates are `noupdate`: the migration strips every stored
language with the same tool as the source, and leaves a body rebuilt by hand as
it is (without the shared layout, so it is not dressed twice).

Since 18.0.5.5.0 a seventh template, "Your link", sends the consent's link with the
text and button of its state. All these emails go to the same recipients as the
request (a minor's legal guardians who have an email address), and each one pushes
the public link's deadline back by 90 days without changing the token, including an
email written in the composer.

---

## Dependencies

| Module | Use |
|--------|-----|
| `base` | The `res.partner` model, base infrastructure |
| `mail` | Chatter, activities, email templates |
| `project` | Extending the `project.project` model |
| `portal` | Client portal controller and templates |
| `bluefox_branding` | Branded email and report templates |

| Python dependency | Use |
|-------------------|-----|
| `cryptography` | Encrypting passwords and API keys |
| `dateutil` | Computing reassessment dates (relativedelta) |

### Optional companion modules — regulatory frameworks (v18.0.4.0.0)

Law 25 (Quebec) is built into the main module, and **no companion module is
required** for default use. To serve other jurisdictions, install one or more of
the following data-only modules (they depend only on `privacy_consent`):

| Module | Framework added | Authority |
|--------|-----------------|-----------|
| `privacy_framework_gdpr` | GDPR (European Union) | national supervisory authority / EDPB |
| `privacy_framework_uk` | UK GDPR / Data Protection Act 2018 | ICO |
| `privacy_framework_pipeda` | PIPEDA (federal Canada) | OPC |
| `privacy_framework_nz` | Privacy Act 2020 (New Zealand) | OPC NZ |

---

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `privacy.consent.request.wizard`
- `privacy.consent.withdraw.wizard`
- `privacy.dashboard`
- `privacy.docuseal.send.wizard`
- `privacy.libresign.send.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2028-12-27, this version converts automatically to
  **LGPL-3.0-or-later**.

## Disclaimer

This module is provided as-is, without warranty of any kind. Use at your own
risk. Les services de consultation Blue Fox, Inc. assumes no liability for any damages arising from the use of
this software.

---

## Support

To report a problem or suggest an improvement, contact the technical team or
open a ticket in the repository.

---

## Version history

| Version | Date | Description |
|---------|------|-------------|
| 18.0.6.5.0 | 2026-12-25 | The register keeps the person's word: an archived refusal or withdrawal still counts, an entry recorded by mistake is voided for error with a reason, decided facts are frozen, "done by the person" is proven, ticking "marketing" again does not lift the blacklist after a refusal, express or implied form recorded, an unanswered request is not an agreement, minors under 14 answer through the person with parental authority. New registers of requests from persons concerned (30-day deadline, written response, export, intake route off by default) and of privacy impact assessments. Destruction keeps a consent while it still justifies something, records the approver and the approved method, and anonymises only with a valid assessment rated very low on all three criteria. |
| 18.0.6.4.0 | 2026-12-25 | A consent that is born or becomes granted receives the expiry of its purpose; the 30-day warning goes to someone who can open the consent. |
| 18.0.6.3.0 | 2026-12-16 | A consent request never touches an existing account, archived ones included: it no longer fails on the duplicate login or opens a second, active portal account, nor fails when the address is another contact's login. |
| 18.0.6.2.0 | 2026-12-14 | Expiry warning: the daily job remembers the expiry date it warned about (`expiry_warning_for`), so a to-do marked done or cancelled no longer comes back the next morning; a new expiry date gets a new warning. A consent whose renewal is already granted is not warned; a renewal still pending, refused or withdrawn leaves the warning in place. A to-do added by hand holds the warning while it is open but does not count as given. The deadline is never in the past, read in the assignee's time zone. The migration marks as warned every consent whose warning to-do already exists, open or done. |
| 18.0.6.1.0 | 2026-12-03 | English source, French in `i18n/fr_CA.po`: an English-speaking user sees the module in English, company form included. The destruction register, its certificates, the execution log, scheduled actions and tracked values are written in the company's language (else French when installed), whoever runs them. Selection labels are read translated everywhere. The migration moves French values to their language and keeps tenant edits. |
| 18.0.6.0.2 | 2026-11-29 | Each wizard is readable by its author only (see « Wizards are owner-scoped »). |
| 18.0.6.0.0 | 2026-11-16 | Anonymisation becomes a contract: the engine asks the model to anonymise itself (`_privacy_anonymize()`) and raises when the model does not declare the method or clears nothing, so the document lands in "Documents NOT destroyed" with its reason instead of being certified. Three anonymisers ship with the module (`ir.attachment`, `res.partner`, `privacy.consent.evidence`) and `privacy.consent` refuses, its subject being required; `res.partner` also refuses a record that carries a user account or an accounted journal entry naming it. The register receives the real scope — an anonymisation is recorded as partial with the cleared fields listed, and a guard on `create()` refuses an "Anonymisation" entry that claims a whole record, or a partial scope naming no field; the entry carries the name after anonymisation, not before. Nothing is certified for nothing: a request or a campaign line whose execution removed nothing is no longer certified or recorded, the certificate counts only the categories actually reached, and an execution that removed nothing writes no register entry at all, its trace staying in the execution log, the thread and a review activity. Migration: the shipped `CST-001` rule switches from "Anonymise" to "Delete" where it still holds the shipped value |
| 18.0.5.6.0 | 2026-10-08 | Designated privacy officer on organisation contacts (person, reception address, public page), tracked and reserved to privacy managers; such contacts cannot be deleted while referenced nor merged except by an administrator. The company's privacy emails prefer the designated address. Used by `privacy_breach_notice` to address legal notices |
| 18.0.5.5.0 | 2026-10-02 | Emails: every email that carries the public link extends it by 90 days with the same token, including an email written in the composer (from the record or in bulk from the list); the links in earlier emails come back to life with it. New "Your link" template (`mail_template_consent_link`), whose text and button follow the consent's state: it serves the new link requested from an expired link's page and the "Envoyer lien portail" button, which both sent the request even for a granted consent. Reminders, the renewal confirmation and the link go through the same sending path as the request: for a minor, to those legal guardians who have an email address, never to the child. The templates' "To" field gives the same recipients for a manual send (the six `noupdate` templates are migrated only while they still hold the shipped value). The chatter note records an SMTP failure as a failure, and a reminder that did not go out is not counted |
| 18.0.5.4.0 | 2026-10-02 | Emails: no consent email leads to the preference centre any more; it needs a session, so a person without an account landed on the login screen. The request, the reminders and the expiry notice drop that link (their main button already opens the consent's token page); the button of the two confirmations (granted, renewed) opens the consent's token page, where the consent can be withdrawn. The request's 4-hour "choose a password" link is removed. English fallbacks ("No expiry", "Soon", "No description available."); the `noupdate` templates are migrated language by language |
| 18.0.5.3.0 | 2026-10-01 | Emails: the six consent templates drop their own shell, one per language, and use the shared mail layout (`email_layout_xmlid`); the header title becomes an eyebrow and the link to the person's preferences stays under the content. The `noupdate` templates are migrated language by language, all or nothing per template; a body rebuilt by hand is left as it is, without the shared layout |
| 18.0.5.2.0 | 2026-09-28 | **Security.** A public token link is valid for 90 days (`access_token_expires_at`); once expired it no longer opens the consent and offers to email a new one to the address on file, which voids the old token. Migration: tokens already issued get 90 days counted from the upgrade |
| 18.0.5.1.3 | 2026-09-28 | **Security.** The Fernet key is read from `privacy_consent_fernet_key` in odoo.conf (then `BF_PRIVACY_CONSENT_FERNET_KEY`), the same key as the former system parameter, taken over as is; without it, the module falls back to the database parameter with a warning in the log |
| 18.0.5.1.2 | 2026-09-27 | **Security.** A replayed DocuSeal notification is answered "Already processed" without side effects (a completed consent could be pushed back to expired, documents were downloaded again) |
| 18.0.5.1.1 | 2026-09-27 | **Security.** DocuSeal and LibreSign secrets are restricted to privacy managers, encrypted columns to administrators; the manager configuration form and sending now work for non-admin managers. The request wizard escapes names and e-mails in its recipient preview (stored XSS). A **withdrawn** consent can no longer be re-granted from the old public link. Public tokens are compared in constant time. A replayed LibreSign `file_signed` is idempotent |
| 18.0.5.0.1 | 2026-09-11 | Multi-company fix: the logo in branded emails and public pages now goes through `/brand/logo/<company>[/<variant>]` (bf_onboarding_base) instead of `/web/image/res.company/...`. The latter only serves the real image for the company of the website and returns Odoo's grey placeholder **with an HTTP 200** for every other one, so a secondary company's logo vanished from emails with no error code to show for it |
| 18.0.4.3.2 | 2026-08 | **Fix, blocking**: every consent mail template opened with a `getattr(...)` expression. `getattr` is not in QWeb's evaluation context, so evaluating it raised a `TypeError` that QWeb wrapped into a `QWebException`: the template did not render at all and **no mail went out**. Seven occurrences across the three data files, replaced with `('company_id' in object._fields and object.company_id) or user.company_id`. Note for existing installs: the three files are `noupdate="1"`, so an upgrade does not rewrite `mail.template` records that already exist. |
| 18.0.4.3.1 | 2026-08 | Security hardening pass across the repo: the consent evidence record stored a client-supplied `X-Forwarded-For` as its IP address, meaning the person consenting chose the value written to their own audit trail. Socket peer only now. |
| 18.0.4.3.0 | 2026-07 | The DocuSeal and LibreSign webhooks read `request.jsonrequest`, removed from Odoo in 17.0; a bare `except` swallowed the `AttributeError`, so every call answered `{"status":"error","message":"Invalid JSON"}` regardless of its payload. Both routes move to `type="http"` with `request.get_json_data()` and answer through `make_json_response`, so the status code carries meaning (400 unparseable, 401 rejected, 200 accepted). |
| 18.0.4.2.0 | 2026-07 | Security: nine missing record rules, so records hanging off a company-scoped parent escaped the boundary protecting the parent itself. `privacy.consent.evidence` had no rule and no `company_id`, leaving the forensic proof (IP address, user agent, and a snapshot naming the data subject) readable across companies while the consent it belongs to was correctly hidden; `privacy.notice.version` leaked the full legal body of every notice. |
| 18.0.4.1.0 | 2026-07 | **Branded** consent portal: the portal templates consume the `--brand-primary` / `--brand-dark` variables from `report_brand_*` instead of hardcoded colours, falling back to the defaults |
| 18.0.4.0.0 | 2026-06 | **Multi-framework** engine: a `privacy.framework` model (plus legal bases and data subject rights), a per-company default framework overridable per record, parameterised emails and certificates. Law 25 built in, plus GDPR / UK GDPR / PIPEDA / Privacy Act 2020 (NZ) companion modules. Law 25 is **unchanged** (identical rendering, destruction register integrity chain preserved) |
| 18.0.3.1.0 | 2026-04 | SHA-256 chained destruction register (each entry embeds the previous one's hash) plus an integrity verification cron (the 8th scheduled job) |
| 18.0.3.1.4 | 2026-06 | Documentation and metadata synchronisation (licence/LICENSE). See the git history for details. |
| 18.0.3.0.1 | 2026-04-11 | QA fixes: 17 `action_*` methods with no XML-RPC return, a missing `secure_wipe` selection, register ACL (notes editable by the Officer), the PDF certificate redirected to the QWeb report, README codes corrected |
| 18.0.3.0.0 | 2026-04 | Document destruction and anonymisation: retention calendar, document classification, immutable destruction register, batch destruction campaigns, anonymisation assessments (Reg. A-2.1), right to erasure, full security audit |
| 18.0.2.0.0 | 2026-02 | Added the complete user manual, DocuSeal integration, retention policies, destruction certificates |
| 18.0.1.0.0 | 2026-01 | Initial release |

