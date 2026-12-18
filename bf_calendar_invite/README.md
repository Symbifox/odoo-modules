# BF Calendar — usable invitations (`bf_calendar_invite`)

Makes the **EMAIL** and **SMS** buttons on a calendar event produce something a
recipient can act on.

## What core does, and where it stops

The EMAIL button (`action_open_composer`) loads a template that describes the
meeting but carries **no `.ics` attachment and no link to the event**. The
recipient reads the details and has nothing to click and nothing to add to
their calendar. The `.ics` is only ever attached by "Send Invitations", a
button core keeps in the Invitations tab behind the developer group.

The SMS button opens the composer with an empty body.

## What this adds

- **`invitation.ics` on the EMAIL button.** Attached through the template's
  dynamic report, so it survives the composer's recompute and is regenerated at
  sending time. Same file core produces for its own invitations.
- **A link to the invitation page**, where the attendee can accept or decline.
  Only when the event has exactly one attendee besides the organiser — the
  token in that URL *is* the attendee's identity, so one link cannot be handed
  to a group.
- **A day-before confirmation reminder** (7.0), for the meeting someone typed
  into the calendar rather than booked through a link. It is armed on the
  meeting **tag**, under Calendar > Configuration > Meeting Types, which also
  carries the instruction line to add (an on-site visit may ask the host to have
  internet ready) and the person the reminder is sent from. Nothing goes out
  until a tag is armed. A cron every quarter hour sends inside a bounded window
  — a notice period, then a tolerance for a missed pass — marks the meeting so a
  second reminder cannot follow, and leaves a meeting backed by a booking alone.
  The outside guest gets the day, the hour, the tag's instruction, the joining
  link and, when they are the only outside guest, a **Confirm or cancel**
  button; the meeting's "C" badge is set when they answer, not when the
  reminder leaves.
- **A branded message**: the shared mail layout
  (`bf_onboarding_base.bf_mail_layout`, replaced by `bluefox_branding`'s when
  installed) dresses it with the company's colours, logo and footer, rather than
  a bare block of text. The content keeps the company's brand colours
  (`res.company`, fields from `bf_onboarding_base`).
- **Written in the guests' language.** "Send Invitations" renders one message
  per attendee and can follow each of them; the EMAIL button renders one
  message for the whole list and has to choose. It takes the outside guests'
  language when they share one, and the organiser's when they do not.
- **A prefilled SMS**: title, date and time, and the same link. Kept inside the
  GSM-7 alphabet and under 160 characters so a reminder stays one segment.

- **A meeting status** (`Tentative` / `Confirmed` / `Cancelled`), distinct
  from "Attending?". The status says whether the meeting itself is going
  ahead; "Attending?" is one guest's answer to the invitation, so a confirmed
  meeting can have guests who declined and a cancelled one can have guests who
  had accepted. It is written into the `.ics` `STATUS` property and read back
  from it, so it survives a round trip through a calendar client. Only the
  three values RFC 5545 §3.8.1.11 defines for a VEVENT exist: a status a
  client invented is not silently promoted to "confirmed". Shown on a popover
  in the calendar view, and — from **v18.0.3.2.0** — on the tile itself: a
  tentative meeting is hatched at 45°, the texture core already uses for
  `o_event_hatched`. Not a paler fill or a lower opacity: core already dims
  every meeting awaiting an answer, which on a real calendar is nearly all of
  them, so a paler tentative would have been invisible. The hatching is drawn
  in `currentColor` — the tile's own text colour, which core has already
  contrasted against each of its 56 palette entries — so it reads on all of
  them, in light and dark alike, without restating a single value. A meeting
  with no status set stays unmarked: the field was deliberately never
  backfilled, and painting absence as "confirmed" would assert a confirmation
  nobody gave.
