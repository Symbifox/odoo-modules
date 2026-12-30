# BF Calendar Sharing - Subscribed calendars

Adds your subscribed outside calendars (`bf_calendar_subscribe`: a client's
Google or Outlook calendar, another Symbifox) to the *Calendars shown*
checkboxes of a calendar sharing link (`bf_calendar_share`). A consultant
working for several organisations subscribes to each of their calendars and
sends one *Availability only* link that brings them together. A subscription
marked *Shown in calendar links* joins the links that show only ticked
calendars by itself. Imported busy times keep their `X-SYMBIFOX-IMPORTED`
mark, so two Symbifox that subscribe to each other do not loop.

Installed automatically with both modules on a new database; on an existing
database, install it explicitly.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-12-29 | First version |

## License

LGPL-3.0
