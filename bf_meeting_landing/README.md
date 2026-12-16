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
  once sent. No link to the contribution page: its token is a write access.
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
including by forwarding, can read the agenda and the report.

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

What Odoo keeps gives the room: the chatter copy of a sent email, its stored
`.ics`, the composer preview, a `.ics` downloaded from the backend, the booking
confirmation page. Why: any internal user who reads an event reads its chatter,
while the page shows the agenda, the report and the booking's Reschedule and
Cancel. Version 1.0.0 put the page into the invitation body and its chatter
copy; 1.1.0 removed that.

Known limits:

- A guest who replies quoting the email brings the page's address back into
  the chatter.
- The agenda PDF attached to its email gives the room.
- Not changed: the invitation SMS (core's attendee page), the subject line.

The room itself stays in `videocall_location`: the mobile app, CalDAV, the
subscribed feed and the room maintenance keep using it.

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

## Languages

The module is written in English, and `i18n/fr_CA.po` carries the French
translation of its settings label. The landing page itself carries both
languages and follows the invitation's language, not the visitor's session.

## Licence

Distributed under the **LGPL-3** licence. See the `LICENSE` file.
