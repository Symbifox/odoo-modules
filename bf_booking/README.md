# Symbifox Booking Core (`bf_booking`)

Book a **combination of resources** (people, rooms, equipment) for a meeting,
with a calendar event, availability checks and a minimal customer portal. This
is the booking core of the Symbifox appointment family (`bf_appointment` and
its extensions), which adds public booking pages, reminders and the rest.

## Concepts

- **Booking type** (`resource.booking.type`): a duration, an offered working
  schedule, a minimum notice, a step between offered start times, and the
  resource combinations that can serve it (in order, or at random).
- **Resource combination** (`resource.booking.combination`): a set of resources
  that a booking occupies at the same time; the combination is available only
  when each of its resources is. A combination may impose its own schedule on
  every resource.
- **Booking** (`resource.booking`): a requester (and other attendees), a type,
  a combination and, once scheduled, a calendar event. Its state follows the
  event: *pending* (no event), *scheduled*, *confirmed* (the requester has
  accepted), *canceled* (archived).

## Behaviour worth knowing

- When automatic assignment is on, the combination is chosen again whenever the
  start changes: the current one if it is still free, otherwise the first free
  one by priority.
- When the combination changes, the users it no longer engages leave the event,
  unless they are also the requester, a guest or the organizer. An attendee added
  by hand in the calendar stays, unless that person was also engaged by the
  booking before. When the event is moved in the calendar and the automatic
  assignment picks someone else, the event catches up at the next save of the
  booking: the new person is added and the former one removed. No notice is
  sent to the person removed.
- The end is the start plus the duration rounded to the minute, as in the
  calendar: a 20-minute slot ends on the minute (it used to end 12 s early once
  the calendar had rounded the duration to 0.33 h). Upgrading to 18.0.2.2.7 puts
  the ends already stored back on the minute.
- A scheduled booking must fit within the type's working hours and the
  combination's availability. Existing calendar events of the resources count
  as busy time while a booking is being analysed, so an existing appointment
  blocks the slot.
- Changing a type, a combination, a resource, a working schedule or a calendar
  event re-checks the bookings involved. Bookings that are already over are
  not checked.
- That re-check does not depend on who makes the change: it runs with elevated
  rights over every booking involved, so a user without a *Bookings* group
  (an HR officer creating an employee, an administrator creating a company)
  is not stopped by an access error, and a manager of one company cannot
  impose a schedule that silently unseats a booking of another company. A
  user who cannot read every booking the check involves gets a generic
  refusal that names none of them (resources and working schedules since
  18.0.2.2.1, types and combinations since 18.0.2.2.2).
- A booking without a start is scheduled from the calendar (*Schedule*). The
  combination is chosen for the slot picked there, then the event takes the
  booking's name and attendees, and the type's advice to the requester as its
  description (what was typed in the calendar is replaced). When no
  combination is free, the slot is refused with a validation message. A
  booking that is already scheduled cannot be given a second event: move its
  event instead (18.0.2.2.2; before, *Schedule* failed with a database error).
- A combination still used by a scheduled booking cannot be deleted; unschedule
  the booking, give it another combination, or archive the combination
  (18.0.2.2.2). The same goes for a resource of such a combination, and so for
  the employee who owns that resource: unschedule the booking or give it
  another combination first. A booking that is already over still holds them:
  a booking manager unschedules it, which deletes its calendar event
  (18.0.2.2.3).
- A resource that a scheduled booking still to come (or under way) holds
  cannot be archived either, and neither can the employee who owns it:
  archiving the employee archives the resource. Unschedule the booking or give
  it another combination first. Bookings that are already over do not hold it
  (18.0.2.2.5), and neither do archived (cancelled) bookings; an archived
  combination still does (18.0.2.2.6).
- An archived booking is cancelled and no longer holds its combination, even
  when it keeps its calendar event (some modules keep it, marked as cancelled
  and free): its slot is free again. Without such a module, the event stays in
  the calendars as it was, and a person who is a resource stays busy in their
  own calendar until it is removed. Unarchiving a booking checks its slot
  again (a module may still let booking managers through) (18.0.2.2.6).
- A combination that holds an archived resource is never free: it is no longer
  offered, automatic assignment skips it, and a booking still to come cannot be
  scheduled on it (a module may still let booking managers move a booking
  there on purpose). A booking that is over keeps its combination.
  Unarchiving the resource makes it available again
  (18.0.2.2.6).
- A resource cannot be removed from a combination without a replacement while
  a scheduled booking still to come (or under way) holds that combination: the
  slot would no longer hold the resource. Replace it, or unschedule the bookings
  or give them another combination first. Bookings that are already over do not
  hold it (18.0.2.2.5), and neither do archived (cancelled) bookings
  (18.0.2.2.6).
- Changing a combination's resources never removes a resource the user cannot
  see (one of another company, for instance): replacing the whole list
  replaces what the user sees and keeps the rest (18.0.2.2.6).
- Moving or deleting the event of a booking whose modification deadline has
  passed is refused, except for booking managers.
- When the combination was chosen by hand, the users of its resources are added
  to the event as *accepted*. When it was assigned automatically, they are left
  to answer, also when the booking is scheduled from the calendar
  (18.0.2.2.3) or when they are added later to an existing event
  (18.0.2.2.7). When several events are created in one API call, each event
  only looks at its own bookings (18.0.2.2.4). Every form that links an
  existing booking to a new event counts: `set`, `link`, a list of ids, a
  tuple or a recordset (18.0.2.2.8). A booking created together with its
  event follows the same rule: the users of its combination are accepted,
  not the person who asked for the booking (18.0.2.2.9).
- A booking is linked to one event only. An API call that creates several
  events naming the same booking (or several events under the booking's
  default value) is refused before any event is created (18.0.2.2.6).
