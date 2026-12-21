# Symbifox — Mobile calendar

A read-and-write REST surface (`/bf_calendar/mobile/v1`) that gives a mobile
client a **Calendar** tab (day and week grid) and a **Tasks** tab, carrying the
things CalDAV does not transport: the meeting agenda, the minutes, the RSVP,
and the two reminder gestures — snooze and dismiss.

It adds no view and no menu. It is a surface: the phone app is the front end.

## Why a surface rather than plain CalDAV

A CalDAV client shows the events of the calendars it is subscribed to, and
nothing else. It will not show a meeting agenda, it will not show minutes, and
it cannot acknowledge a reminder in a way the server can read back. Snoozing
and dismissing therefore travel over this surface rather than over the `.ics`
file, and a phone that is signed in sees every event it is on, whichever
calendar that event lives in, rather than only the calendars it happens to
have subscribed to.

## Endpoints

All of them are `auth="public"` and guarded by the app's bearer token; only
`/ping` answers without one.

| Route | Method | Purpose |
|---|---|---|
| `/ping` | GET | capability probe: version, `enabled` |
| `/config` | GET | account time zone, offered snooze presets, capabilities |
| `/events?from=&to=` | GET | the window, for the grid |
| `/event?id=&key=` | GET | one event, with agenda and minutes |
| `/snooze` | POST | `{event_id\|key, minutes}` |
| `/dismiss` | POST | `{event_id\|key}` |
| `/rsvp` | POST | `{event_id\|key, state}` |
| `/calendars` | GET | the calendars this person may write to |
| `/event/create` | POST | create a meeting; with the meeting module, `skip_agenda` / `skip_dashboard` set its two exclusions at once |
| `/event/write` | POST | move or rename a meeting, change its location and reminders; only what changed is sent |
| `/alarms` | GET | the reminders a meeting may carry |
| `/event/flags` | POST | set the two meeting-module exclusions |
| `/partners?q=` | GET | who to invite: readable contacts, name or email, 2 characters minimum |
| `/event/attendees` | POST | `{event_id\|key, add, remove, notify}` — `notify` off by default |
| `/event/cancel/preview?event_id\|key&scope=` | GET | what the desktop cancellation wizard would cancel: count, first and last dates, guests, warning; nothing is saved |
| `/event/cancel` | POST | `{event_id\|key, scope, notify, reason, trash?, client_uuid}` |
| `/event/notice/preview` | GET | before/after lines, guests, the desktop `blocker` |
| `/event/notice` | POST | `{event_id\|key, note?, client_uuid}` |
| `/event/poke/preview` | GET | subject, plain-text body, language, guests, meeting-room link |
| `/event/poke` | POST | `{event_id\|key, client_uuid}` → `sent` |
| `/event/duplicate` | POST | `{event_id\|key, start, stop, allday?, notify?, client_uuid}` → `{invited, event}` |
| `/event/trash` | POST | `{event_id\|key, client_uuid}`, on a cancelled meeting only |
| `/tasks?from=&to=&undated=` | GET | three buckets: overdue, in-window, undated |
| `/tasks/search?q=&limit=` | GET | my open tasks, any deadline: each word against title, project, customer or tag; a bare number finds one by id |
| `/task?id=` | GET | one task by id, with its detailed sheet: `description`, `description_editable`, `activities` |
| `/task_counts?from=&to=&tz=` | GET | a per-day count for the grid badge, days computed in `tz` |
| `/task/options` | GET | projects, stages, tags, states and priorities for the pickers |
| `/task/write` | POST | edit a whitelisted set of fields |
| `/task/done` | POST | close or reopen |
| `/task/create` | POST | create a task, in a project or private (`private: true`, no project) |
| `/task/comment` | POST | `{task_id, body}`: an internal note in the task's thread |
| `/activities?to=` | GET | my open activities up to `to` (YYYY-MM-DD) included, overdue ones too; 500 at most, `truncated` says if more exist |
| `/activity/types?res_model=` | GET | the activity types that can be planned on that model, "Meeting" types excluded |
| `/activity/done` | POST | `{activity_id, feedback?}` |
| `/activity/reschedule` | POST | `{activity_id, date}` |
| `/activity/create` | POST | `{res_model, res_id, activity_type_id, date, summary?, note?}`, assigned to the caller, on a task only |

Creating routes, `/event/write`, `/task/comment` and the four activity routes
accept an optional `client_uuid`: a request replayed by the app's offline queue
with the same identifier returns the original answer, with `"replay": true`,
instead of acting twice. `/ping` announces `"idempotency": 1` and `"api": 8`.

