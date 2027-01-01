# BF Meetings - Landing page

One branded page per meeting, at `/rencontre/<token>`. The emails sent about a
meeting, and their `.ics`, point to it instead of the raw video-call room.

## What the page shows

- The meeting: title, date and time (named time zone), organizer, status
  (upcoming, starting now, ended, cancelled).
- **Join the meeting**: the event's room. Absent when the meeting is cancelled.
- **Meeting report**, once it was really sent (`report_state = sent` and a
  sending date) AND only if every outside guest of the meeting was among its
  recipients (or their company was). Same sections as the portal and the PDF;
  never the verbatim.
- **Agenda**, once its sending is proven (declared sent by hand, a composer
  message with recipients, or a direct send whose mail is kept) AND only if it
  has not changed since. Changed: the page says the new version will appear
  once sent. A **confirmed** (or done) agenda is shown as it is now, sent or
  not, changed since or not (18.0.2.2.0); its PDF still needs the proven,
  unchanged sending. Once the meeting is held (its agenda done, or its report
  on the page), the agenda is shown as it is now, under the report, changed
  since its sending or not (18.0.2.3.0). No link to the contribution page: its
  token is a write access.
- **Order of the sections**: before the meeting, the agenda leads; after it,
  the report, then the recording, then the agenda (« Prepared before the
  meeting »). Each section folds; the one the moment is about opens on
  arrival (the agenda before the meeting, the report after it), and a link to
  a section, or printing, opens it (18.0.2.5.0).
- **The cycle of the meeting**, at the top of the screen: booked (or
  scheduled), agenda, meeting, report, recording when there is one. Done
  steps are ticked, the current one stands out; a step with a section opens
  it. Not on a locked page or a cancelled meeting.
- **Reschedule** and **Cancel**, for an upcoming appointment, through
  bf_appointment's own pages.
- **PDF downloads** (`/rencontre/<token>/compte-rendu.pdf` and
  `/ordre-du-jour.pdf`): the same reports as the ones attached to the emails,
  rendered on request in their sending language, WITHOUT their « Documents »
  section. bf_meeting reads that list at rendering time, each file behind a
  token link: a file added after the email left would otherwise reach any
  holder of the page's token. Only for a meeting with at least one outside
  guest.
  - Report: whenever the report is shown.
  - Agenda: shown, with a snapshot of what left (none: refused), unchanged
    since, and its LAST real sending reached every outside guest. The
    recipients are read on that sending, not on the fields: the composer's
    public message, or the kept mail of a direct send that really left
    (`state = sent`). An incoming reply never counts. The trace must be the
    one of the last snapshot (`sent_snapshot_date`, 10 minutes of slack):
    purged, the previous sending proves nothing. Declared sent by hand
    without a trace: `recipient_ids`, else the participants. The agenda's
    PDF names the participants and the topics' details, which the page
    leaves out.
  - Known limits: the pinned tasks of the agenda's PDF show their CURRENT
    project, assignees and deadline (the snapshot keeps their id and name
    only); an agenda declared sent by hand trusts its fields.
  - Otherwise: 404. Each download renders a PDF (wkhtmltopdf): no cache.

The page opens with its token, without login: whoever receives the invitation,
including by forwarding, can read the agenda and the report, unless the meeting
is sensitive (below).

## The page without its token (18.0.2.5.0)

`/rencontre/acces/<event id>` is the page's door for a link that proves
nothing: the appointment confirmation page offers it (« Agenda and
documents »), next to « Join the meeting », which stays a direct link to the
room. Ids are guessed, so the door shows nothing of the meeting: not its
title, not its organizer, not its date.

- A recognised visitor (an internal user allowed to read it, or a browser
  recognised by its code) goes straight to `/rencontre/<token>`.
- Anyone else types an address. Allowed (an attendee, a recipient of what the
  page shows, a page reader below): a code leaves, and the right code opens the
  page. Not allowed: a **request** goes to the organizer. The answer on screen
  is the same either way, and the same for an id with no page behind it.
- The appointment confirmation page shows neither button once the appointment
  is cancelled.

## Requests to the organizer

Calendar, **Meeting page requests**. The organizer (else the event's
creator) gets a to-do activity; a meeting manager or an administrator may
also decide. Three answers:

