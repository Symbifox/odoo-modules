# Employee Experience: Meeting feedback (`bf_employee_experience_pulse_meeting`)

The people who attended a meeting say, anonymously, whether a meeting was the
right format. The organizer learns it once the month (or quarter) is over,
never one meeting at a time.

Auto-installs when `bf_employee_experience_pulse` and `bf_meeting` are both
present. Nothing is sent until HR activates it: **Employee Experience > Pulse >
Meeting feedback** creates the "Meetings" continuous campaign of the current
company as a **draft** and opens its form. HR chooses who reads a person's
results and the publication rhythm (monthly or quarterly), then opens it with
its button. Once open, the rhythm is fixed and readership can only tighten,
which is why both are set before (18.0.1.0.1; the 18.0.1.0.0 menu opened the
campaign at once with the defaults).

## The problem

Organizers rate their own meetings more favourably than the people who attend
them (Rogelberg's meeting research). Nobody tells them otherwise, because the
only honest channel is anonymous and no one builds one for a single meeting.

## What happens

1. A meeting report goes out: direct send, the email wizard, or "mark as sent
   manually". The three paths invite; a second send invites nobody twice.
2. Each **employee marked present** receives one question, at most **once per
   organizer and per period**, with four choices
   (it needed a meeting, useful but too long, I did not need to be there, an
   email would have been enough) and an optional comment. The organizer and
   external attendees are not asked; the customer keeps `bf_cx_meeting`.
3. The answer counts in three nested segments: the **series** (when the
   meeting has one), the **organizer**, and the **company**.
4. When the period is over (plus a grace week), the pulse publishes it once.
   A recurring series whose "an email would have been enough" share crosses
   the threshold (40 % by default) gives its organizer a review activity,
   with the series' cost in person-hours.

⚠️ An attendance is "present" by default in `bf_meeting`. If absences are never
corrected, "present" means "invited", and people who were not there are asked.

## What protects the people who answer

Everything the pulse already guarantees: two registers with no link between
them, no log columns, batched and shuffled flushing, and a threshold of five
respondents that cannot be lowered. This module adds nothing that names a
person in the answer register.

Two things matter specifically here, both enforced by the pulse 18.0.1.3.0:

* **People, not lines.** A person answers at most once per organizer and per
  period: a score is an average of answers, and someone present at every one of
  an organizer's meetings would otherwise weigh as many times, with the
  organizer, who knows the attendance, reading their answer in the result.
  Respondents are counted as distinct people on the invitation register.
* **No reading by subtraction.** Segments are nested. Publishing the company
  and one organizer would reveal the others; publishing a series would reveal
  the organizer's meetings outside it. The pulse also hides, by complement,
  any segment whose publication would leave fewer than five people readable
  by difference.

The review activity sits on the **series score**, which only its readers see,
not on the meeting record: there, its mere presence told every attendee that
40 % or more found an email would have been enough. It still carries **no
feedback figure**: it gives the cost and points the organizer to their results.

## Who reads what

Set on the campaign (**Who reads a person's results**), per company:

| Setting | Organizer | Their manager | HR |
|---|:-:|:-:|:-:|
| The owner only (default) | ✅ | | company-wide only |
| The owner and their manager | ✅ | ✅ | company-wide only |
| The owner, their manager and HR | ✅ | ✅ | ✅ |

The invitation email and the answer page state the setting before anyone
answers. Once the campaign is open, the setting can only be **tightened**: the
people who answered were told who would read. To loosen it, close the campaign
and open a new one.

⚠️ "Their manager" is the manager on the organizer's employee record when the
period is published. Someone who can edit employee records (HR) could set
themselves as manager just before and read that period. The record's history
shows it; nothing blocks it.

The invitation registry of a continuous campaign is closed to HR: it showed
who had answered how many invitations, which bounded a person's answers in
the company-wide breakdown. The personal answer link in the invitation email
is readable by the invited person only, not by the organizer who sent the
report nor by HR.

Organizers read their results under **Meetings > My meeting feedback**.

## What it does not do

* No result per meeting.
* No figure for a manager or HR unless the company chose it.
* No points or badges for answering.
* It is a trend indicator. No study validates this exact wording.

## Requirements

* `bf_employee_experience_pulse` 18.0.1.3.0 or later (continuous campaigns).
* `bf_meeting`.

## Languages

Labels and messages are written in English in the source; the French ships in
`i18n/fr_CA.po`. The invitation goes out in the invited person's language.

## Tests

`tests/test_pulse_meeting.py`: the draft the menu creates, who is invited and who is not, the three send
paths, no double invitation, segment hierarchy, the reading setting, the series
review and what its activity does not say, readable labels, person-hours.

```
odoo -d <database> -u bf_employee_experience_pulse_meeting --test-enable \
     --test-tags /bf_employee_experience_pulse_meeting --stop-after-init
```

## Changelog

### 18.0.1.1.0

- The invitation leaves from the follow-up queue of `bf_meeting` (18.0.3.85.0), 24 hours after a
  report is sent **by Odoo**. A report declared sent by hand, dragged to "Sent" or written over
  RPC invites nobody. A person already asked something else about the same meeting is not
  invited again.

### 18.0.1.0.2

- The French invitation now reads "Vous avez participé à la rencontre X. Était-ce
  le bon format ?" instead of "Vous étiez à X. Une rencontre était-elle le bon
  format ?". The email template is `noupdate`, so a migration replaces the old
  sentence in its French translations; a template the company has already
  edited is left as is.

### 18.0.1.0.1

- The menu creates the campaign as a draft, so HR sets readership and rhythm
  before opening it.

## Licence

BUSL-1.1. Each version converts to LGPL-3.0-or-later on its Change Date, two
years after publication. See `LICENSE`.