The bearer token is the device token of `bf_sms_archive` or of
`bf_email_management`, whichever the app already holds. Recognising both is
deliberate: the two halves of the app are independent, and depending on one
would lock the other out.

## The "agenda" notice

When a meeting changes anywhere (created, moved, renamed, cancelled, an
attendee added or removed, an invitation answered), the server pushes an
`{"type": "agenda"}` message to the phones of the internal users it concerns,
and an open agenda reloads at once instead of waiting for its next minute. The
message carries **nothing else**: no title, no time, no identifier. It only
wakes the app, which then reads through its own authenticated routes, so
whoever knows a push endpoint learns nothing from it.

- Sent after the transaction commits, from a thread, once per person and per
  transaction (a calendar sync rewriting dozens of events sends one), and at
  most every 20 seconds per person, with one trailing notice at the end of the
  window so the last change is never lost. Nothing is sent while tests run.
- Only devices running a mobile app version that knows the type receive it,
  and the type is announced as always encrypted.
- It has its own switch, `bf_calendar_mobile.avis_agenda`: empty, it follows
  `bf_email.push_enabled`; `1` sends it even when email pushes are off (the
  notice shows nothing on the phone, so it adds no noise); `0` turns it off.

### Cancelled meetings (18.0.3.10.0)

A meeting cancelled through `bf_calendar_invite` stays active in Odoo, and the
desktop grid strikes it through. Every event in the range payload now carries
`status` (`confirmed`, `tentative`, `cancelled`, or an empty string where
`bf_calendar_invite` is not installed or the event has no status), and the
detail payload carries `cancellation_reason`. The phone strikes the meeting
through and writes "Cancelled" on its detail screen. A status change alone
(the status box on the form, a CalDAV sync) sends the "agenda" notice, so the
phone reloads at once. Before this version the phone drew a cancelled meeting
as an ordinary "free" one, with nothing to say it had been cancelled.

## Desktop gestures on the phone (18.0.3.11.0)

On the desktop, a meeting's popover and form offer cancel, notify the guests
of a change, POKE, duplicate and, once cancelled, delete. The phone offers
them under the same conditions: the detail payload carries `actions`
(`cancel`, `notice`, `poke`, `duplicate`, `trash`, plus `duplicate_guests`),
computed the way the desktop buttons are (`user_can_edit` and the actual
write right, status, held slot), and `/config` announces them in `features`
wherever the providing module is installed.

- **Called, never copied.** Cancel and notify create the desktop wizard with
  the person's own rights and press its button; POKE creates the composer the
  desktop button opens (same template, same language, same trace in the
  thread) and sends what it would have sent; the trash goes through
  `_bf_trash`. Previews create the same objects inside a savepoint that is
  rolled back at once: nothing remains.
- **What the guests receive.** Cancel: nothing, unless `notify` (the desktop
  cancellation notice with its `.ics`, queued, one for a whole series).
  Notify: the desktop change notice, queued. POKE: the desktop message, in
  the guests' language, queued. Duplicate: the copy is yours alone, unless
  `notify` (keep the guests and invite them: the core invitation, already at
  the new time; on the desktop it leaves automatically, at the original's
  time). Without guests, neither the email reminder nor the confirmation
  reminder copied from the original writes to them, and Nextcloud receives a
  single push, with only you as ATTENDEE. `invited` counts the invitation
  emails actually queued. Trash: nothing. `/event/notice` returns `sent`,
  read back from the meeting after sending.
- **Duplicate** copies one occurrence alone, outside its series, with the
  duration of the new time, and the person who duplicates organises the
  copy. A cancelled meeting cannot be duplicated. On an invitation
  **received** from someone else, the copy is yours alone even with `notify`,
  which is ignored, and `duplicate_guests` is false: its guests belong to
  another organiser, and the markers that hold back their emails are not
  copied.
- **Desktop parity, on purpose.** Cancelling a past meeting with a notice,
  the meeting's followers in the POKE preview, and POKE on a received
  invitation follow what the desktop allows.
- Instants: ISO 8601 with `Z` or an offset (`+02:00` or `+0200`, converted to
  UTC), fractions of any length, read the same way under Python 3.10. An
  unreadable identifier (an `event_id` not made of the digits 0 to 9, a
  non-string `key`) returns a 400 `bad_request` on the new routes.
- Every POST accepts `client_uuid` and is undone entirely if it fails
  halfway.
