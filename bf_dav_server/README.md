# Calendar and contacts sync (CalDAV, CardDAV)

`bf_dav_server` makes Odoo a CalDAV and CardDAV server. Thunderbird, Apple
Calendar and Contacts (macOS, iOS) and Android through DAVx5 read and write the
Odoo agenda and contacts directly, without Nextcloud or any other relay.

## What a client sees

| Address | What it is |
|---|---|
| `/.well-known/caldav`, `/.well-known/carddav` | Discovery (RFC 6764): redirect to `/dav/` |
| `/dav/principals/<user id>/` | The user, with their calendar and address book homes |
| `/dav/calendars/<user id>/<calendar>/` | One collection per **Calendar for apps** (`bf.dav.calendar`) |
| `/dav/calendars/<user id>/s-<id>/` | A colleague's calendar shared with `bf_calendar_share` |
| `/dav/addressbooks/<user id>/company/` | The company's Odoo contacts (`res.partner`) |
| `/dav/addressbooks/<user id>/personal/` | The user's private book, outside the CRM |
| `/dav/addressbooks/<user id>/<book>/` | Any other private book of the user, one collection each |
| `/dav/addressbooks/<user id>/s-<id>/` | A colleague's private book shared with the user |

Odoo has one agenda per person; apps expect several named calendars. A
calendar for apps is the *home* of the events created in it. The owner's
default calendar also shows every event they attend whose home is someone
else's, which is what the Odoo agenda shows.

In Odoo's Calendar app, the side panel has a **Calendars** section: one
checkbox per calendar, in the calendar's Odoo color. It always lists every
calendar of the user, even those with no meeting in the period shown;
unchecking one hides its meetings.

## Setting up a device

Preferences → *Account Security* → **New app password** (Odoo asks for the
password first, as for its own API keys). Each device gets its
own password: an Odoo API key of scope `dav`, which opens the calendars and
address books only. It does not open the Odoo login nor the API, and an API
key does not open the calendars. Revoke it from the list of keys in the same
tab.

* Thunderbird, macOS, iOS: the server address (`https://your.odoo/`) and the
  login are enough; the app discovers the rest.
* Android: DAVx5, *Login with URL and user name*, same address.

## What makes the round trip

