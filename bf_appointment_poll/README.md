# Symbifox Appointment Polls (`bf_appointment_poll`)

Availability polling for *Symbifox Appointment*: the organizer proposes slots
that are **already free in their own calendar**, each invitee answers slot by
slot, and the organizer turns the winning slot into a real booking in one
click.

## Features

- **The organizer proposes, the participants vote.** Candidate slots come from
  `resource.booking.type._bf_candidate_slots()`, so every slot offered is one
  the organizer can actually honour. Letting everyone paint freely on the
  organizer's calendar makes the intersection unmanageable and freezes the
  agenda.
- **Three answers, not two**: Yes / If need be / No. "If need be" is what
  unblocks most polls in practice.
- **Required vs optional participants.** A slot stops being viable as soon as a
  required participant answers No, and its calendar hold is released
  immediately.
- **Holds that do not block the agenda**, unless you ask for it. When enabled,
  each candidate slot places an event marked `show_as='free'`: the organizer
  sees the poll in progress, while public bookings keep flowing over those
  hours. The `blocking` level really does close the slot, and is never the
  default. A hold is placed slot by slot, as each one is picked; in `blocking`
  mode, expect every picked slot to leave your public booking page for the
  duration of the poll, bounded by the per-poll slot ceiling. From
  **v18.0.1.15.0** a hold is created **tentative**, not confirmed: it is a slot
  put to a vote, and four out of five will be released when the poll closes —
  which is what `STATUS:TENTATIVE` means in RFC 5545 §3.8.1.11. The value also
  travels in the `.ics`, so a hold no longer announces itself as a settled
  meeting to whatever calendar reads it. Set only where a meeting-status field
  exists; this module does not depend on the one that provides it.
- **A public voting page** built for a phone, one tap per slot, rendered in the
  **respondent's own time zone** — taken from their browser, overridable from a
  dropdown above the slots, and falling back to the timezone configured in
  Settings. The whole page moves with it, not just a label: ticking an hour you
  have to convert in your head is the surest way to collect wrong answers. The
  choice is remembered, so the confirmation lands in the same time zone as the
  page where the person answered. Since v18.0.1.20.0 the order is: a choice
  made on the page, then the contact's own time zone, then the browser — and a
  browser is only remembered when the person acts (vote, proposal, sign-up),
  never from an internal session: an organizer who opens a respondent's link
  from another continent no longer leaves their own time zone behind. When the
  device's time zone differs from the one shown, a notice offers to switch
  (not once the person has picked a time zone themselves).
- **Slots the calendar no longer offers** (v18.0.1.20.0). A closure, another
  appointment or the minimum notice can make a proposed slot unbookable after
  the poll went out. Such a slot stays visible, marked "No longer available",
  and refuses votes, proposals and scheduling, with a plain message to the
  organizer instead of the parent module's technical refusal. The check is the
  very grid used at scheduling time, read without the poll's own holds.
- **The grid comes first.** Once somebody has proposed, a newcomer sees what is
  already on the table before being offered the pool, which folds behind
  "Suggest other times (x/y left)". The overlap only forms if you see what is
  there. The counter crosses **both** ceilings — yours and the poll's — because
  a counter that promises more than will be accepted is worse than none.
- **Answers are locked behind a code.** Self-signup identifies people by an
  address they typed, and sign-up is idempotent on it: knowing the link and
  somebody's address used to be enough to read *and* change their answers.
  Someone who has already answered now lands on a read-only page — the live
  state of the poll stays visible — and changing anything asks for a six-digit
  code sent to their address. The unlock lives in the session, never in the
  URL, and the code is stored only as an HMAC bound to the participant.
  Invitees named by the organizer keep their personal link untouched: it
  reached them by email, which already proves the address.
- **Invitation and reminder emails** under the tenant's brand.
- **Closing is a façade.** It calls the parent's `_bf_create_booking()`, so the
  calendar event, the ICS attachment, the video room and the reminders all
  follow the usual path. There is no parallel pipeline to maintain.
- **Booking asks which slot.** The button opens a chooser that ranks the slots —
  still viable first, then complete, then the number of Yes, an "if need be"
  counting half — and preselects the best one, with who answered what beside
  each. Each slot row also carries its own "book here" shortcut. Calling the
  method without a slot takes the **best ranked** one, never the earliest.
- **Everyone is told when it is set.** Each participant gets their own branded
  confirmation with the `.ics` attached, in their own time zone. The same mail
  is what the "Resend invitations" button sends. Only the requester's `.ics`
  carries the booking's token links (view, change, cancel); every other
  participant gets the parent module's guest file (v18.0.1.20.0). On a phone
  the video call address now wraps instead of widening the email past the
  screen (v18.0.1.20.1).