- Soft link: without `bf_calendar_invite` (or without `bf_calendar_trash` for
  the trash), the gesture is false in `features` and `actions`, and its route
  returns a readable 400.

`api` stays at 8: no existing behaviour changes.

## Four things not to undo

1. **The stable occurrence key.** A CalDAV synchroniser that re-imports an
   `.ics` carrying an `RRULE` can delete a recurrence and recreate its
   occurrences with fresh ids. Every event therefore ships with the stable
   `key` of its reminder acknowledgement, and every write route accepts that
   key when the id has gone stale.

2. **RSVP does not post under "Invitation".** Odoo's `do_accept` posts with
   `calendar.subtype_invitation`, which is not an internal subtype: on a
   meeting a customer follows, accepting from a phone would have written to
   them. This module writes the state and logs an internal note instead.

3. **No invitation of this module's own leaves without being asked for.**
   `notify` on `/event/attendees`, `/event/duplicate` and `/event/cancel` is
   closed by default (and the string `"false"` does not count as true);
   `/event/notice` and `/event/poke` *are* the sending, each after its
   preview. Even with `notify`, `/event/duplicate` invites no one on a
   received invitation. (Editing a task still goes through Odoo's
   own tracking, which may notify that task's followers — exactly as it does
   from the desktop.)

4. **Tasks do not go on the grid.** A working calendar holds a handful of
   meetings a day and can hold ten times as many deadlines; drawing them on
   the same grid buries the meetings. The grid receives one count per day, and
   the Tasks tab carries the list.

## Activities on the phone

The Tasks tab lists the caller's activities (`mail.activity`) next to their
tasks, under the same day headings, with **Done** (and an optional word),
**Postpone**, and a link to the record.

- **"Done" on an activity a record generates closes the record.** A hosting
  maintenance schedule creates its own activity; closing that activity alone
  would leave the maintenance due with nothing left to remind anyone. The
  route calls the schedule's `action_mark_done` (next date, new activity) and
  posts the optional word to the record's thread. Such cases are listed in
  `CLOTURES` in `models/mail_activity.py`.
- **An activity that follows a meeting is not postponed on its own**: the
  meeting carries the date (readable 400).
- **A task description is rewritten only when it is plain paragraphs.** A
  description formatted on the desktop (list, bold, link) is returned with
  `description_editable: false`, and the route refuses `description_text`
  rather than flatten it.
- Every new write route runs inside a savepoint: a gesture refused halfway
  leaves nothing behind, although Odoo commits a returned error response.
- The caller's access rights apply everywhere. As on the desktop, an activity
  assigned to the caller can be read and closed even on a record they cannot
  read (that is `mail.activity`'s own rule).

## Times and colours

Instants leave in UTC with an explicit `Z` and are rendered by the phone in its
own zone — formatting server-side would pick one zone for a person who may not
be in it. The day buckets behind the grid badge are the exception: they are
computed in the IANA zone the app supplies, falling back to the account's, and
the response always says which one was used.

Colours are computed with Odoo's own rule (`((key - 1) % 55) + 1` over the
complete `$o-colors` list) so the grid on the phone paints exactly what the
Calendar view paints on the desktop, plus the 55 %-white mix the stylesheet
applies.

With `bf_color` installed, an event carries the colour the desktop resolves
for the person (the Nextcloud calendar's colour, or their own), and the phone
paints that colour, softened the same way.

## Out of scope, on purpose

Verbatim transcripts, review notes and structured notes never leave the
server. A phone that is lost must not carry the transcript of a client
meeting; only the summary and the decisions travel.

## Languages (18.0.3.9.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The mobile routes have no session language: they take the language of the device's user. Refusals returned to the app (window too wide or reversed, unknown attendance state, meeting the user does not attend) are in that language, and so is the note left on a meeting's thread by an RSVP or by adding or removing attendees. Task state and priority labels sent to the app are translated instead of returning the English source to everyone. The attendee note separates names with a comma, correct in both languages.

## Requirements

- Odoo 18 with `calendar` and `project`
- `bf_email_management` — it carries the two reminder verbs (`bf_snooze`,
  `bf_dismiss`) and the durable acknowledgement that gives an occurrence a
  stable key. Without it there is no round trip, so the dependency is real and
  not a shortcut.
- The meeting module is **not** required: its agenda and minutes badges are
  read when the fields exist, and the app hides the section when the
  capability is absent.

## Licence

LGPL-3. See [`LICENSE`](LICENSE).
