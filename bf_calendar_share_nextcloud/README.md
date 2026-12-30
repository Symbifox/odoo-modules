# BF Calendar Sharing - Nextcloud calendars

Adds the Nextcloud and Google calendars that are still synchronised to the
*Calendars shown* checkboxes of a calendar sharing link (`bf_calendar_share`),
for example the work calendar and not the personal one. An archived
configuration no longer decides anything: its events are judged by the next
calendar family (their Odoo calendar, with `bf_calendar_share_dav`). A Nextcloud calendar can
be ticked by default for new links (*Shown by default in calendar links* on its
configuration). Installed automatically with both modules.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.1.0 | 2026-12-29 | One calendar family among others in `bf_calendar_share` 1.3.0. An empty list no longer means "all": *Only the ticked calendars* says it. Migration keeps what each link showed |
| 18.0.1.0.0 | 2026-10-14 | Link scope by Nextcloud calendar |

## License

LGPL-3.0