- **Cancelling a meeting instead of deleting it** — from **v18.0.5.0.0**. The
  calendar popover's "Delete" is replaced by "Cancel", and the reason is under
  the button rather than on it: core's `calendar.event.unlink()` notifies
  nobody. It refreshes alarms and returns; the `calendar` module ships an
  invitation template and a date-change template, and **no cancellation
  template at all**. Deleting a meeting from the grid therefore removes it from
  Odoo and leaves it in every guest's own calendar, for good.

  "Cancel" does three things instead. It marks the meeting cancelled, so the
  tile is struck through and stays where it is — the slot was held, and an
  agenda that loses the entry cannot answer "what was I supposed to be doing at
  10?" a week later. It sets `show_as` to *free*, which is what actually gives
  the time back: the booking slot generator counts an event as busy on
  `show_as == "busy"` alone, so this line, and only this line, is what makes a
  kept meeting harmless to the slot picker. And it offers a cancellation
  notice — **unticked by default**, because a message that leaves the building
  cannot be recalled — written in the guests' language and carrying a
  `cancellation.ics` with `METHOD:CANCEL`, `STATUS:CANCELLED` and a bumped
  `SEQUENCE`, which is what makes a calendar client *remove* the entry rather
  than redraw it. The dialog names the guests who would be written to, and
  drops the organiser and anyone with no address, so the choice is made
  against a list rather than against an idea of one.

  "Delete" comes back on a meeting that is **already cancelled**: the cleanup
  is still available, just after the fact. The popover also keeps "Delete" on a
  recurring meeting, where "Cancel" is not offered: a bubble has no room to show
  which dates a choice would reach. Cancel a series from the form's button
  instead, whose dialog asks that question with the dates written out (see
  *Cancelling a recurring meeting*, from **v18.0.6.2.2**).

  Writing the status by hand does the same thing. The coupling between the
  status and `show_as` lives in `write()`, not in the cancel path, which makes
  it true for every writer: the form's radio, the popover, a data import, and
  the CalDAV pull that turns an incoming `STATUS:CANCELLED` into this field —
  someone who cancels a meeting in their own calendar client has freed their
  time there, and Odoo now agrees. An explicit `show_as` in the same write
  still wins; the coupling is a default, not a lock.
- **Telling the guests that a meeting changed** — from **v18.0.6.0.0**. Core
  notifies on one rule, `'start' in values`, with its own undressed
  `calendar_template_meeting_changedate`: a meeting that is lengthened, moved to
  another room or given a new joining link tells nobody. The module now sends a
  branded **change notice** that shows, line by line, the **before and after**
  of every material field (start, end, title, place, joining link), in the
  guests' language, with the `.ics` attached — same UID, bumped `SEQUENCE`, so
  the guest's existing entry moves instead of a second one appearing. The
  "before" is **what the guests hold**, not the previous value: each meeting
  keeps a baseline captured before the first unannounced change
  (`bf_change_baseline`) and the revision last announced
  (`bf_ics_sequence_notified`), so two moves in a row make one message, and a
  meeting moved and moved back has nothing to say. Core's own date-change mail
  is stood down, so nobody is written to twice.

  Who decides when it leaves depends on where the change came from. A change
  made **in Odoo** waits for a person: the meeting shows a banner, "This meeting
  has changed since the guests were last written to", and a **Tell the guests**
  button that opens a dialog listing the changes and the recipients (the
  organiser and guests without an address are dropped). Dragging a block across
  the grid is a single gesture with no dialog behind it, which is why the
  banner exists. A change **pulled from another calendar** (flagged by the
  sync module with the `bf_remote_change` context key) is announced on its own,
  but only when the system parameter `bf_calendar_invite.auto_change_notice` is
  explicitly true — off by default, so installing the module sends nothing to
  anyone. A **Guests not told** filter lists the meetings still owing a notice,
  and `_bf_notice_overdue()` returns those left unannounced past a grace period
  (`bf_calendar_invite.notice_grace_hours`, 24 h by default), for a monitoring
  job to report. The upgrade migration declares every past revision
  announced, so nothing is sent about old changes.
- **A clickable location.** Where a meeting's location is a room URL — which is
  most of them, once one is filled in — following it took selecting the text by
  hand. The field stays a free `Char`; only the part actually recognised as a
  URL becomes a link, the text around it stays text, and a value with no URL
  renders exactly as before. Core's `url` widget was not the one-line answer it
  looks like: it turns the *whole* value into a link and prefixes anything
  without a scheme, so a street address would have become a dead hyperlink —
  worse than no link at all, because it offers itself and leads nowhere.
