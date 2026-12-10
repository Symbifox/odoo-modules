# Approvals (`bf_approval`)

Making sure everyone agrees with a document, meeting notes or a decision usually
ends up in a spreadsheet: one row per person, a column for the answer, another
for the date, and someone who chases the late ones. This module keeps that
table in Odoo, next to the record being approved.

## What it adds

**An approval request on any record.** An administrator chooses the models
where "Request approval" appears in the Action menu (Approvals > Configuration >
Models with approvals). The request can also be created from the Approvals app.

**Approvers are contacts.** Colleagues with an account, or outside guests who
have none. Colleagues get an activity in their to-do list and answer in Odoo.

**Outside guests answer through a personal link.** When the request is sent,
each outside guest receives an email with a link that is theirs alone. It opens
a page in their language (their contact's, otherwise the requester's), in the
colours and with the logo of the request's company: the subject, who asks, the
record, the deadline, the message, and the document to download with its
fingerprint. They answer "I approve" (a comment is optional) or "I request
changes" (a reason is required). The answer is written to the request's thread
as theirs, "through their personal link", with the time, IP address and browser
kept for administrators. An answer given no longer changes; the page then shows
it. The page does not show the other approvers.

- *A code by email, if the request asks for it* ("Ask outside guests for a
  code", fixed when the request is sent). Until the guest types a 6-digit code
  emailed to them, the page shows only what the invitation email already says
  (subject, requester, record, deadline): not the message, not the document,
  and no answer is accepted.
  The code is sent only when they click "Email me a code" (mail filters that
  open links to check them do not trigger it); it lasts 10 minutes, works once,
  allows 5 tries, and at most 10 codes are sent in a row (an hour after the
  last one, or when the requester sends the link again, codes can be sent
  again). The check holds for that browser only, before and after the answer: a
  forwarded link opens nothing for someone else, not even once the guest has
  answered. With a code, the invitation email leaves out the request's message.
- *Reminders.* Outside guests who have not answered get their link again by
  email every 3 days, 3 times at most (system parameters
  `bf_approval.reminder_interval_days` and `bf_approval.reminder_max`). The
  requester can turn reminders off on a request, or send the link again by hand
  from the approvers list. Colleagues are not emailed: they have their activity
  (an archived colleague stays a colleague).
- *The address the link went to.* Reminders and codes go to the address the
  link was first sent to ("Link sent to" in the approvers list), not to whatever
  the contact's address becomes: someone who edits the contact does not
  redirect them. If the address was wrong, correct it on the contact, and an
  approvals manager sends the link again: the guest gets a new link, and the
  old one stops working. The requester alone cannot send it to a new address.
- *Guards.* The link is compared in constant time; ten wrong links for one
  approver from the same address within five minutes block that approver's link
  from that address for a while (other guests behind the same address are not
  cut off). The emails carrying a link are attached to no record and created by
  the system, so no one in Odoo can read someone else's link, the requester
  included. Replacing an approver gives the new person a new link, and clears
  the previous person's comment: the old link stops working. A colleague who
  opens their own link is sent to Odoo, where they answer as themselves; a
  signed-in user who answers through a guest's link is named in the thread as
  the one who recorded it.
  The page is never indexed, cached or framed, and sends no referrer. The
  document is served as a download, and only while it still has the fingerprint
  taken when the request was sent.
- An outside guest needs a valid email address on their contact: the request is
  refused at sending otherwise.

**Each person gives their own answer.** "Approve", or "Request changes" with a
reason (a small window asks for it if it was not written beforehand). No one
answers for someone else, an answer is never edited directly, and an answer
given is kept: it cannot be removed, nor can the line change person.

**A request for changes does not stop the round.** Everyone still answers. The
request is approved when every required answer is in and no one asked for
changes; otherwise it ends as "Changes requested". To start over, "Start a new
round" creates a new request with the same approvers; the previous one stays as
the record of who answered what.

**Optional approvers.** An approver can be marked as not required: their answer
is asked for but does not hold the request back. A request for changes from an
optional approver still counts.

**What was approved is frozen.** A file attached to the request is fingerprinted
(SHA-256) when the request is sent. After that, the request no longer changes
record, file (not even through its attachment), message to approvers, company or
requester. An ongoing request always keeps at least one required approver.

**One table for everything.**

- *Waiting for my answer*: your answers to give, with the Approve and Request
  changes buttons.
- *Requests*: every request with its progress (answers in / answers required),
  its deadline, overdue ones highlighted.
- *Follow-up*: one row per person and request, as in the spreadsheet: asked on,
  days waiting, answer, answered on, reason, and for outside guests when the
  link was first opened and how many reminders went out. Filters for overdue
  answers and outside guests.

**The record's own history.** When a request is sent, approved, closed with
changes requested or cancelled, a note is posted on the record's discussion
thread, if it has one. The request's own thread is its record of who answered
what: its notes are not edited or deleted (one's own comments stay one's own).

**A lock for other modules.** A module that inherits `bf.approval.mixin` can call
`_approval_require(step_name)` before a step (publish, send, close). The step is
refused while the record's latest request is not approved. A record with no
request is not affected. Only requests made by someone who could edit the record
count: anyone who can merely read it may still ask for opinions, but that
request neither locks nor unlocks the step.
A more recent request, even approved, does not clear the step while an earlier
one is still waiting for its answers (cancel it first: the record's thread says
so), nor while a request for changes has not been answered by a later round.
A host module may narrow who holds the record (`_approval_peut_tenir`). `_approval_preparer(people, file, file_name)` opens a
draft request with the approvers and the file already in place, for a button
such as "Request approval from participants": nothing is sent until the person
reviews and sends it. It adds the people of the previous request and links the
new one as its later round.

## Who can do what

- Every employee can request an approval and answer their own.
- A request is **seen** by its requester, its approvers and its followers.
  Approvers see each other's answers. It is **changed** only by its requester
  (and approvals administrators): approvers answer, they do not edit the request,
  its thread or its file, nor subscribe anyone to it.
- The approvers are chosen by the requester or an approvals administrator.
  Removing a pending approver, replacing them or making their answer optional
  after the request is sent is written to the request's thread, and the person
  removed loses sight of the request.
- A colleague must have access to the request's company to be an approver. The
  request belongs to the company of the record it targets.
- Only an administrator hands a request over to another requester.
- Approvals administrators see every request and choose the models with
  approvals.

## Requirements

- `bf_onboarding_base` 18.0.2.1.1 or later, for the common email layout and the
  company's brand colours and logo. With `bluefox_branding` installed, its
  layout is used instead.

## Companion modules

Each installs itself when both of its parents are installed:

- `bf_approval_sign`: an outside guest answers by signing the PDF with `bf_sign`.
- `bf_approval_document`: "Request approval" on a document version
  (`bf_document_approval`).
- `bf_approval_meeting`: "Request approval from participants" on meeting notes
  (`bf_meeting`).

## License

Business Source License 1.1, see `LICENSE`. You may run it for your own
internal business operations; providing it to third parties as a hosted,
managed or resold service requires a written agreement. This version converts
to LGPL-3.0-or-later on 2030-12-10.