Create, modify, delete; series (daily, weekly, monthly by date or by weekday,
yearly), moved and cancelled occurrences; attendees and their answers;
privacy (with Apple's `X-CALENDARSERVER-ACCESS`); busy/free; tags; reminders.
Everything an app writes that Odoo does not model is kept and handed back
unchanged: `X-MOZ-*`, `X-APPLE-*`, attachments, the reminders exactly as the
app wrote them (their `UID`, `X-WR-ALARMUID`).

### `URL`: the meeting's agenda

When `bf_meeting` is installed and the meeting has an agenda, the VEVENT served
carries a `URL` property pointing to that agenda (RFC 5545 §3.8.4.6). This is how
a colleague who does not work in Odoo (Thunderbird, Nextcloud's web calendar, a
phone) reaches the agenda of their meeting.

Three guards:

- **soft link** (`hasattr`): `bf_meeting` is not a dependency;
- **an internal meeting only**: the rule of `_bf_agenda_link()` without a
  partner. The reader is known here, but the file they keep in their app may
  travel elsewhere;
- **the reader's rights**: the agenda is read under their record rules, so who
  cannot open it does not get the link. Nothing is served at the `titles`
  level.

### Reminders and their state

| App | Seen / snoozed / dismissed |
|---|---|
| Odoo (reminder popup, `bf_email_management`) | `bf_dismissed_at`, `bf_snoozed_until` on the attendee |
| Thunderbird | `X-MOZ-LASTACK`, `X-MOZ-SNOOZE-TIME[-<occurrence>]` |
| Apple | `ACKNOWLEDGED` and snooze `VALARM` (RFC 9074) |
| Android | stays on the phone (Android does not sync it) |

The server translates between the three, per person: dismissing a reminder in
Thunderbird dismisses it in Odoo and on the Mac, and the other way round. With
`bf_email_management`, a reminder dismissed or snoozed in an app is also closed
in Odoo's other tabs and on Symbifox Mobile, once the write is committed, and a
dismissal newer than a snooze set elsewhere ends that snooze.

On Android, reminders are best left to Symbifox Mobile, with the calendar read
there and DAVx5 used for contacts only: Android keeps a reminder's state on the
phone, and a phone that also syncs the calendar rings twice. Symbifox Mobile
rings the reminders a person's apps hold for a meeting they were invited to
(what Thunderbird or Apple sent back last, all-day ones counted from midnight
in their zone), and otherwise the meeting's own. The time the
phone was reached is not served to apps and does not change an event's ETag.

Apple's own default reminder (`X-APPLE-DEFAULT-ALARM`) stays on the device that
added it, and a `CLASS:PUBLIC` an app writes on everything does not make public
an event left at its owner's default privacy.

**A write that only changes the state of a reminder changes nothing else**:
the event is not written, its `SEQUENCE` does not move, nobody is notified.
This is what a Nextcloud mirror of reminder state cannot do: Nextcloud sends
"Invitation updated" to every guest on any write.

## Invitations

Odoo is the only sender. The server announces `calendar-auto-schedule`, so
Thunderbird and Apple do not send invitations themselves.

* New guests: Odoo's invitation, as when a guest is added in Odoo.
* Changes made in an app: handed to `bf_calendar_invite`
  (`_bf_announce_remote_change`), which sends its notice only when
  `bf_calendar_invite.auto_change_notice` is on, exactly as for the Nextcloud
  pull. When it is off and a notice is owed, the person who made the change
  gets a to-do, *Send the update to the guests*, due the same day, on the
  meeting's document (a task, a lead) or else on the first guest's contact,
  since a meeting cannot hold activities; its note links to the meeting. It
  closes itself once the guests are told, the meeting has started or the change
  is undone. For a series, the next occurrence is the one looked at.
* Never: for an event organized by someone outside the company (an invitation
  the user received), for guests the app marks `SCHEDULE-AGENT=CLIENT`, when a
  device uploads more than 5 objects in 2 minutes (first sync of a device that
  had local events), or when `bf_dav_server.send_invitations` is `0`.

A write from an app never feeds the Nextcloud mirror (`calendar_nextcloud_sync`,
`contacts_nextcloud_sync`): a pushed PUT cannot be rolled back, and Nextcloud
mails every guest on any write. A calendar used from apps is fed by Odoo only.

Events organized by the system user (synced from Nextcloud) are served as
organized by the owner of the calendar they live in.

## Contacts

The company book serves the Odoo contacts (persons and companies) that are
active, not portal users, and not tagged with one of the book's excluded tags
(Calendar → Configuration → *Address books for apps*, administrators).
Name, company, job title, first email, phone, mobile, first address, website,
tags and photo map to Odoo fields; everything else (more emails and numbers,
birthday, notes, profiles) is kept on the side for that user and handed back to
that user only: a colleague's phone never sees it. Notes written
on a phone never enter Odoo's internal notes. A contact deleted on a phone is
archived in Odoo, never destroyed. Creating a contact needs Odoo's contact
creation right. A picture re-encoded by a phone never replaces a larger one, and
a country is read by name in the installed languages (never as the first
country whose code starts with the same letters).

The personal book stores cards exactly as the app wrote them.

### Several address books

Each user may keep as many private books as they like, each served as its own
collection: Thunderbird adds them one by one, DAVx5 shows a checkbox per book,
so every device syncs the books it needs. A book is created:

* in Odoo: *Contacts* → *Personal address books* → **My address books** → New
  (also reached from *My profile* → *Account Security*). The book's form gives
  its own address, for an app that adds books one by one;
* from an app that creates address books (DAVx5): extended `MKCOL` (RFC 5689)
  with an `addressbook` resource type. A plain collection is refused, and so
  are the names `company` and `s-<id>` (kept for the company book and for books
  shared with you).

Deleting a book from an app archives it with its cards; it comes back from
*My address books* (filter *Archived*). A new book created afterwards under the
same name starts empty: the archived one steps aside. The private book given
at first is given once: a user who archived it does not get a new one.

**Import contacts (.vcf)**, on a book's form, pours an export (Nextcloud,
Google, Apple, a phone) into that book: each card is kept as exported. A card
without a UID gets one drawn from its own text, so importing the same file
again adds nothing; a card already in the book (same UID) is skipped, a card
without a name is counted as unreadable. Private books and their cards are read
by their owner only (administrators excepted); a user creates, renames and
archives their own books, never someone else's, and never turns one into the
company book.

Apple Contacts syncs the books of an account together and does not let you
choose among them.

### Sharing a book with a colleague

On a book's form, *Shared with* opens it to colleagues (internal users), in
**Read** or **Read and write**. The colleague's apps list it in their own home
as `/dav/addressbooks/<their id>/s-<book id>/`, named "Book (Owner)", and it
appears in their *My address books* with its owner. In read, their app is
refused any change (403); in read and write, a card they add, change or delete
is the owner's and every device of the owner sees it. Only the owner shares,
renames, imports into or archives the book; a colleague's app can neither
delete nor rename it. Turning a share off (or archiving the book) takes the
book off the colleague's devices at their next sync.

### Personal cards on screen

