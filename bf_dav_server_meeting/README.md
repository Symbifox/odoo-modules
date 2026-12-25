# BF Calendars for apps - Meetings

Each calendar for apps says whether its events ask for an agenda and minutes.
Personal and birthday calendars never do.

## Why

The exemption from agenda and minutes (`bf_meeting`) lived on the event and
on its tag only. A personal calendar or the birthdays calendar asked for an
agenda for each of its events, until it was ticked off by hand, one by one.

## How it works

- A box *Agenda and minutes* on each calendar for apps (form and list).
- Off: the events of the calendar are exempted from agenda and minutes, and
  stay off the meetings dashboard (the two boxes of `bf_meeting`). Events
  created there or moved there are exempted at once, whatever created them
  (Calendar app, form, phone, calendar app through CalDAV).
- Same rule as the tags of `bf_meeting`: an exemption is set, never taken
  back. An event that leaves the calendar keeps it, and switching the box on
  again asks nothing of the events already exempted.
- A calendar whose name or address says personal or birthdays, as a whole
  word (`perso`, `personnel`, `personal`, `birthday(s)`, `nameday(s)`,
  `anniversaire(s)`), is born with the box off. At installation, the box is
  switched off on the existing ones, and their events exempted. Never a
  default calendar: the meetings its owner organizes in Odoo are born there,
  and « personnel » can also mean the staff.
- The exemption leaves the events as calendar apps know them: the two boxes
  are not in the iCalendar, so their etag does not move. Moving it would have
  made the next edit from a phone fail (412) on every exempted event.

Install it where both `bf_dav_server` and `bf_meeting` are installed.

## Requirements

- Odoo 18.0 Community, `calendar`.
- `bf_dav_server` 18.0.1.7.0 or later (the calendars for apps).
- `bf_meeting` 18.0.3.82.0 or later (the agenda and minutes exemptions, and the
  two states it stores from them).

Note that `bf_dav_server` and `bf_meeting` are published under the Business
Source License 1.1, while this bridge is LGPL-3.0: the bridge does not load
without them.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.1 | 2026-12-25 | Turning the box off no longer hands the two states back to Odoo: its recomputation stamped `write_date`, every CalDAV etag of the calendars turned off |
| 18.0.1.0.0 | 2026-12-24 | Agenda and minutes per calendar; personal and birthday calendars off |

## License

LGPL-3.0