- **Invite**: the person becomes a participant (invitation and `.ics`; added to
  the agenda's participants while the agenda is not done). An appointment
  receives an additional guest, as from the booking's form.
- **Give access**: the person reads the page (code required) without becoming
  a participant (`bf_landing_reader_ids`). They receive the tokenless link. A
  reader reads and may receive the agenda and the report again; they neither
  invite, nor propose a topic, nor post a message.
- **Refuse**: nothing is sent; the same address cannot ask again for 24 h.

Limits: 20 requests a meeting a day, 10 an IP address an hour; one pending
request per address; none once the meeting is over or cancelled. Neither the
request nor the activity carries the page's token. The activity is written in
the organizer's language; what the visitor typed is escaped. No organizer
(or an archived one): no activity, a meeting manager decides.

At the gate, the code is checked only for the address asked from the same
browser: an event id and someone's address are not enough to use up that
person's tries.

## Inviting from the page

A recognised guest of an upcoming meeting may invite someone (name and
address). On an ordinary meeting, at once: invitation, and a note to the
organizer on the event. The newcomer becomes a participant of the agenda only
while it has not been sent: the participants are part of what left, and
adding one would show « changed since it was sent » to everyone. As before
this version, an outside guest added after a sending hides the agenda's PDF
until the agenda is sent again. On an appointment, an address the booker had
already named is reused. On a sensitive meeting, a request
to the organizer, who decides. 5 a guest a day, 20 a meeting a day.

## Receive it again

A recognised guest may receive again, at the address they proved only: the
invitation (a participant of an upcoming meeting), the agenda (as the page
shows it, unchanged since its sending) and the report. The agenda and the
report leave by a standalone email (the page's link; the PDF when the page
serves it; on a sensitive meeting, neither title nor PDF). Never a message on
the agenda or the report: bf_meeting would take its snapshot again and the
page would lose its proof of sending. 3 of each a day. When nothing left (mail
blocked, nothing queued), the page says so and the try is not counted.

## The recognised guest

Any page offers **Are you a guest?**: the visitor types their address and, if
it is an attendee of the meeting or a recipient of the agenda or the report the
page shows, a six-digit code leaves by email (exact address only; a colleague of
the same company is not invited). The page answers the same thing whether the
address is invited or not, and draws no code for an unknown one.

- The code lives 30 minutes, allows 5 tries, and serves once. **Send the code
  again** draws a new one once the first is two minutes old. Limits: five codes
  per address per hour; twenty tries per address per day from one network
  address, a hundred from all of them; ten codes per meeting per hour from one
  network address, sixty in all. Every request for a code waits a short random
  time, invited address or not. Only the code's fingerprint is kept (HMAC with
  the database secret); its email is attached to no record and deleted once
  sent. While the mail queue is switched off, the page says that codes cannot be
  sent (to everyone: it tells nothing about the address).
- A right code sets the cookie `bf_rencontre_invite` (path `/rencontre/`,
  HttpOnly, 90 days). It recognises the **guest**, not the meeting: every page
  where that address is invited opens without a new code. **Forget this
  browser** kills it.