*Contacts* → *Personal address books* → **Cards** lists the cards of your own
books and of the books shared with you, with a side panel to pick a book. The
company contacts keep their own list: a private card never mixes with them.

* One search box finds a card by name, organization, email or number. A number
  is found however it is typed or stored (only digits are compared, without the
  extension), with at least three digits. What is typed counts as a number up
  to its first letter: `bureau 555` or an email address holding digits finds
  no card by them.
* A card opens read-only: every number (a call link each) and email, the
  organization, job title, addresses, website, birthday and note. Cards are
  written on the devices (Thunderbird, a phone) or by an import, not here.
* **Copy to company contacts**, on a card of one of your own books, creates a
  company contact from it: name, organization, job title, first email, a mobile
  and another number, first address, website and picture. The card stays in
  the book; its note, birthday, other numbers and your own groups stay private.
  It needs Odoo's contact creation right. A contact attached to a company you
  already have takes that company's address, as any Odoo contact does; a
  picture Odoo cannot read and a site that is not a web address are left out.
* A company contact that is the card already is opened instead of duplicated:
  one with the same email or the same mobile number, or with another number of
  the card and the same name (a switchboard is shared by several people, so
  its number alone does not make two contacts one). Extensions are not
  compared.
* An administrator reads the cards of their own books and of the books shared
  with them, like anyone: on screen and through the API. They still list every
  book (name, owner, number of cards), archive it, delete it and hand it over
  to another owner (who then reads it; the previous owner sees the change).
  Only a book's owner shares it, an administrator included, and a book shared
  for reading is not written by anyone else, an administrator included. Before
  18.0.1.7.0 an administrator read every card. As with any Odoo data, this
  does not hold against an administrator who goes to superuser mode or who
  hosts the database.

The list and the search read columns copied out of each vCard when it is
written (organization, numbers, emails): a list never loads the cards' text,
pictures included. The cards stored before 18.0.1.7.0 are given their columns
by the upgrade, without changing their date or their book's sync token. Should
that step fail, the upgrade goes on and says so in the log; the columns are
then filled from an Odoo shell with
`env['bf.dav.card']._bf_dav_backfill_columns(); env.cr.commit()`. The columns
keep the first 50 numbers and the first 50 emails of a card.

`bf.dav.addressbook._bf_dav_add_simple_card(name, phone)` adds a card born in
Odoo (a name and a number) to a personal book, for a gesture made elsewhere in
Odoo; it is refused to who could not write the same card from a phone, in
superuser mode too: the user of the environment is who is judged.

`bf.dav.card._bf_dav_cards_changed(book_ids, owner_ids, phone_keys)` is an
extension point, empty here, for a module that shows elsewhere what a card
says (the name of a text message thread). It is called after cards were
created, rewritten, moved or deleted, and after a personal book was archived,
restored, handed over or deleted, with the numbers the cards carried before
and carry now (digits only). It runs behind a savepoint: a listener that
raises loses its own work and never fails the write of a phone. Override it
from a module that depends on this one.

## Conflicts and sync

Strong ETags, `If-Match` / `If-None-Match` honored with 412: a write based on
an outdated copy is refused, never merged in silence. Incremental sync with
`sync-collection` (RFC 6578) and `getctag`, on a change journal kept 90 days;
an older token is refused and the client resynchronizes in full. A refused
request leaves nothing behind (savepoint).

## Limits

* Repeat rules Odoo cannot hold (`BYSETPOS`, several days of the month,
  several months, hourly) are refused with 403 rather than approximated.
* Tasks (`VTODO`) are not served.
* A series "with no end" holds 720 occurrences in Odoo: a device shows more.
* `RECURRENCE-ID` and `EXDATE` are served in UTC: the time zone definitions
  built from pytz stop in 2037, and an occurrence identity must not depend on
  them. The master of a series is its most common shape.
* Other people's private events are shown as busy blocks, as in Odoo.
* Outlook does not speak CalDAV/CardDAV.
* Personal cards on screen: a number is matched on its last ten digits, so a
  number written with a leading 0 in its country is not found by its
  international form; a card in vCard 2.1 shows its quoted-printable text as
  is.
* Deleting a meeting from an app does not notify its guests (as in Odoo);
  with `bf_calendar_trash`, the meeting goes to the trash.
* Archiving a calendar takes it off the Calendar app's "Calendars" section,
  but not its meetings off the screen: archiving a calendar does not touch its
  events, and the section no longer carries a checkbox for them, so they stay
  visible and can no longer be unchecked. Archive the events too to hide them.

## Technical notes

* Reads of a collection are done in bulk, as superuser after checking the
  user's access, with Odoo's masking of private events applied explicitly.
* The module adds an index on `calendar_attendee (event_id, partner_id)`: Odoo
  has none, and listing a 12 000-event calendar otherwise reads the attendee
  table once per event.
