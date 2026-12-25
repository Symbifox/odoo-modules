# BF Calendar - Time off

Book your time off in the calendar, and what should follow it does: your
out-of-office reply, invitations received while away declined, your absence
shown wherever your contact is, and your booking pages saying you are away.
Chosen appointment types stay open during time off, on your meeting slots only.

## Why

Time off often lives in the calendar as a plain all-day event, and nothing
follows it: no absence on the contact, no out-of-office reply. The booking
pages simply leave the days out, and nobody can be let in during the break,
not even on a slot chosen for it.

## How it works

### The « Time off » tag

At installation, a calendar tag named « Congé » (or « Time off » in an
English house) is created and marked *Time off* (`bf_is_leave`, a column of
the tags list). A tag of that name that no event carries is taken instead,
and stays yours. Any tag no event carries yet can be marked: the box of a tag
already in use does not switch, because its events would turn into time off
(or back) behind their organizers. Make a new tag instead. Deleting a time
off tag switches off the time off of its events.

The installation writes no event: the new column starts empty, so no CalDAV
etag moves and no phone downloads the calendar again.

An **all-day** event with that tag, organized by an active internal user, is
their time off:

- it holds one absence of their contact (`bf_contact_absence`), nature
  *Holiday*, over the event's days;
- from that absence, `bf_contact_absence_autoreply` arms the out-of-office
  reply for the period and declines the invitations received during it;
- moving the event moves the absence; archiving it, deleting it or removing
  the tag archives the absence (the reply is switched off, its send log is
  kept); restoring the event brings it back;
- time off is always *Busy*, even when set to free afterwards: it closes the
  booking pages;
- the organizer's own place on the event is accepted, so the declining of
  invitations never declines the time off itself;
- handed to someone else, the former organizer's absence and reply end;
- no « check in on their return » reminder is set on the person's own
  contact.

Left alone, on purpose:

- a **timed** event (an afternoon off) closes the booking pages like any busy
  event, but arms nothing: a reply for the whole day would answer people the
  person is there for;
- an occurrence of a **recurring** event: the reply refuses those too;
- someone else's time off: only the person, an email administrator or an
  administrator sets or moves their reply. A colleague who tags someone's
  event gets a note on the event, and the event is saved. A write by the
  system account (a calendar pull, an automated action) never sets anyone's
  reply either; switching one off stays open to anyone who may change the
  event;
- time off longer than the ceiling of the detection by title
  (`bf_email.absence_calendar_max_days`, 90 days unless set): a tag put on
  the wrong event would answer for months. A note says so on the event.

The detection by title (`bf_email_management`) stands aside only for the time
off that holds its absence; a reply it had armed for that event gives way to
this one.

When the absence cannot follow (another absence already covers those days,
another reply is already armed), the event is saved and the reason is noted
on its thread.

### On an appointment type

Two boxes, both off until ticked:

- **Open during my time off**: during time off, the meeting slots
  (`bf_calendar_block_appointment`) of the people of this type stay bookable
  through it, public holidays included. Their working hours stay closed, and
  any other busy event still closes the slot. Only the time off and public
  holidays of the person whose slot it is are set aside: when the type books
  several people together, the others must be there. An appointment taken
  that way is accepted for the person on leave, so their declining of
  invitations does not decline it. For the few people who may book you while
  you are away.
- **Show my time off**: a day off is listed on the booking page as « On time
  off » instead of being left out, from today on, when nobody who could take
  the appointment is there that day. A combination without a person (a room)
  is never on time off. A month of days off only still says there is nothing
  to book.

Install it where `bf_calendar_block_appointment` and
`bf_contact_absence_autoreply` are installed.

## Requirements

- Odoo 18.0 Community, `calendar`.
- `bf_calendar_block_appointment` 18.0.1.0.2 or later (the meeting slots that open booking).
- `bf_contact_absence_autoreply` 18.0.1.1.1 or later, with `bf_email_management`
  18.0.11.90.0 or later (the contact's absence, the out-of-office reply and the
  declining of invitations).
- `bf_appointment` 18.0.3.4.0 and `bf_booking` 18.0.2.2.9 or later (the booking
  pages and the combinations).

Note that `bf_contact_absence_autoreply`, `bf_email_management`, `bf_appointment`
and `bf_booking` are published under the Business Source License 1.1, while this
module is LGPL-3.0: it does not load without them.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-12-24 | Time off tag, absence and out-of-office reply from the calendar, types open during time off, days off on the booking page |

## License

LGPL-3.0