- **A POKE button** — a short "are we still meeting?" note to the guests, in
  their own language. No `.ics` is attached: the event has not changed, and
  re-attaching one reads as a reschedule. The message repeats where to join
  instead, because the commonest reason someone is missing is that they cannot
  find the link. Since 6.3 the sentence names no meeting and sets nothing in
  bold ("Just checking that we are still meeting at 5:30 PM? Here is the link
  if you need it:"): an event's name is often long and formal, and in bold
  mid-sentence it lent its bold to whatever the organiser typed in its place.
  The hour carries non-breaking spaces, and an all-day meeting is poked about
  "today". The subject asks the question, then names the meeting ("Still on
  for 5:30 PM? · <name>", the computed `bf_poke_subject`, in the message's
  language): the name alone, the invitation's subject, made the poke read as
  the invitation sent a second time.

Both remain drafts: the composer opens, the user edits and sends.

## The `.ics` identity — what makes an update an update

Odoo's "date updated" mail already went out on every reschedule. What it carried
updated nothing.

`calendar.event._get_ics_file()` builds the calendar with `vobject.iCalendar()`
and **sets no UID**. vobject therefore invents one at every serialization, out
of a timestamp, a random number and the container hostname — two serializations
of the same event fifty minutes apart carry two different UIDs. A calendar
client receiving a `METHOD:REQUEST` under an unknown UID **adds an entry**; it
cannot move the one it holds. That is why a meeting moved in Odoo only ever
reached a guest's calendar through the remote calendar's own iMIP plugin: the
identity of the meeting lived there, not in Odoo.

This module therefore puts three things on the event:

| Field | Role |
|---|---|
| `bf_ics_uid` | the RFC 5545 identity, reused by every later `.ics` |
| `bf_ics_sequence` | the revision (`SEQUENCE`, RFC 5545 §3.8.7.4) |
| `bf_ics_recurrence_id` | for an occurrence pulled out of its series, the slot it used to hold |

⚠️ **`x_nc_uid` wins where it exists.** That field belongs to
`calendar_nextcloud_sync` and holds the UID the remote calendar already knows;
minting a second one beside it would give one meeting two identities. The link
is **soft** (`in self._fields`) — this module also runs on tenants with no
calendar sync at all.

⚠️ **The revision only moves on a material change** — start, stop, title,
location. Not on the description: a typo fixed in the notes is not a reschedule,
and bumping `SEQUENCE` for it would train clients to re-ask guests for nothing.
The comparison is made on **normalised** values: the web client posts `start` as
a string while the record holds a `datetime`, and a raw `!=` would find them
different at every save.

### Recurrence

Core copies the `RRULE` onto **every** occurrence, so the `.ics` for a single
moved Thursday describes a whole weekly series. Three shapes here:

- a plain meeting: its own UID, no `RECURRENCE-ID`, no `RRULE`;
- the **base** event of a series: the series UID and the `RRULE`;
- **any other occurrence**, and the base itself once it is **cancelled**: the
  series UID plus a `RECURRENCE-ID` naming the slot, and no `RRULE`.

⚠️ A cancelled base is named by its slot. To a calendar client the series UID
without a `RECURRENCE-ID` means "the whole series": cancelling only the first
meeting with the base's identity would remove every meeting from the guests'
calendars.

⚠️ The `RECURRENCE-ID` is the **original** slot, not the new one — it answers
"which occurrence moved". It is captured **before** the write: once `start` is
overwritten, the slot the occurrence used to hold is gone. An occurrence
detached before the field existed therefore has no anchor, and falls back to an
identity of its own. Standing alone is wrong in the small; rewriting the series
is wrong in the large.

### Organiser and description

`ORGANIZER` is built from a **parsed** address. `res.partner.email` is not
guaranteed to hold a bare address, and `"mailto:" + email` then produces a URI
that is invalid under RFC 6068 — a client that rejects the URI rejects the whole
VEVENT. The field is not repaired: its value may well be wanted as it stands,
and an ICS generator is not the place to rule on that.

The description loses its `text/html,…` wrapper. Events pulled in over CalDAV
can carry a description shaped as `text/html,<percent-encoded html>":<the same
text, in plain>` — a `data:` URI that lost its scheme on the way in. The plain
half is taken as it stands; it comes from the producer, not from us. ⚠️ Only the
**outgoing copy** is repaired: the field itself keeps its value, and the next
event ingested arrives the same way.

### Cancelling a recurring meeting

From **v18.0.6.2.2** the cancel dialog, on a series, asks the question core asks
of anyone who edits one, with the dates written under the choice (how many, the
first and the last touched):

- **this meeting only** — the default, because the safe state touches one date;
- **this meeting and the following ones**;
- **the whole series** — every occurrence that has not ended yet. The ones
  already held are left as they were: striking the past out of a calendar would
  rewrite it.

This does not go through core's `recurrence_update`. Writing the status on
occurrences is an ordinary write on fields that are not recurrence fields, so
core applies it where it is told and asks nothing. The occurrences stay in their
series, struck through, with the slot given back.

**One email per action**, not one per date. Its `.ics` is a single
`VCALENDAR` with `METHOD:CANCEL` and one `VEVENT` per date, each named by its
`RECURRENCE-ID` and carrying a raised `SEQUENCE` (one calendar per file: several
concatenated would be read by a client as the first one only). Occurrences are
grouped by guest list, so someone invited to some of the dates hears about those
only, and each list gets its own email. An occurrence already cancelled is never
announced twice, and a double click is not an error.

A series with no end is materialised by core as several hundred dates. Cancelling
all of them puts as many `VEVENT`s in the one attachment and one line per date in
the body: the attachment stays whole, but a mail client may clip the body.

## The shared mail layout (6.1)

The four emails (invitation, poke, change notice and cancellation notice) used to
carry their own shell in their QWeb bodies: background, card, a header with the
document title, a "sent from the calendar of…" footer and bottom bars, and the
composer wrapped that again in Odoo's own layout. The bodies now keep only their
content, the title becomes a small eyebrow above it, and the twelve templates
point to `bf_onboarding_base.bf_mail_layout`, which `bluefox_branding` replaces
with its own layout when installed. Shorthand styles that the composer's
sanitizer drops (`background`, `border-left`, `border-right`) are written in their
long forms.

The content keeps its original indentation on purpose. The bodies are translated
term by term, and Odoo loads a translation by exact term: a paragraph whose inner
whitespace changed would no longer match its msgid and would reach
French-speaking guests in English on a fresh install. A test checks that every
translated term of the bodies still exists in them. The change notice, added in
6.0, now also gets the French greeting, closing and button label the other three
bodies had. Since 6.3 the four greet at 15 px, the body size of the shared
layout (it was 16 px, and the first line looked set in another font).

⚠️ Rewording a term of a translated view: on upgrade, Odoo carries the
translation of the most similar old term over to the new one, and the `.po`,
loaded without overwriting, does not replace it. 6.3 therefore sets the
translation of the poke's reworded sentence itself, in a migration.

## Changing the language of one message

The body is rendered once, when the template is picked, so the language cannot
be changed by typing in the composer. Three templates are shipped, with a
single body behind all three: the default one, which follows the guests, and
two that force French or English. Switching means picking another one from the
composer's template dropdown.

The two forced templates ask `res.lang` which variant the database actually has
(`fr_CA`, `en_CA`, …) instead of naming one. A deactivated language only half
works: the prose comes out right, because an untranslated term falls back to
the English source, while `format_datetime` resolves its locale among the
*installed* languages and drops back to the first one. The message then reads
"Here are the details" above "jeudi 10 septembre".

## The agenda link (7.1) and what to prepare (7.2)

Without it, a colleague whose calendar is Nextcloud, Thunderbird or a phone had
no path to the agenda of their own meeting: no template named it, and no `.ics`
carried a `URL` property. Three emails now carry the link, and the `.ics` too:

| Where | When |
|---|---|
| Invitation (EMAIL button), change notice, day-before reminder | the meeting has a live agenda **and** every guest is internal |
| `URL:` in the `.ics` (RFC 5545 §3.8.4.6) | same rule |

- **Why "all internal" and not "only to the internal ones".** These messages are
  written once for the whole list, and the `.ics` is one file attached for
  everyone: there is no per-recipient copy to remove the line from.
- **The link is the record's internal link**, never the contribution page's:
  that page's token is a shared secret and has no place in an email an outsider
  can receive or forward.
- **Adding `URL:` does not raise `SEQUENCE`.** A link is not a move, and the
  property is set only when no other module wrote one.

Since 7.2 a colleague's invitation and the day-before reminder also say what to
**prepare**: the agenda's objectives, context and preparation, only what is
filled in. The block never goes to an outside guest (same gate as the link).
The change notice does not carry it: it says what changed, not what to prepare.
Soft link: `bf_meeting` is not a dependency (`_bf_agenda_link`,
`_bf_agenda_brief_html`).

## Received invitations (7.3, 7.4)

An event created from an invitation received by email carries `x_imip_uid`
(set by `bf_email_management`, soft link). Its organiser is someone else, and
its attendees are THEIR guests:

- **The slot is held only once confirmed.** "Tentative" (or no status at all)
  shows the event as free; confirming it shows it busy, and only `show_as ==
  "busy"` removes a slot from online booking (`bf_appointment`). The coupling is
  limited to received invitations: a meeting whose tag arms the reminder is born
  tentative too, and making it free would give away a slot its organiser means
  to keep.
- **Nobody is written to in its place.** No change notice, no cancellation and
  no day-before reminder leaves for a received invitation, even if an outside
  guest was added by hand. Both guards of this module read one test,
  `_bf_est_une_invitation_recue`; `bf_email_management` guards the invitation
  core sends to attendees.

## A booked meeting keeps its booking's identity (7.5)

`bf_appointment` sends its confirmation and reminders under the booking's UID
(`bf-appointment-<id>@<host>`). A change notice sent under the calendar event's
own UID left the old entry at the old time in the guest's calendar and added a
second one. `_get_ics_file` now asks, through a soft link
(`_bf_ics_identite_imposee`, defined by `bf_appointment` only), under which UID
the guests already hold the meeting, and takes its `SEQUENCE` floor, so the
revision never goes back. Without a booking nothing changes; the CalDAV push
keeps its own UID.

## A note in the change notice (7.6)

The change notice dialog has an optional "Note to the guests" box
(`bf_change_note`), sent once with the notice and then cleared. It first serves
to answer a time a guest proposed (`bf_calendar_hold` 18.0.1.1.0): the dialog
opens prefilled (`bf_change_note_prefill`), and the same message moves the
meeting and says why.

## The change notice on a phone (7.6.2)

Before and after now share one cell of the change notice, as two blocks that sit
side by side when there is room and stack when there is not; long addresses (the
join link) wrap. In three columns, the card overflowed a 360 px screen by 8 to
14 px.

## Notes

- The `.ics` carries no `METHOD:REQUEST`, matching what core sends. Mail clients
  offer "add to calendar" rather than treating it as an RSVP invitation, which
  keeps Odoo's own accept/decline links authoritative. The one exception is a
  cancellation, which carries `METHOD:CANCEL` — without it a client redraws the
  entry instead of removing it, and the notice does nothing but inform. The
  value is set on that path only: another module post-processes the same
  builder, and writing a `METHOD` on every path would make the winner depend on
  module load order.
- **Hours carry the company's timezone, not the sender's.** Core's
  `_get_mail_tz()` ends at `env.user.tz`, so an organiser writing from New
  Zealand announces 7 a.m. to a client in Montreal. The chain is `event_tz`
  (recurrences only), then the company's working hours, then the company
  contact, then the sender. 🔴 `event_tz` is **not stored** — core computes it
  from the recurrence — so a meeting that does not recur never carries one, and
  in practice the working hours decide. Odoo creates those working hours at
  `UTC` and nobody edits them: left that way, a 10:30 visit was announced "at
  15:30" to the guest. Setting the company's working hours is the repair, and it
  covers all five of this module's emails at once; the confirmation reminder
  writes a warning to the log when it falls back to `UTC`, so the next case is
  found before a client finds it.
- **The templates are rewritten by every module update.** They are ordinary
  records with no `noupdate`, which is deliberate: the source is `data/`, not
  the database. Rewording them under Settings → Technical → Email Templates is
  good for one message, not for keeping an edit — for that, change
  `data/mail_body.xml`.

## Dependencies

`calendar`, `calendar_sms`, `bf_onboarding_base`.


## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.calendar.event.cancel`
- `bf.calendar.event.change.notice`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Licence

Distributed under the **LGPL-3** licence. See the `LICENSE` file.