- A booking repeated in one call (an API `write` on repeated ids) is
  synchronised with its event once (18.0.2.2.8).
- Activities of the *Booking* category open (or create) the booking. Marking
  one done with a comment appends that comment to the booking's description.
- An activity linked to a booking is due on the day the booking starts in the
  time zone of the person it is assigned to, not of the person who saves the
  booking (18.0.2.2.0). A booking at 2 p.m. in Montreal is due the next day for
  someone in Auckland. This also holds when the booking's event is moved, or its
  organizer changed, in the calendar. When that person has no time zone set, the
  time zone of the current session is used (for API calls, the one the caller
  passes). A booking without a start gives its activities a far-off due date.
  Once an activity is linked to the booking's event, Odoo assigns it to the
  event's organizer whenever the booking is saved, so its due date then follows
  the organizer's time zone.

## The requester is stored (18.0.2.1.0)

`partner_id` (the requester, who receives the booking's emails) used to be computed as
`partner_ids[:1]`. That follows the order of `res.partner` (name, then id), not the order
in which people were added: a participant whose name sorted before the person who booked
took their place, and the confirmation, reminders and token links went to them.

* The requester is now a stored field: the first participant added, kept for as long as
  they remain a participant. Adding someone changes nothing.
* If the requester is removed from the participants, or the field is emptied by hand,
  another participant takes over (`_bf_demandeur_par_defaut`, which companion modules
  override, for instance to leave additional guests out).
* Setting a requester who is not a participant adds them to the participants without
  removing anyone.
* A search on `partner_id` now finds the requester only; search `partner_ids` for every
  participant.
* Since 18.0.2.2.0, an attendee created in the same save as the booking (a new contact
  typed into the attendees) counts as added first when it is, and becomes the requester.
  Before, it had no database id yet when the requester was computed and the next attendee
  took the role.
* Since 18.0.2.2.0, an archived requester stays the requester as long as they remain an
  attendee. `partner_ids` hides archived contacts, so the requester used to be replaced at
  the next change of the attendees.
* Migration (`18.0.2.1.0`, pre-migrate): the column is filled before the ORM creates it,
  from the insertion order of the participants table, additional guests excluded when
  `bf_appointment` is installed. This order is not a guarantee (a contact merge or a
  vacuum can reorder rows): review bookings with several participants after upgrading.

## Portal

`/my/bookings` lists the bookings the signed-in user can read; `/my/bookings/<id>`
shows a read-only sheet to anyone with access (own rights or the access token).
The schedule, confirm and cancel routes perform **no action** in the core: they
lead back to the sheet. A module offering real pages (such as `bf_appointment`)
overrides them. Denied or missing bookings redirect to `/my`.

## Security

Two groups under *Bookings*: **User** (books resources) and **Manager**
(configuration and every booking; OdooBot and the administrator are members).
Portal users see the bookings they attend or follow; users also see those where
they are one of the combination's resources; types and bookings are limited to
the active company or none.

## Languages

Sources are in French, like the rest of the family. `i18n/en.po` provides the
English labels for `en_*` languages other than the source (`en_CA`, for
instance).

Limit: a user whose language is `en_US` sees French. Odoo stores the source in
the `en_US` slot and never translates code messages into `en_US`. Give English
users `en_CA` (or another `en_*` language) instead. Do not load English (US)
translations with *overwrite*: `en.po` would replace the French source, for
French users too.

## Upgrading from the former core

The module replaces the OCA `resource_booking` module, which `bf_appointment`
extended up to 18.0.2.70.x, with the same models, tables, fields and XML
identifiers. No code is taken from it: only the names that form the interface
(models, fields, methods called by the family, XML identifiers) are kept, so
existing bookings, links and discussion threads carry over unchanged.

On a database that had `resource_booking` installed, the module is **renamed in
the database** before the upgrade (`ir_module_module`, `ir_model_data` and the
related rows), outside this module; do **not** uninstall `resource_booking`
first, since its uninstall removes data the family keeps. The script is
[`tools/rename_resource_booking.sql`](tools/rename_resource_booking.sql): stop
Odoo for the database, back it up, run the script with `psql`, then upgrade
`bf_booking`, `bf_appointment` and every installed module of the family in
one run (for instance `-u bf_booking,bf_appointment,bf_appointment_poll`).
It checks the state before acting and refuses anything unexpected, and it can be
replayed safely.

The `18.0.2.0.0` migration recomputes the stored combination names and gives the `noupdate` access rules and activity
type the labels of a fresh install.

## Dependencies

`calendar`, `mail`, `portal`, `resource`, and `web_calendar_slot_duration`
(so the *Schedule* action opens the calendar with the booking's slot length).
`web_calendar_slot_duration` comes from [OCA/web](https://github.com/OCA/web)
(LGPL-3) and must be on the `addons_path`.

## Licensing (BUSL-1.1)

This module is licensed under the **Business Source License 1.1**; see
[`LICENSE`](LICENSE) for the full terms.

- **Licensor:** Les services de consultation Blue Fox, Inc.
- **Licensed Work:** `bf_booking` — Symbifox Booking Core.
- **Additional Use Grant:** you may use the Licensed Work in production for your
  own internal business operations. Providing it to third parties as a product
  or service (hosted, managed or resold) requires a separate written agreement
  with the Licensor.
- **Change Date:** 2028-12-24. On that date, the Licensed Work becomes available
  under the **LGPL-3.0-or-later**.

The manifest declares `"license": "Other proprietary"`, the closest value Odoo
accepts for a BUSL-licensed module.

Author: Les services de consultation Blue Fox, Inc. — <https://symbifox.com>
