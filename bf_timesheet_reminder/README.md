# Timesheet reminder (`bf_timesheet_reminder`)

Sends one or more contacts an end-of-day e-mail listing a client's active
projects, to remind them to fill in their timesheet.

## Why it lives in Odoo

The reminder used to be a recurring calendar event with an e-mail
notification. It stopped arriving without anyone noticing, and there was no way
to check whether the e-mail had left. In Odoo:

- **sending is verifiable**: each reminder leaves a `mail.mail` whose state you
  can read, so "I never got it" is settled instead of guessed;
- **the list follows the engagements**: projects are read at send time, not
  repeated as frozen text;
- **nothing expires silently**: there is no end of recurrence, and when no
  project is active the e-mail still goes out and says so.

## Configuration

`Settings › Technical › Timesheet reminders`

| Field | Role |
|---|---|
| Recipients | Contacts (`res.partner`) who receive the reminder; they need not be Odoo users |
| Client | The projects listed are those of this contact or its child contacts |
| Active stages | Only projects in these stages are listed; empty = every stage |
| Excluded projects | Projects never listed (templates, dormant engagements) |
| Send hour | Local hour, 0 to 23 |
| Time zone | The zone in which the send hour is read |
| Weekdays only | Nothing on Saturday or Sunday |

Two buttons, for whoever may **edit** the reminder (administrators):
**Send now** (to the configured recipients, marks the reminder as sent for the
day) and **Test (me only)** (to yourself, without marking it). Employees can
read reminders but cannot trigger them, by button or by RPC: the project list
is read with elevated rights, so a test sent to oneself would otherwise show a
client's projects to someone who cannot open them.

## Scheduling

The scheduled action runs every hour. For each active reminder it compares the
current hour with `send_hour` **in the reminder's time zone**, skips weekends if
asked, and checks that nothing has left yet for the local day. A failing
reminder is logged without stopping the others.

## Implementation choices not to undo

- **`email_to` only, never `recipient_ids` as well.** Filling both sends two
  messages to the same recipient with the same `Message-ID`, which no client
  de-duplicates.
- **`email_from` = the company's address.** When the outgoing server's
  `from_filter` is a full address, sending from another address would have the
  `From` silently rewritten.
- **Headers are sanitised** (`sanitize_header`): a CR/LF in a subject or an
  address does not inject; it would make the message fail to build and
  `mail.mail` fall into `exception` with nobody noticing.
- **Everything taken from a record is escaped** in the e-mail body: project,
  stage, contact and company names. The company name is read, never hard-coded.
- **Brand colours are read defensively** (`report_brand_dark` /
  `report_brand_primary`, from an optional branding module): the module stays
  installable on its own, with a default palette.

## Languages

The module is written in French; there is nothing to translate into `fr_CA`.

## Tests

```
odoo -d <db> -i bf_timesheet_reminder --test-enable --test-tags /bf_timesheet_reminder --stop-after-init
```

21 tests: project selection (stages, exclusions, archives, other client,
order), sending (one message, no duplicate, recipient without e-mail, subject
without line break, "no project" case, escaping, company name), who may send,
and scheduling (right local hour, not twice a day, next day yes, weekend,
archived reminder, a failing reminder does not stop the others).

## History

### 18.0.1.1.0

Up to 18.0.1.0.1, any employee could trigger **Send now** or **Test (me only)**
over RPC, the latter mailing them a client's project list read with elevated
rights; and project, stage and contact names went into the e-mail's HTML
unescaped. Both fixed, with tests. The e-mail no longer hard-codes the
publisher's name.

## Licence

LGPL-3, see `LICENSE`.
