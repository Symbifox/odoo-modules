# Link activities to existing calendar events (`bf_activity_calendar_link`)

Attach an **existing** calendar event to a scheduled activity, instead of letting
Odoo create a second one.

## Why

Odoo's "Meeting" activity type creates a fresh `calendar.event` when you schedule
it. But the meeting often already exists — it came from a booking page, from a
CalDAV sync, from an invitation someone else sent. Scheduling the activity then
produces a duplicate: two entries in the calendar, two reminders, and no link
between the activity and the meeting that will actually happen.

This module lets the activity point at the event that already exists.

## What it provides

- A `calendar_event_id` field on `mail.activity`, with a picker limited to events
  the user can see.
- Marking the activity done closes it against the linked event rather than
  against a phantom one.
- The link is optional: an activity with no event behaves exactly as before.

## Deadline on the assignee's day (v18.0.1.3.0)

An activity linked to an event is due on the day the event starts **in the
assignee's time zone**. Odoo uses the time zone of whoever creates or moves the
event: a 2 p.m. session in Montréal used to be due the day before for an
assignee in Tokyo, where it is already the next day. The rule applies when
the event is created and when it is moved. When the organiser changes, only the
activities that followed the event's day are realigned: a deadline set by hand
(« prepare the agenda » three days before) stays where it is. The scheduling
wizard fills in the assignee's day instead of the date the activity type
proposes, and recomputes it when the assignee or the type changes, as long as
the date was not chosen by hand. The « Schedule an activity » button proposes
the day of the signed-in user. All-day events and users without a time zone
keep Odoo's rule.

Known limits: at creation, a deadline set on purpose that happens to fall on the
event's day in the writer's time zone cannot be told apart from the one Odoo
computes, and it is realigned. Activities of a booking (`bf_booking`) still
follow the booking's own rule. Nothing realigns activities created before
18.0.1.3.0: they follow the new rule the next time their event moves.

## Requirements

Odoo 18 Community, `calendar`, and `calendar_nextcloud_sync` (published in this
repository) for the sync-aware behaviour.

## Languages (v18.0.1.2.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English.

## License

LGPL-3.
