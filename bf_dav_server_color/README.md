# BF Calendars for apps - Colors

One color per calendar for apps: the color a calendar has in Thunderbird,
Apple Calendar or DAVx5 is the color of its events in Odoo's Calendar app and
of its line in the *Calendars* section.

## Why

A calendar for apps carried two colors that did not talk to each other: the
hex sent to calendar apps, and Odoo's palette index (0-11), set by hand. A
calendar created from an app kept the index at 0, so its events kept the
color of the default calendar (green in apps, blue in Odoo).
In the grid, the events that came from Nextcloud were still painted with the
color of their old Nextcloud calendar, even after moving to another one.

## How it works

- The hex is the only color to set. Odoo's index follows it (nearest palette
  color), and the events of the calendar take that index, as before. An index
  chosen alone (Odoo's palette) moves the hex to that color: the last one
  written wins. `#RRGGBBAA` from Apple Calendar and DAVx5 is read without its
  alpha; the value the app sent is kept.
- A `bf_color` rule, *Events by calendar (apps)* (sequence 90), paints each
  event with its calendar's exact hex. Held slots (5) and work blocks (6)
  keep their own color. The rule on the old Nextcloud calendar (100) comes
  after it and no longer wins.
- The *Calendars* section paints each calendar with the same hex.
- At installation, the index of every calendar is aligned on its hex, and
  its events repainted. The hex is never changed.
- The calendar form shows one color.

Install it where both `bf_dav_server` and `bf_color` are installed.

## Requirements

- Odoo 18.0 Community, `calendar`.
- `bf_dav_server` 18.0.1.8.0 or later (the Calendars section paints a calendar
  with the hex this bridge gives it).
- `bf_color` 18.0.1.1.2 or later (the color rules).

Note that `bf_dav_server` is published under the Business Source License 1.1,
while this bridge is LGPL-3.0: the bridge does not load without it.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-12-24 | One color per calendar: index from the hex, rule by calendar, panel in hex |

## License

LGPL-3.0
