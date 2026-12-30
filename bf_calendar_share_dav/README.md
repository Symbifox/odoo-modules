# BF Calendar Sharing - Odoo calendars

Adds your Odoo calendars (the ones Thunderbird, Apple Calendar and DAVx5
see, from `bf_dav_server`) to the *Calendars shown* checkboxes of a calendar
sharing link (`bf_calendar_share`). Each calendar has a *Shown in calendar
links* box: ticked by default, untick it for a calendar that does not make
you busy, such as birthdays. A new calendar with the box ticked joins the
links that show only ticked calendars by itself.

An event without a calendar lives in its organiser's default calendar, as in
`bf_dav_server`. On installation, every link keeps showing what it showed: a
link that showed meetings in no calendar gets all of its owner's Odoo
calendars, archived ones included; a link that did not gets none of them; a
link that shows every calendar gets the ones shown by default, which only
matters if its owner later restricts it.

## Requirements

- `bf_calendar_share` (LGPL-3) and `bf_dav_server`, which is published under
  the Business Source License 1.1: this bridge is LGPL-3, but it does not load
  without that module.

Installed automatically with both modules on a new database; on an existing
database, install it explicitly.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-12-29 | First version |

## License

LGPL-3.0