* Installation gives existing events, series and contacts a stable UID (the
  Nextcloud UID when there is one) and creates one calendar per Nextcloud
  calendar configuration, so that moving a client from Nextcloud to Odoo shows
  the same objects, not copies.
* Soft links: `bf_email_management` (reminder state), `bf_calendar_share`
  (shared calendars), `bf_calendar_invite` (notices, status, sequence),
  `bf_calendar_hold`, `bf_calendar_block`. None is required.

## Requirements

* Odoo 18.0, with `calendar`, `contacts` and `mail`.
* Python: `vobject`, `lxml`.
* The site must answer on HTTPS at the address given to the apps, without a
  redirect: calendar apps do not follow one while they look for calendars.
  When `web.base.url` is not that address, set `bf_dav_server.public_url`.

## Changelog

* **18.0.1.9.0**: a guest's role travels through CalDAV. When `bf_meeting` gives guests a role,
  the served event carries it as `ROLE` (`REQ-PARTICIPANT`, `OPT-PARTICIPANT`,
  `NON-PARTICIPANT`, the last without `RSVP`), and a role the organizer's calendar app writes
  comes back into Odoo. A client that sends no `ROLE` leaves the roles set in Odoo alone. One
  occurrence of a series whose only change is a guest's role is served on its own, so the
  organizer's next upload (an acknowledged alarm is enough) no longer writes the series' role
  back over it. Without `bf_meeting`, nothing changes.

* **18.0.1.8.0**: the calendar of an event is the first line of its form, and
  shows on its popover in the Calendar app. The organizer moves the event to
  another of their calendars from the popover, without opening the form; a
  recurring event moves with its whole series, as one resource of the calendar
  apps (same rules as a CalDAV MOVE: the organizer, into a live calendar of
  their own). The
  Calendars section paints a calendar with its exact color when
  `bf_dav_server_color` gives it.
* **18.0.1.7.0**: personal cards on screen. *Contacts* → *Personal address
  books* lists and searches the cards of your books and of those shared with
  you (name, organization, email, number), opens a card read-only, and copies
  one card at a time to the company contacts. Searching the cards used to read
  their file name, so no name was ever found; a card could not be opened.
  An administrator no longer reads the cards of a book that is not shared with
  them. New extension point for what a card names elsewhere in Odoo.
* **18.0.1.6.0**: a private address book is shared with a colleague, in
  read or read and write; the colleague's apps list it in their own home. Only
  the owner shares, renames, imports into or archives it. A refused record is
  never named after the contact in an access error.
* **18.0.1.5.0**: several private address books per user, each its own
  collection, created in Odoo or from an app (extended `MKCOL`); a `.vcf` file
  is imported into a book; a book deleted from an app is archived with its
  cards.
* **18.0.1.4.0**: an archived calendar is no longer listed in the Calendar
  app's "Calendars" section, even when a meeting of the period on screen still
  points to it; its meetings stay visible (see *Limits*). The section asks the
  server to sort out only the calendars it is already showing.
* **18.0.1.3.0**: a meeting with an agenda carries its link (`URL`) to the
  apps, under the reader's rights (`bf_meeting`, optional).
* **18.0.1.2.0**: a reminder dismissed or snoozed in an app is closed in Odoo
  and on Symbifox Mobile too, and a dismissal ends a snooze set before it;
  Symbifox Mobile rings an attendee's own reminders; the phone's delivery stamp
  no longer changes the ETag (an app's dismissal right after a reminder rang no
  longer met a 412); without the automatic change notice, a change made in an
  app gives its author a *Send the update to the guests* to-do (on the meeting's
  document or the first guest's contact). Needs
  `bf_email_management` 18.0.11.65.0 or later for the phone's part.
* **18.0.1.1.4**: the app password window keeps its title once the password
  is shown.
* **18.0.1.1.3**: a meeting deleted in an app goes to the trash when
  `bf_calendar_trash` is installed, as when it is deleted in Odoo; an
  *Address books for apps* screen (administrators) to set the tags the company
  book leaves out; labels: the Calendar app's section is "Calendars" in every
  language, the app password window has a title, readable field names; the
  French catalogue is reloaded over the database on update.
* **18.0.1.1.2**: comments and documentation only.
* **18.0.1.1.1**: the Calendars section of the Calendar app lists every calendar
  of the user, even those with no meeting in the period shown; each checkbox
  takes its calendar's color.
* **18.0.1.1.0**: Calendars section in Odoo's Calendar app; each calendar has
  an Odoo color, and an event takes the color of its calendar.
* **18.0.1.0.1**: the app password wizard gives the site's public address.
* **18.0.1.0.0**: first release.

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2029-01-01).
