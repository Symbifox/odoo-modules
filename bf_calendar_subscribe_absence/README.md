# BF Calendar Subscriptions - Out of office

Bridge between `bf_calendar_subscribe` and `bf_email_management`. It installs by
itself when both are present.

## Why

`bf_email_management` can turn on your out-of-office replies from the calendar: an
event whose title matches the absence pattern (by default *vacances*, *congé*,
*absence*, *férié*, *sabbatique*, *out of office* or *OOO*) becomes an absence
period for its duration. It already ignores the occurrences of an Odoo recurrence,
because an annual holiday would otherwise arm the responder every year.

A subscribed calendar (`bf_calendar_subscribe`) does not arrive as an Odoo
recurrence: its repeated events are expanded into separate events. Without this
module, each public holiday of a subscribed holiday calendar would look like a
single event and turn on the responder.

## What it does

- An occurrence of a repeated event from a subscribed calendar arms nothing, the
  same way an occurrence of an Odoo recurrence arms nothing.
- A single event from a subscribed calendar (for example "Out of office" in your
  Outlook calendar) still arms the responder, with the usual rules of
  `bf_email_management` (declined invitations, duration ceiling).

There is nothing to configure.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-10-15 | Repeated events of a subscribed calendar no longer turn on the out-of-office replies |

## License

LGPL-3.0