- An internal user logged into Odoo who is an attendee needs no code.
- The recognised guest also gets:
  - every **document** of the agenda's and report's tab meant for the
    participants and visible now. Without a code, the page lists only the
    documents that really left with the agenda or report itself (its direct
    send, or the composer's message carrying the PDF) to someone outside the
    house, while the file is still the one that left (checksum, or the same
    URL). Another email of the thread proves nothing. Documents of sendings
    before 18.0.2.0.0 were not noted: they need the code;
  - **Propose a topic**, while the agenda the page shows takes contributions,
    before the meeting: a pending topic signed with their name and address,
    which the organizer reviews. A confirmed agenda closes it (18.0.2.3.0);
  - **Messages**: the public messages of the agenda and the report that are
    addressed to everyone (never an internal note, a message addressed to some
    people only, or an incoming email reply), and a form that posts a public
    message signed by the guest on the report, else the agenda. Ten messages
    per ten minutes. When an employee shares the guest's address, the outside
    contact signs.

## Sensitive meetings

The **Sensitive** box on the event (shown when the page is on):

- The page shows, before the code, only what the organizer chose in their
  preferences, else their company's setting (Calendar settings): date and
  organizer (default), title as well, or the company alone. Join, agenda,
  report, documents, PDFs, booking actions: behind the code (404 without).
- The agenda and report emails, and every other email of those two records,
  leave to anyone who is not an internal user as a link to the page: no
  content, no PDF, a subject that says no more than the locked page. The copy
  Odoo keeps stays whole; an internal recipient receives the whole email. It
  FAILS CLOSED: if the link-only email cannot be built, or the sensitivity
  cannot be read, a bare notice leaves instead, never the content. With the
  page switched off, the notice says to ask the organizer.
- Sensitivity is read on the meeting's current occurrence: after a series
  edit, an agenda left on the archived occurrence follows its successor.
- bf_meeting's contribution page (`/meeting/agenda/<token>`) answers 404 for a
  sensitive meeting's agenda: its guests propose topics on the meeting page.
- A sensitive meeting has a page even without a video-call room.
- Known limits: the calendar **invitation** is unchanged (title in its subject,
  the event's description in its body), and so is core's
  page behind its Accept and Decline buttons (`/calendar/meeting/view`), which
  shows the event's location and description. A code sent to the same mailbox
  does not protect against a compromised mailbox. Someone who holds the page's
  token and a guest's address, and works from five network addresses, can
  still spend that guest's hundred daily tries; the guest receives every code
  they draw.

## The recording

On a meeting report, tab Documents: **Recording (Nextcloud path)** and
**Show the recording to the guests**.

- The recording stays in Nextcloud. Ticking the box creates a public,
  read-only Nextcloud link to the file, download hidden, with the Nextcloud
  connection of the person who ticks (Nextcloud browser, `bf_nextcloud_browser`).
  Without a connection, the box is refused and says so. The path is never
  guessed from the report's source file (it lives in another account's
  Nextcloud). **Find in my Nextcloud** (18.0.2.3.0) looks, in the Nextcloud of
  the person who asks, for a file named exactly like the report's recording
  (`processing_filename` or `source_filename`; one file in all, or none is taken) and fills the path; ticking
  the box with an empty path does the same first. Two files of that name and
  nothing is filled nor shown: the path is given by hand. The box is never ticked for
  anyone. A Nextcloud that gives public links an end date is refused:
  the recording would vanish on its own. Never through an import.
- The link lives until the box is unticked. Unticking removes it in
  Nextcloud AFTER the save, with the connection of the person who made it:
  a rollback cannot bring a removed link back, so nothing is removed before.
  Before the save, Nextcloud must show that person the link Odoo made (same
  token); otherwise the untick is refused and nothing changes. Changing the
  file makes the new link first, then removes the old one after the save.
  Deleting the report removes it the same way (only for someone who may
  delete it). A tick rolled back removes the link it made. A removal that
  fails after the save is logged as an error: the link is then still public
  in Nextcloud. Each change is noted in the report's chatter.
- **Forget the link** (administrators): when the person who made the link can
  no longer remove it, remove it by hand in Nextcloud, then forget it here.
  Nextcloud is not called.
- The page shows a player, never a download button, to a recognised visitor
  only (code or internal session), sensitive meeting or not, once the report
  is the one the page shows (sent to every outside guest). Others read that a
  recording is offered to the people invited, except on a locked page, which
  says nothing of it.
- Watching only is a brake, not a lock: the player reads
  `/public.php/dav/files/<link>/`, which serves the file to whoever holds the
  address (measured on a real Nextcloud: with download hidden,
  `/s/<link>/download` answers 404, that address still answers). A guest who
  copies it can save the file. The page asks not to share it.

## On the event form and on the popover

**Meeting page**, with a copy button, under the video-call URL: filled only for a
user who can read an agenda or a report of the meeting (their own access
rules), or when the meeting is sensitive. Any employee reads an event; the page
of a meeting that is not sensitive shows its agenda and report without a code.

Above the video call, apart from it (18.0.2.4.0), two buttons:
**Meeting page** first, then **Appointment page** for a meeting booked through
an appointment. The same two buttons head the popover of the Calendar app,
whose video call keeps its own line. Each is given to whoever may have it:
the meeting page as above; the appointment page to the users of the
appointments only (it carries the booker's token), never for a cancelled
appointment. The popover asks for them when it opens, for that event only:
the page's address draws a token, and the grid never does.

## What changes in the messages

The page's address goes into the email that leaves, and nowhere else.

- Every email sent about a meeting gives the page where it gave the room, in
  its body, its plain-text body and its `.ics` (`URL` and `LOCATION` when they
  were the room, the room in `DESCRIPTION`): core invitation, date change,
  reminder and update; bf_calendar_invite's invitation and pokes; appointment
  confirmation, reminders, organizer notice and additional guest invitation;
  agenda and report; availability poll. Records an email leads to its event
  from: `calendar.event`, `calendar.attendee`, `resource.booking`,
  `resource.booking.guest`, `appointment.poll.participant`, `meeting.agenda`,
  `meeting.record`.
- The swap happens in `mail.mail._prepare_outgoing_list`, in the values given
  to the mail server, one email at a time. No template is rewritten (their
  translations and the bluefox_branding styling stay untouched), and nothing is
  written back.
- A booking's link is its event's (bf_booking keeps them equal), so a Shlink
  short link is swapped the same way.
- The label next to the link says what it opens (v18.0.1.4.0): « Visio : »,
  « Video call: », « Where: » and their kin become « Page du rendez-vous : » or
  « Meeting page: », in the label's own language, and a raw address shown as
  link text becomes « visio et documents de la rencontre » / « video call and
  meeting documents ». A « Lieu » / « Location » line that only repeated the
  room is dropped; a real address stays. Only the email that leaves changes.
- The agenda and the report carry the page too (v18.0.1.3.0, with bf_meeting
  18.0.3.82.0): on their form, as a short link in their emails, and in the
  agenda PDF where it printed the video link. Whoever reads them is deemed
  invited, so the page shows to anyone who can read the record.

What Odoo keeps gives the room: the chatter copy of a sent email, its stored
`.ics`, the composer preview, a `.ics` downloaded from the backend, the booking
confirmation page (which offers the tokenless door, 18.0.2.5.0). Why: any internal user who reads an event reads its chatter,
while the page shows the agenda, the report and the booking's Reschedule and
Cancel. Version 1.0.0 put the page into the invitation body and its chatter
copy; 1.1.0 removed that.

Known limits:

- A guest who replies quoting the email brings the page's address back into
  the chatter.
- The label is read in the template's markup (`<strong>Visio :</strong>` and
  the like). Odoo's stock invitation writes « Lieu : » and « Rejoindre via » as
  plain text: there the link's words change, but the place line keeps the
  page's address as text.
- Not changed: the invitation SMS (core's attendee page), the subject line.

The room itself stays in `videocall_location`: the mobile app, CalDAV, the
subscribed feed and the room maintenance keep using it.

### The module's own emails (18.0.2.6.0)

Four emails are the module's own: the access code, the link only of a
sensitive meeting, « access given » and « Receive it again ». Their templates
(`views/mail_templates.xml`) hold the content only. `envelop()`
(`models/landing_access.py`) renders the common email layout,
`bf_onboarding_base.bf_mail_layout`, around them. bluefox_branding (a
dependency through bf_appointment) replaces that layout with the company's
branded one. Header, footer and company name come from the layout; until
18.0.2.5.0 these four emails drew their own small shell.

- Rendered as superuser: the organizer who gives access may not read the
  organizer's company.
- The layout's language follows the reader, among ACTIVE languages (en_CA
  before en_US, the company's French before fr_CA): its tagline and footer are
  translatable.
- The button's colour is chosen in Python (`brand_values`): the brand accent
  darkened just enough for white text, else the dark brand colour. Background
  and white text sit in the same style attribute. A company whose house layout
  sets `bf_mail_sentier` gets that layout's ink instead.
- Local links of the layout (logo, banner) are made absolute: a mailbox has no
  base URL.
- If the layout cannot render, the code, the notice or the copy leaves with
  its content alone (warning in the log); the link only keeps its bare
  fallback notice.

## Recurring series

Moving a series (« all events », « this and following ») makes core archive
the occurrences and create new ones. Each archived occurrence hands its token
to the new occurrence nearest in time (within half the gap between two
occurrences, at most 3.5 days), so the links already sent keep opening the live
meeting, a new hour or weekday included. An occurrence the edit removed finds
none and its page says the meeting is cancelled. The agenda and report stay
attached to the archived occurrence; the page finds them through
`bf_landing_previous_id`.

Known limit: stopping a series deletes the following occurrences (core
unlinks them), and their links then answer 404.

## Settings

Calendar settings, **Meeting landing page**. Ticked at install. Unticked, the
messages carry the room again and the page answers 404.

## Token

Each event has its own `bf_landing_token`, drawn in `create()`, readable by
administrators only: it opens agendas and reports that other internal users may
not read. Events that
existed before the install receive theirs the first time a message or the page
needs it, written in SQL so that CalDAV clients do not see a change. Core's
`access_token` is not used: it also opens `/calendar/join_videocall`.

## Requirements

- `bf_calendar_nc_talk`, `bf_calendar_invite`, `bf_meeting_portal` (and through it
  `bf_meeting`) and `bf_appointment`, all published in this repository.
- `bf_meeting` must keep the mail of a direct agenda send (`KEEP_SENT_MAIL`) and
  provide `_bf_shared_document_links`, `sent_snapshot_date` and
  `has_changes_since_sent`: present in the published 18.0.3.78.x line.
- `wkhtmltopdf`, as for any Odoo report, for the two PDF downloads.
- Optional: `bf_nextcloud_browser` (published here) for the recording. Without it
  the box is refused and says why; everything else works.

## Languages

The module is written in English, and `i18n/fr_CA.po` carries the French
translation of its settings label. The landing page itself carries both
languages and follows the invitation's language, not the visitor's session.

## Licence

Distributed under the **LGPL-3** licence. See the `LICENSE` file.
