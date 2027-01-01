# Reporting channel (`bf_signalement`)

An employee reports a problem, a behaviour or a situation, in their own name
or confidentially. A designated person receives it and follows it up. The
person who reported sees where their report stands, never the work done on it.

The Act respecting labour standards (Québec, s. 81.19) asks every employer for
a harassment prevention policy that says how to report, who receives, what
follow-up is given, how people are protected and how confidentiality is kept.
This module carries the path. The policy stays the employer's own: link it in
the settings and it shows on the form and on the receipt.

## Who does what

| Role | Can |
|---|---|
| Any employee | **Reporting channel > Report a situation**, then follow it in **My reports** |
| Reception (the list of each company, in Settings) | Read and handle the reports of the companies whose list names them, except those about themselves or made by themselves |
| Administration | Set the policy link and the external recourse address. It does **not** read the reports |

## Named or confidential

The person chooses. In both cases the reception knows who reported.
*Confidential* means nothing is revealed to the person concerned, or to anyone
else, without their agreement; a banner says so on the report. They can give
that agreement from their receipt, with one click; nobody else can.

There is no anonymous mode on purpose: nobody can follow up with an anonymous
person, and the anonymous channel already exists in the employee pulse
(`bf_employee_experience_pulse`), which links here through
`bf_employee_experience_pulse_signalement`.

## Nobody receives a report about themselves

Each company lists its reception in Settings > Reporting channel. Access to a
company is not enough: only the people on its list receive and read its
reports. Being put on a list gives the access rights (group *Reporting channel:
receives the reports*). A change of the list is told by email to the people
before and after, with who made it.

A report goes to the reception list of the company, minus the person
concerned (frozen when the report is sent, from their employee record) and the
person who reported. They get a to-do activity and an email that says nothing:
neither the nature, nor who, nor who is concerned.

If nobody is left, the report goes to the company's **external recourse
address** (an external HR adviser, for example). That email carries the report
itself, since the recipient has no access here. It is sent at once and never
waits in the outgoing queue, which the administration can read; if it cannot
leave, it is discarded, content included, and retried every hour.

If there is no external address either, the report is kept, marked *No
recipient*, the person who reported is told so (and pointed to their policy and
the CNESST), and the administration gets a contentless email asking it to
designate someone. The report leaves on its own once someone can receive it.

## What the person who reported sees

A receipt, separate from the report: reference, date, what they wrote, the
state (received, being handled, closed), who it went to (the designated person,
the external recourse, or nobody yet), the policy link, and, once closed, the
**closing word** the reception wrote for them. Never the notes, the activities
or the exchanges of the reception. They get a short email each time the state
changes, with nothing else in it.

## Safeguards

* The report is created by a dialog, as the superuser, in the name of the
  person: they never get read access to it (reading it would show the work of
  the reception).
* Everything the system writes (report, activities, emails) is written as the
  superuser, never under the uid of the person who reported.
* The facts, the person who reported, the person concerned and the identity
  choice cannot be rewritten, through the screen or RPC.
* Nobody follows a report, not even the reception (the followers table is
  readable by every employee). Only the reception can be assigned an activity
  on it. A message on a report can name the reception only, on every path
  (chatter, mention, edit, Cc), and its notifications stay in Odoo, never by
  email. A report receives no email (the mail gateway cannot inject into it).
* Every email of the channel is created as the superuser, tied to no record,
  carries the internal headers `X-BF-Sans-Suivi` and `X-BF-Signalement`, and
  its `mail_tracking` records (if that module is installed) are deleted when it
  is sent.
* The external recourse address is frozen on each report when it is sent: a
  later change of the setting never reaches existing reports, and an address
  that belongs to the person concerned or the person reporting is refused. A
  change of the setting is told to the old address, the new one and the
  reception.
* The person concerned is chosen among the employees the reporter can see; a
  forged id of another company is refused, and its name never shown.
* A report cannot be deleted before two years after it was closed, on any
  deletion path. A superuser who first rewrites the closing date is not
  stopped: the superuser also bypasses the frozen statement.

## Limits

* An administrator can add themselves to a reception list. The module does not
  prevent it, but tells the reception; the organisation's policy and its access
  reviews do the rest.
* A person concerned named in free text (someone without an employee record)
  cannot be excluded automatically; the form says so.
* Deleting the user or employee record of a person involved is refused, and
  the error names the reporting channel: whoever tries learns that a report
  involves that person. Archive instead.
* A report sent to the external recourse is followed up outside Odoo; its
  state stays "Received" unless someone in the reception handles it later.

## Settings

**Reporting channel > Settings**: the policy link and the external recourse
address, per company.

## Requirements

* Odoo 18.0 Community, with `hr` and `mail`.
* Optional: `bluefox_branding` (or any module that provides
  `bluefox_branding.bf_mail_layout`). The channel's emails then go out in the
  company's email layout; without it they use Odoo's light notification layout.
* Optional: `bf_employee_experience_pulse`. With both installed,
  `bf_employee_experience_pulse_signalement` auto-installs and points the
  anonymous pulse to this named channel.

## Languages

Labels, messages and emails are written in English in the source; the French
ships in `i18n/fr_CA.po`. Each email goes out in its recipient's language.

## Changelog

### 18.0.1.0.1

- First public version. Every email of the channel, the settings notices
  included, goes out in the company's email layout; no colour outside the
  company's palette.

## Licence

BUSL-1.1. Each version converts to LGPL-3.0-or-later on its Change Date, two
years after publication (this version: on 2029-01-01). See `LICENSE`.