- **Respondents can hold their slots in their own calendar** (v18.0.1.19.0).
  Once they have answered, an optional button sends one tentative invitation
  per slot marked Yes or If need be, so nothing else lands on those hours while
  the poll runs. One email per slot, because an iTIP message carries a single
  UID, and only a REQUEST followed by a CANCEL under the same UID makes the
  entry appear and then disappear by itself in Gmail, Outlook and Apple
  Calendar. The holds follow the answers without a second click: a slot
  turned to No, or ruled out by a required participant, is withdrawn; a slot
  turned to Yes is sent. When the date is set, or the poll is cancelled or
  sent back to draft, every hold is withdrawn, including the one on the
  chosen slot: the real invitation comes from the booking, under its own UID.
  Only people who clicked ever receive anything. Self-signed participants
  must first unlock their answers with the emailed code, so the button cannot
  be used to mail an address nobody has proven, and answer changes that would
  send mail are rate-limited.
- **The poll's participants land on the calendar event itself**, not only on
  the booking. Closing re-reads the database once the creation is over and
  adds whoever is missing, silently — the branded confirmation already carries
  the `.ics`, so Odoo's own invitation would be a second email for one
  meeting. The addition is purely additive: anyone added by hand on the event
  stays, and if the write does not take, it is logged rather than swallowed.

## The scheduled job ships disabled

`data/poll_cron.xml` installs the maintenance job with `active=False`, and
`noupdate="1"` protects that choice — otherwise every module upgrade would
reset it to the shipped state and switch it off for a tenant who had turned it
on.

The job does two things: chase participants who have not answered, and close
polls whose deadline has passed. The first one writes to third parties, so
**enabling it is an operational decision, taken per tenant**, once both email
templates have been reviewed in that tenant's language and brand.

Two reminders, at D+2 and D+5, then it stops: past that, response rates fall
rather than rise.

## Dependency

Requires `bf_appointment` **18.0.3.3.1 or later**: the opening batch
(18.0.2.40.0), and `_get_ics_attachment(audience="guest")` (18.0.3.3.1) for the
calendar file of every participant other than the requester. On an older
parent, scheduling raises `TypeError`. It consumes these extension points:

| Extension point | Used here for |
|---|---|
| `resource.booking.type._bf_candidate_slots()` | offering slots without reserving them |
| `resource.booking.type._bf_create_booking()` | turning the winning slot into a booking |
| `bf_source` / `bf_source_ref` | provenance, with no typed relational field |
| `bf_rate_limit()` | capping the public voting route |
| `resource.booking._get_ics_attachment(audience="guest")` | the guest `.ics`, without the requester's token links |

⚠️ Odoo's `depends` cannot express a minimum version. Check the installed
version of `bf_appointment` before installing this module.

The dependency runs one way only. `bf_appointment` references no model from
here, and two tests lock that down — one on each side. A relational field
pointing at a satellite model would make the satellite a *hard* dependency,
resolved at registry load, and the defect would only ever show up on a fresh
install.

## Fixed in 18.0.1.2.3

- The public page mixes a **dark page body** (white text) with **white cards**.
  Neither card declared its own text colour, so everything inside them was
  rendered white on white: the pool hours and the three vote choices were
  invisible. The colour is now declared on the surfaces.
- The organizer's name was painted in `var(--bf-appt-dark)` *inside* the header
  block, whose background is that very variable — a 1:1 contrast. It now
  inherits the header's white.
- `bf-btn-accent` sets the text colour and not the background (the parent's own
  templates apply it inline). The submit button was therefore white on the
  white card, and the propose form could not be submitted by sight.
- **"Really reserve the slots" reserved nothing** in *everyone proposes* mode:
  the hold waited for a manual shortlist. It now follows each pick.
- Slots picked beyond `max_picks_per_participant` were **discarded in silence**
  and followed by a green "Your slots are added". What is refused is now
  counted per reason and said. ⚠️ `request.params.get()` returns the *string*
  `"0"`, which is truthy — the success banner used to fire even when nothing
  had been added.

## Languages (v18.0.1.17.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The four poll emails (invitation, reminder, access code, confirmation) are written in English and translated, and each goes out in the language of its participant. What the module writes with nobody behind it is written for its readers: the calendar-hold note follows the language of whoever opens the poll; the closing note and the tracked status change written by the scheduled job follow the language of the poll's organizer, so two polls with organizers of different languages, closed in the same pass, each read in their own; the note left when someone signs up through the shared link is in the organizer's language, not the visitor's. The vote summary and the schedule wizard preview punctuate according to the language. On upgrade, the four email templates and the scheduled job name move to the English source only where the database still carries the delivered text: a value edited by hand keeps its edit.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `appointment.poll.schedule.wizard`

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
- **Change Date**: on 2028-12-18, this version converts automatically to
  **LGPL-3.0-or-later**.

## Changelog

### 18.0.1.20.1

- **The "meeting is set" email fits on a phone.** The video call address had no
  break point and pushed the email past a 390 px screen. The link now carries
  `word-break:break-word; overflow-wrap:anywhere`, on the link only. Once the
  address can break, the table honours the 38% width of its label column, which
  made the address wrap mid-word on desktop: with a video call link, the label
  column now shrinks to its content (`width:1%`); without one, it keeps its 38%.
- The template is `noupdate`: migration 18.0.1.20.1 rewrites each stored
  language where both the original link and the label cell appear exactly once
  (all or nothing), and leaves an edited template alone. Running it again
  changes nothing.

### 18.0.1.20.0

- **Where the voting page takes its time zone from.** A choice made on the
  page, then the contact's time zone, then the browser; nothing is remembered
  from an internal session or from merely opening the link. A notice offers the
  device's time zone when it differs, until the person picks one.
- In French, a slot's date keeps the month in lower case ("Jeudi 31 décembre"):
  only the first letter of the day is capitalised.
- **Slots the calendar no longer offers** are marked "No longer available":
  vote, proposal and scheduling refused, with a message the organizer can act
  on. The pool, `is_bookable` and scheduling all read the availability grid
  without the poll's own holds (context key `bf_poll_ignore_event_ids`).
- **The requester's token links stay with the requester.** The other
  participants' announcement carries the guest `.ics`. Requires `bf_appointment`
  18.0.3.3.1.

### 18.0.1.19.1

- **The hold button was invisible on a light page.** It and the code's
  "Unlock" button had white text and no background of their own; both now
  carry the brand background, like the send button.

### 18.0.1.19.0

- **Tentative holds in the respondent's calendar** (see Features). New model
  `appointment.poll.calendar.hold`; holds and their `.ics` files go with the
  participant when a poll is deleted or a booking is anonymized.

### 18.0.1.18.3

- Follows the booking core from `resource_booking` (OCA) to `bf_booking`.
  Only the references change.

### 18.0.1.18.2

- Each wizard is readable by its author only (see « Wizards are owner-scoped »).

### 18.0.1.18.1

- **Anonymization on a base without French.** The note added to the destruction register entry forced `fr_CA`; on a database where that language is not active (English only), Odoo raised "Invalid language code: fr_CA" and anonymizing a booking that has a poll failed, scheduled job included. The note is written in French when `fr_CA` is active, otherwise in the environment's language if active, otherwise in English.

### 18.0.1.18.0

- **Anonymization of a booking.** When `bf_appointment` 18.0.2.66.0 or later anonymizes a booking under its retention rule RDV-001, the poll that produced it is deleted with its participants, their votes, its slots and its thread: its purpose ended when it produced the booking. The note it adds to the destruction register entry is written in French, like the rest of that entry.

### 18.0.1.17.0

- **Source language.** Labels, messages and the four email templates are written in English; the French ships in `i18n/fr_CA.po`. See the Languages section.
- **Notes written by the scheduled job and by the shared sign-up link** follow the language of the poll's organizer, and the tracked status change of a closing poll is finalized in the organizer's language, one poll at a time.

### 18.0.1.16.0

- **Emails go through the shared mail layout.** The four poll emails carry only their content and go through `bf_onboarding_base.bf_mail_layout`, on behalf of the company of the poll's booking type (`_mail_get_companies`; the poll's own company when the type has none). The note "Ce sondage vous a été transmis par…" stays at the end of the content. Migration 18.0.1.16.0 strips every stored language, all or nothing per template.
- **Privacy.** On a participant's page, another participant without a name is shown under the start of their address, never under the full address.

### 18.0.1.15.4

- **Security.** The shared sign-up link only matches people who signed up through it, and only after the open and allowed-domain checks. A named invitee's personal link is never returned for a typed e-mail address: the invitation is e-mailed to them instead.

### 18.0.1.15.3

- Brand fallbacks (`--bf-appt-primary`) default to the brand accent instead of Odoo purple; translucent tints use `color-mix()` on the brand variable rather than a fixed rgba.
