# Calendar Nextcloud Sync

Bidirectional calendar synchronization between Odoo 18 and both Nextcloud (CalDAV, with an optional n8n webhook relay inbound) and Google Calendar (OAuth2, API v3).

## Features

- **Bidirectional sync**: Events flow Nextcloud &rarr; Odoo and Odoo &rarr; Nextcloud
- **CalDAV pull sync**: "Pull from Nextcloud" button performs a CalDAV REPORT to fetch all events directly from Nextcloud
- **Incremental sync**: RFC 6578 sync-token support — after the first full pull, the cron only fetches changes (creates/updates/deletes) since the last sync
- **Direct CalDAV push**: Odoo &rarr; Nextcloud writes go straight to CalDAV (`PUT`/`DELETE`) using the same credentials the pull already uses. The `href` and `ETag` are stored at push time, so a freshly pushed event is never mistaken for an orphan by the deletion sweep, and a delete cannot be acknowledged without having been applied. Transport is selectable through the `calendar_nextcloud_sync.push_via_caldav` system parameter: CalDAV by default, the n8n webhook as fallback.
- **Push pending events**: "Push to Nextcloud" button sends locally-created events that are still awaiting their first push
- **Inbound webhook sync**: Real-time NC &rarr; Odoo propagation via n8n webhooks on create/update/delete
- **Catch-up cron**: Configurable scheduled sync (default 15 min) as safety net for missed webhooks
- **Full resync cron**: Periodic consistency safety net (every 6 hours) clears sync tokens and re-pulls all events
- **Multi-calendar support**: Configure multiple Nextcloud calendars with independent sync settings
- **Calendar coloring**: Each Nextcloud calendar keeps the color Nextcloud gives it, through `bf_color` (since 18.0.2.20.0); the 0-11 `odoo_color` palette remains as a fallback
- **Odoo edits travel back without rewriting the resource** (18.0.2.25.0): time, title and status changed in Odoo are *retouched* in the existing `.ics` (read, replace those properties only, write back under `If-Match`), so phone alarms, `X-` properties and exceptions survive. A moved or cancelled occurrence becomes a `RECURRENCE-ID` exception, a deleted one an `EXDATE`
- **Series kept in place** (18.0.2.25.0): a series whose master `VEVENT` did not change is no longer razed and recreated on every pull (fingerprint in `x_nc_serie_sig`); its occurrences keep their ids, and with them whatever is attached to them. Exceptions (`RECURRENCE-ID`) are read
- **Privacy and tags** (18.0.2.26.0): `CLASS` and `CATEGORIES` travel both ways
- **Archived stays archived** (18.0.2.27.0): a meeting archived in Odoo is no longer recreated by the next pull while the server still holds it
- **Odoo-born events stay Odoo's** (18.0.2.29.0): the Google pull no longer re-stamps an event created in Odoo as coming from Google, so a move, a rename or a location change made in Odoo keeps reaching the organizer's Google calendar. Location and description changed in Odoo now also reach Nextcloud on events that came through a pull
- **Link to the meeting agenda** (18.0.2.30.0 for Nextcloud, 18.0.2.32.0 for Google): when `bf_meeting` is installed, the remote copy of a meeting carries a link to its agenda: the `URL` property of the Nextcloud `VEVENT`, and the last line of the Google description. Soft dependency (`hasattr`): without `bf_meeting`, nothing changes
- **No duplicate invitations** (18.0.2.24.0): Odoo's CalDAV writes carry `x-nc-scheduling: false`, so the Nextcloud scheduling plugin does not send its own invitation or cancellation on top of Odoo's
- **ETag change detection**: Skips unchanged events during pull sync to avoid unnecessary writes
- **Anti-loop protection**: `x_sync_source` field prevents infinite sync loops
- **Orphan detection**: Events deleted in Nextcloud are automatically removed from Odoo during pull sync
- **Encrypted credentials**: App passwords and webhook secrets stored with Fernet symmetric encryption; the key is read outside the database (`calendar_nextcloud_sync_fernet_key` in `odoo.conf`, or the `BF_CALENDAR_NEXTCLOUD_SYNC_FERNET_KEY` environment variable) since 18.0.2.19.3, the former in-database key still being read to decrypt
- **Instance-level defaults**: Webhook URL and secret configured once in Settings, auto-applied to new calendars
- **Attendee mapping**: Maps ICS `ATTENDEE` mailto: addresses to Odoo partners
- **Recurring events (RRULE)**: NC → Odoo: parses RRULE/EXDATE from ICS, creates Odoo `calendar.recurrence` with occurrence instances
- **VALARM sync**: Alarms travel both ways. On push they are serialised into the ICS, because a `PUT` replaces the whole object and an event pushed without its alarms loses them server-side. On pull they are parsed into `calendar.alarm`, skipping RFC 9074 snooze blocks, absolute and positive triggers, and `EMAIL` actions. Nested `VTIMEZONE` blocks are still skipped during parsing to prevent property collisions.
- **Pushed events carry their own timezone**: events go out as `DTSTART;TZID=<zone>` with the matching `VTIMEZONE`, serialised through vobject and memoised per process, so a CalDAV client shows the local hour rather than titling the entry in UTC. The zone comes from the booking when there is one (the zone the person actually chose their slot in), otherwise from the organiser, otherwise from the instance default. A `TZID` without its `VTIMEZONE` would mean a floating time (RFC 5545 &sect;3.2.19) and would move the appointment, so the UTC fallback stays wherever the `VTIMEZONE` cannot be produced.
- **Calendar owner**: Explicit `calendar_owner_id` on config ensures synced events appear in the correct user's calendar
- **Windows timezone normalization**: Maps Windows-style TZ names (e.g., "Eastern Standard Time") to IANA
- **RFC 5545 ICS parsing**: Line folding, timezone handling (TZID + pytz), all-day events (exclusive DTEND → inclusive stop_date), DURATION fallback
- **Savepoint isolation**: Each event sync is wrapped in a DB savepoint so failures (e.g., `resource_booking` validation) don't crash the cron
- **Per-config UID scoping**: Event lookups in `create_from_nextcloud` and `delete_from_nextcloud` are scoped to the calendar config, preventing ping-pong when events appear in multiple Nextcloud calendars

## Architecture

```
                         Nextcloud                               Odoo 18
                    (CalDAV Server)                          (Odoo instance)
                 +-----------------------+               +-----------------------+
                 |                       |               |                       |
  CalDAV REPORT  |  /remote.php/dav/     |<-- pull ------| Pull from Nextcloud (manual)     |
  (full pull)    |  calendars/user/cal/  |               | action_pull_from_nextcloud()     |
                 |                       |               |                       |
  sync-collection|                       |<-- incr. -----| Cron (every 15 min)               |
  (incremental)  |                       |               | _pull_incremental() + sync-token |
                 |                       |               |                       |
                 |  webhook_listeners    |--- push ----->|                       |
                 |  CalendarObject*Event |               | calendar.event        |
                 |                       |               | create_from_nextcloud |
                 |                       |               |                       |
  CalDAV PUT     |  /remote.php/dav/     |<-- push ------| calendar.caldav.backend|
  CalDAV DELETE  |  calendars/user/cal/  |               | (href + ETag stored)  |
                 +-----------------------+               +-----------------------+
                              ^                                    |
                              |          +-------------------+     |
                              +----------| n8n.example.com   |<----+
                                         | inbound relay,    |
                                         | outbound fallback |
                                         +-------------------+
```

### Sync Paths

| Direction | Mechanism | Trigger |
|-----------|-----------|---------|
| NC &rarr; Odoo (full pull) | CalDAV REPORT (calendar-query) + ICS parsing | Manual "Pull from Nextcloud" button, or cron when no sync-token |
| NC &rarr; Odoo (incremental) | sync-collection REPORT with sync-token (RFC 6578) | Cron every 15 min (when sync-token available) |
| NC &rarr; Odoo (push) | Nextcloud webhook &rarr; n8n &rarr; Odoo JSON-RPC | Automatic on NC event change |
| Odoo &rarr; NC (push) | Odoo model override &rarr; CalDAV `PUT`/`DELETE` (n8n webhook when `push_via_caldav` is off) | Automatic on Odoo event change |
| Odoo &rarr; NC (manual) | "Push to Nextcloud" button &rarr; same transport | Manual, for events pending push |

## File Structure

```
calendar_nextcloud_sync/
+-- __init__.py
+-- __manifest__.py
+-- README.md
+-- models/
|   +-- __init__.py
|   +-- nextcloud_sync_config.py    # Config model, CalDAV operations, ICS parser
|   +-- caldav_backend.py           # calendar.caldav.backend: PUT/DELETE, href + ETag
|   +-- google_calendar_backend.py  # Google Calendar backend (OAuth2, API v3)
|   +-- calendar_event.py           # calendar.event sync extensions
|   +-- res_config_settings.py      # Calendar Settings integration
|   +-- res_users.py                # Per-user sync preferences
+-- views/
|   +-- menu.xml                    # Settings > Technical menu
|   +-- calendar_event_views.xml    # Inherited form/list/search + color calendar view
|   +-- nextcloud_sync_config_views.xml  # Config form/list/search + actions
|   +-- res_config_settings_views.xml    # Calendar Settings page
+-- data/
|   +-- ir_actions_server.xml       # Automated actions for sync logging
|   +-- nextcloud_sync_cron.xml     # Catch-up cron (15 min) + full resync cron (6h)
+-- security/
|   +-- ir.model.access.csv         # ACL: read for users, full for admins
+-- migrations/
    +-- 18.0.1.1.0/
        +-- pre-migrate.py          # Column rename for encryption migration
```

## Installation

```bash
# Upgrade module
docker exec odoo odoo -d mydb -u calendar_nextcloud_sync \
    --stop-after-init --http-port=9665

# Restart
docker restart odoo
```

## Configuration

### Instance-Level Settings (Settings > Calendar)

Under **Settings > Calendar > Nextcloud Calendar Sync**:

| Setting | Description |
|---------|-------------|
| n8n Webhook URL | Default URL applied to new calendar configs |
| Webhook Secret | Default secret applied to new calendar configs (password field) |
| Enable Catch-up Sync | Toggle the cron job on/off |
| Sync Interval (minutes) | Cron frequency (default: 15 min) |
| Configure Nextcloud Calendars | Link to the calendar config list |

Set the webhook URL and secret here once — they will auto-populate when creating new calendar configurations.

### Per-Calendar Configuration

Go to **Settings > Technical > Nextcloud Calendar Sync** (or use the link in Calendar Settings):

| Field | Description | Example |
|-------|-------------|---------|
| Calendar Name | Display name | `Personal` |
| Nextcloud URL | Base URL | `https://nextcloud.example.com` |
| CalDAV Path | Calendar path | `/remote.php/dav/calendars/username/personal/` |
| Nextcloud User | Calendar owner | `username` |
| App Password | Nextcloud app password (encrypted at rest) | *(from Nextcloud > Settings > Security)* |
| Odoo Color | Color picker (0-11 palette) for events in calendar views | *(click to pick)* |
| Sync Direction | `Bidirectional`, `NC -> Odoo`, or `Odoo -> NC` | `Bidirectional` |
| Calendar Owner | Odoo user who will see synced events in their calendar | `Jane Doe` |
| Webhook URL | n8n webhook for Odoo &rarr; NC *(auto-filled from Settings)* | `https://n8n.example.com/webhook/odoo-to-nc` |
| Webhook Secret | Shared auth token *(auto-filled from Settings)* | *(auto-encrypted)* |

Then:
1. Click **Test Connection** to verify CalDAV access (PROPFIND)
2. Click **Pull from Nextcloud** to pull all events from Nextcloud

### n8n Environment Variables

| Variable | Description |
|----------|-------------|
| `NC_WEBHOOK_SECRET` | Secret for NC &rarr; Odoo webhook authentication |
| `ODOO_WEBHOOK_SECRET` | Secret for Odoo &rarr; NC webhook authentication |
| `ODOO_DB` | Odoo database name (`mydb`) |
| `ODOO_USER_ID` | Odoo API user ID |
| `ODOO_API_KEY` | Odoo API key |

### n8n Credentials

1. **Odoo API** (HTTP Header Auth): `Authorization: Bearer <api_key>`
2. **Nextcloud CalDAV** (HTTP Basic Auth): username + app password

### Nextcloud Webhook Registration

Register webhooks via OCS API for real-time push sync:

```bash
curl -X POST "https://nextcloud.example.com/ocs/v2.php/apps/webhook_listeners/api/v1/webhooks" \
  -H "OCS-APIRequest: true" \
  -H "Content-Type: application/json" \
  -u "admin:app-password" \
  -d '{
    "httpMethod": "POST",
    "uri": "https://n8n.example.com/webhook/nc-to-odoo",
    "event": "OCA\\DAV\\Events\\CalendarObjectCreatedEvent",
    "headers": {"X-Webhook-Secret": "your-secret-here"}
  }'

# Repeat for CalendarObjectUpdatedEvent and CalendarObjectDeletedEvent
```

## Models

### nextcloud.calendar.sync.config

Configuration for each Nextcloud calendar connection.

**Key Methods:**

| Method | Description |
|--------|-------------|
| `action_pull_from_nextcloud()` | Full CalDAV REPORT pull of all VEVENTs with ETag skip + orphan deletion; stores sync-token after success |
| `action_push_to_nextcloud()` | Push pending Odoo events to Nextcloud (CalDAV `PUT` by default, n8n webhook when `push_via_caldav` is off) |
| `action_force_full_sync()` | Clear sync-token and perform a full pull (manual "Force Full Resync" button) |
| `action_test_connection()` | PROPFIND to verify CalDAV endpoint is reachable |
| `action_view_events()` | Opens calendar events (colored by `odoo_color`) |
| `update_sync_status(status, msg)` | Updates last_sync fields (called by webhook handler) |
| `_cron_sync_all()` | Cron entry point (15 min): tries incremental sync if token available, falls back to full pull |
| `_cron_full_resync()` | Full resync cron (6h): clears sync tokens and re-pulls all events as consistency safety net |
| `_pull_incremental()` | RFC 6578 sync-collection REPORT with stored token; processes only changes since last sync |
| `_store_sync_token()` | PROPFIND Depth:0 to fetch and store the current sync-token |
| `_parse_sync_collection_response()` | Parse sync-collection 207 response into changed events + deleted hrefs + new token |

**Full Pull (`action_pull_from_nextcloud`) Flow:**

1. Send CalDAV REPORT (calendar-query) with `Depth: 1` to fetch all VEVENTs
2. Parse 207 Multi-Status XML: extract `<d:href>`, `<d:getetag>`, `<c:calendar-data>`
3. Parse each ICS blob: unfold lines (RFC 5545 &sect;3.1), extract UID/SUMMARY/DTSTART/DTEND/LOCATION/DESCRIPTION/ATTENDEE/RRULE/EXDATE (skips nested VALARM/VTIMEZONE)
4. **ETag skip**: if event exists in Odoo with same ETag, skip it (unchanged)
5. **Upsert**: call `calendar.event.create_from_nextcloud()` for new/changed events
6. **Orphan detection**: delete Odoo events whose UID was not in the REPORT response
7. **Store sync-token**: PROPFIND to fetch and save the token for incremental syncs
8. Return notification with counts: created / updated / deleted / unchanged / errors

**Incremental Sync (`_pull_incremental`) Flow:**

1. Send `sync-collection` REPORT with stored `sync-token` and `sync-level: 1`
2. If **412 Precondition Failed** (token expired): clear token, fall back to full pull
3. Parse 207 response: `<d:status>` with 200 = changed (has ICS data), 404 = deleted (href only)
4. Extract new `<d:sync-token>` from response root
5. **Upsert** changed events via `create_from_nextcloud()`
6. **Delete** removed events by looking up `x_caldav_href` and calling `delete_from_nextcloud()`
7. Store new sync-token for next run

**Cron (`_cron_sync_all`):**

Runs every 15 minutes (configurable in Settings). Searches for configs where:
- `active = True`
- `sync_direction` is `both` or `nc_to_odoo`
- `nextcloud_app_password_encrypted` is set

For each config:
- If `caldav_sync_token` is set &rarr; `_pull_incremental()` (lightweight, only delta)
- Otherwise &rarr; `action_pull_from_nextcloud()` (full pull, stores token for next time)

Per-config error handling so one failure doesn't block others. Each event sync is wrapped in a `cr.savepoint()` with `flush_all()` so deferred validation errors (e.g., `resource_booking._compute_state`) are caught per-event instead of crashing the entire cron.

A separate **full resync cron** runs every 6 hours, clearing sync tokens and performing a full CalDAV pull for all configs. This acts as a consistency safety net against drift.

**ICS Date Parsing:**

| Format | Example | Interpretation |
|--------|---------|---------------|
| `VALUE=DATE` | `20260214` | All-day event |
| UTC (Z suffix) | `20260214T100000Z` | UTC datetime |
| `TZID=...` | `TZID=America/Montreal:20260214T100000` | Localized, converted to UTC via pytz |
| `DURATION` | `PT1H30M` | Fallback if no DTEND |

### calendar.event (Inherited)

**Added Fields:**

| Field | Type | Description |
|-------|------|-------------|
| `x_caldav_etag` | Char | ETag from Nextcloud for change detection |
| `x_sync_source` | Selection | `odoo` or `nextcloud` (origin marker) |
| `x_caldav_href` | Char | Full CalDAV URL of event in Nextcloud |
| `x_nc_calendar_id` | Many2one | Link to sync configuration |
| `x_last_sync` | Datetime | Last synchronization timestamp |
| `x_nc_uid` | Char | ICS UID (unique identifier in Nextcloud) |
| `color` | Integer | Color index (0-11), set from config's `odoo_color` during sync |

**API Methods (called via JSON-RPC):**

| Method | Args | Description |
|--------|------|-------------|
| `create_from_nextcloud(data, config_id)` | `{uid, summary, start, end, allday, location, description, etag, href, attendees, rrule, exdates, event_tz}` | Upsert event from Nextcloud (handles both single and recurring events) |
| `delete_from_nextcloud(nc_uid, config_id)` | NC UID string | Delete event removed from NC (handles recurrence + all instances) |
| `update_etag_from_nextcloud(event_id, etag, href)` | Odoo ID + new ETag | Update ETag after successful NC PUT |

**Sync Context Flags** (suppresses side-effects during sync):

```python
{
    "no_mail_to_attendees": True,   # No Odoo email invitations
    "skip_nc_sync": True,           # Don't trigger outbound webhook
    "mail_create_nolog": True,      # No mail log entries
    "tracking_disable": True,       # No field tracking messages
    "dont_notify": True,            # Suppress all notifications
}
```

**Model Overrides:**

- `create()`: Sets `x_sync_source='odoo'`, generates UUID, triggers Odoo &rarr; NC webhook
- `write()`: Triggers webhook on sync-relevant field changes (name, start, stop, etc.)
- `unlink()`: Triggers webhook before deletion to capture event data

### res.config.settings (Inherited)

Adds fields to **Settings > Calendar**:

| Field | Storage | Description |
|-------|---------|-------------|
| `nc_sync_webhook_url` | `ir.config_parameter` | Default webhook URL for new configs |
| `nc_sync_webhook_secret` | `ir.config_parameter` | Default webhook secret for new configs |
| `nc_sync_cron_enabled` | Cron `active` field | Toggle catch-up cron on/off |
| `nc_sync_cron_interval` | Cron `interval_number` field | Minutes between catch-up syncs (default: 1) |

## Calendar Coloring

Odoo's calendar view uses an integer palette (0-11), not hex colors. Each sync config has an `odoo_color` field with a color picker widget. When events are synced from Nextcloud, they inherit the config's color.

The "View Events" button on a config opens a dedicated calendar view that groups events by this `color` field, so events from different Nextcloud calendars appear in distinct colors.

The main Odoo Calendar app is not affected — it continues using its standard partner-based coloring.

## Security

| Model | Group | Read | Write | Create | Delete |
|-------|-------|------|-------|--------|--------|
| `nextcloud.calendar.sync.config` | Internal User | Yes | No | No | No |
| `nextcloud.calendar.sync.config` | System (Admin) | Yes | Yes | Yes | Yes |

- App passwords encrypted at rest with Fernet (key in `ir.config_parameter`)
- Webhook secrets encrypted with the same mechanism
- Instance-level webhook settings stored in `ir.config_parameter` (admin-only access)
- Nextcloud sync fields on calendar.event visible only with Developer Mode (`base.group_no_one`)
- All communications over HTTPS

## Anti-Loop Protection

```
Odoo create/write/unlink
    |
    +-- x_sync_source == 'nextcloud'?  --> SKIP (came from NC)
    +-- context has skip_nc_sync?      --> SKIP (internal operation)
    +-- sync_direction == 'nc_to_odoo'? --> SKIP (config says no outbound)
    |
    +-- Otherwise: trigger n8n webhook --> NC CalDAV PUT
```

The same logic applies in reverse: events arriving from Nextcloud are created with `x_sync_source='nextcloud'` and `skip_nc_sync=True`, preventing them from bouncing back.

**What actually breaks the loop is the context, not the stamp** (18.0.2.29.0). Every write made by a pull carries `skip_nc_sync`/`skip_google_sync`, so a pull can never trigger a push. The `x_sync_source` guard only stops pushes made *by a person*, which is why the Google pull no longer re-stamps an event that was born in Odoo (`x_sync_source == 'odoo'`): it used to, and from then on a move, a rename or a location change made in Odoo never reached the organizer's Google calendar. A missing (empty) sync source is still stamped `google`: nothing says such an event was born in Odoo, and pushing it back would send Google its own data.

Pushing an Odoo-side change to Google patches only the properties Odoo wrote. The attendee list is sent **only when Odoo wrote its own attendees**, merged with the guests Google holds that Odoo cannot represent (an address with no contact record): Odoo's list can be shorter than Google's, so a plain reschedule would otherwise un-invite, in Google, someone Odoo does not know about. Every write to Google is made with `sendUpdates="none"`: Google itself sends no invitation or update email.

## Link to the meeting agenda

With `bf_meeting` installed, the remote copy of a meeting carries a link to its agenda (an internal Odoo link, which needs an Odoo login to open):

- **Nextcloud** (18.0.2.30.0): the `URL` property of the `VEVENT` (RFC 5545 &sect;3.8.4.6). The gate is the **owner** of the Nextcloud calendar: this copy lands in one person's calendar, and every CalDAV write from Odoo carries `x-nc-scheduling: false`, so Nextcloud re-emits it to nobody. The property is removed when Odoo has no link left to state. Linking an agenda writes no field on `calendar.event`, so `bf_meeting` calls `_bf_nc_pousser_url()` when an agenda is linked, unlinked, archived or cancelled.
- **Google** (18.0.2.32.0): Google has no equivalent of `URL`, so the link goes on the **last line of the description** ("Ordre du jour : &hellip;", or "Agenda : &hellip;" when the calendar owner reads English). A Google event shows up in the calendar of every guest who uses Google, so the gate is stricter, and it is read on **Google's own copy** before every write: the target is the owner's primary calendar, the owner is the organizer, and every guest is the owner, a room or the address of an internal Odoo account. Otherwise the line is removed. The pull strips the line before comparing with Odoo, in plain text and in the HTML that Google Calendar's web editor stores, so it never comes back into the Odoo description. When an agenda is linked, unlinked or cancelled, only the `description` is patched, and nothing is sent when the line is already right. Recurring occurrences are left out; a Google failure never blocks saving an agenda.

Known residual risks of the Google line: a guest added in Google itself gets Google's own invitation, with the current description, before the next pull removes the line; a primary calendar shared with outsiders is not detected.

## Automated Actions

Three `base.automation` records (in `data/ir_actions_server.xml`) log sync events:

| Action | Trigger | Filter |
|--------|---------|--------|
| Calendar Event Created | `on_create` | `x_nc_calendar_id != False AND x_sync_source != 'nextcloud' AND recurrency = False` |
| Calendar Event Updated | `on_write` | Same + monitored fields: name, start, stop, allday, location, description, privacy, show_as |
| Calendar Event Deleted | `on_unlink` | Same (runs before deletion) |

## Recurring Events (RRULE)

Since v18.0.1.16.0, **Nextcloud → Odoo** sync fully supports recurring events:

- **RRULE parsing**: `FREQ=WEEKLY;BYDAY=MO,WE;INTERVAL=2`, `FREQ=YEARLY`, etc.
- **Odoo recurrence pipeline**: Sets `recurrency=True` + `rrule` on creation, which triggers Odoo's `calendar.recurrence` to generate up to 720 occurrence instances
- **EXDATE support**: Deleted occurrences (ICS `EXDATE`) are removed from Odoo after instance generation
- **Timezone handling**: `TZID` from `DTSTART` is mapped to `event_tz` for correct DST transitions; Windows timezone names (e.g., "Eastern Standard Time") are normalized to IANA
- **Instance post-processing**: Generated instances inherit `x_nc_calendar_id`, `x_sync_source`, `color`, and `partner_ids` from the base event (since `copy=False` fields are not auto-copied by `_apply_recurrence`)
- **Recreate only when the series changed**: When the master `VEVENT` of a recurring event changes in Nextcloud (rule, time, title, attendees…), the recurrence and its instances are recreated. When only its `EXDATE`s or exceptions change, they are applied in place (since 18.0.2.25.0)
- **VALARM filtering**: The ICS parser skips nested `BEGIN:VALARM` blocks to prevent alarm properties (e.g., `SUMMARY:Alarm notification`) from overwriting the actual event summary
- **Outbound changes to occurrences**: an occurrence moved, cancelled or deleted in Odoo is sent as a `RECURRENCE-ID` exception or an `EXDATE` (since 18.0.2.25.0). Rewriting a whole series from Odoo is not pushed: the series is marked to be recreated from Nextcloud at the next pull

### Calendar Owner

Each sync config has a `calendar_owner_id` field (Many2one to `res.users`). During sync, this user's partner is added to `partner_ids` on all events, ensuring they appear in the user's Odoo calendar view. This is critical because the cron runs as OdooBot — without explicit owner resolution, events would only be visible to OdooBot.

Falls back to matching `nextcloud_user` against Odoo login if `calendar_owner_id` is not set, then to `self.env.user` as last resort.

## Limitations

1. **Recurring events (outbound)**: a series rewritten as a whole in Odoo is not pushed; single occurrences are (exception or `EXDATE`)
2. **RANGE=THISANDFUTURE**: an exception that moves "this and the following" occurrences is ignored (Odoo cannot represent it), and logged
3. **Attendee creation**: If an attendee email doesn't exist in `res.partner`, it's skipped (not auto-created). When several contact records share one address, the pull keeps the one already invited to that event, else the oldest one (and logs a warning): it never picks by display order, which used to change the attendee list from one pass to the next on its own. The address is matched literally (`%` and `_` are escaped)
4. **Nextcloud webhook latency**: Default 5 minutes (requires dedicated Nextcloud worker to reduce)
5. **Single Odoo calendar**: Odoo has no concept of named calendars; `x_nc_calendar_id` is the closest grouping
6. **Color palette**: without `bf_color`'s resolved colors, Odoo's own palette has 12 colors (0-11)

## Troubleshooting

| Issue | Check |
|-------|-------|
| "Pull from Nextcloud" not visible | App password must be configured (encrypted field not empty) |
| Sync direction error | Config must be `Bidirectional` or `NC -> Odoo` for pull sync |
| Connection test fails | URL reachable? CalDAV path correct? App password (not main password)? |
| Events duplicated | Check `x_nc_uid` uniqueness; ensure no duplicate configs for same calendar |
| Attendees not mapped | Verify emails exist in `res.partner`; check case sensitivity |
| Sync shows 0 events | Verify CalDAV path points to a calendar (not the user root) |
| Encryption errors | `cryptography` library installed? Check `ir.config_parameter` for encryption key |
| Push sync not working | With CalDAV push (the default): same checks as the connection test, plus write rights on the calendar. With the webhook fallback: n8n running? Webhook secrets match? Check n8n execution logs |
| Pushed event shows the wrong hour | The `VTIMEZONE` could not be produced, so the event fell back to UTC. Check that the booking, the organiser or the instance carries a resolvable timezone |
| Cron not running | Check Settings > Calendar > catch-up toggle is enabled |
| Webhook defaults not applied | Set URL/secret in Settings > Calendar before creating new configs |
| Events all same color | Set `Odoo Color` on each sync config via the color picker |

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.2.33.0 | 2026-12-18 | The pull keeps the **organizer**. Until now neither pull read it: `user_id` stayed whoever ran the import (OdooBot for the cron), so a client's invitation accepted in the calendar looked like one of our own meetings. The address the remote gives (`ORGANIZER` of the `.ics`, `organizer` from Google) is kept in `x_sync_organizer`. An internal user with that address (email or login, **archived users included**: our own pushes write OdooBot's address as `ORGANIZER`) becomes `user_id` when active; an outside organizer goes into `x_imip_organizer` (soft link to `bf_email_management`), as `bf_dav_server` does for an invitation accepted in a calendar app, and the event is then a received invitation for `bf_calendar_invite`'s guards. Google's `organizer.self` means the calendar owner, whatever the address (`x_sync_organizer` keeps the address Google gave, so a check that compares it with the organizer's own address stays on the safe side). An address no internal user carries (an alias unknown to Odoo) reads as outside: the safe side, nothing is sent to its guests. A `.ics` without `ORGANIZER` changes nothing, a series recreated from one keeps its organizer, and a marker the pull did not set (an invitation accepted in a calendar app) is never cleared by it. An event born from an emailed invitation (`x_imip_uid`) keeps the organizer that path recorded. Every occurrence of a series carries it (a series left unchanged gets it in place), and an event skipped for an unchanged ETag gets it from the full pull's catch-up, like `CLASS`. |
| 18.0.2.32.0 | 2026-11-27 | The Google copy of a meeting carries the link to its agenda too, on the **last line of the description** (Google's API has no equivalent of the `URL` property). The gate is **every guest is internal**, checked again on **Google's own copy** before every write (full push, targeted patch, and the pull, which recomputes a line it reads back): Odoo only holds the guests that have a contact record, so a client invited straight from Google would otherwise be invisible to the gate. The line is written only when the calendar is the owner's primary one, the owner is the organizer, and every guest is the owner, a room or an internal Odoo account; otherwise it is removed. The pull strips the line wherever it sits, in plain text (CRLF, trailing newline, text added after it) and in Google Calendar's HTML, so it can never slip into the Odoo description and from there, ungated, into invitations and the Nextcloud copy. Linking, unlinking or cancelling an agenda patches only the `description`, read against what Google holds, and sends nothing when the line is already right. Recurring occurrences are left out; a Google failure never blocks saving an agenda. All writes use `sendUpdates="none"` |
| 18.0.2.30.0 | 2026-11-04 | The Nextcloud copy of a meeting carries the link to its agenda (the `VEVENT`'s `URL` property, RFC 5545 &sect;3.8.4.6), so a colleague who looks at the meeting in their own calendar can open the agenda from there. Linking an agenda writes **no field** on `calendar.event` (the link lives on `meeting.agenda.calendar_event_id`), so `bf_meeting` now calls `_bf_nc_pousser_url()` when an agenda is linked, unlinked, archived or cancelled; an event born in Odoo is pushed in full, a copy that came from Nextcloud is patched property by property, and the property is **removed** when Odoo has no link left to state, like `CLASS` or `LOCATION`. The gate is the **owner** of the Nextcloud calendar (every CalDAV write from Odoo carries `x-nc-scheduling: false`, so Nextcloud re-emits it to nobody); without a config, the strict "every attendee is internal" gate applies. The link to `bf_meeting` is soft (`hasattr`) in both directions |
| 18.0.2.29.0 | 2026-11-02 | The Google pull no longer takes over events that were born in Odoo. It stamped `x_sync_source='google'` on **every** event it read back, and since `write` does not push an event marked `google`, a move, a rename or a location change made in Odoo stopped reaching the organizer's Google calendar after the first pull. An event born in Odoo now keeps its source; what changes in Google is still imported; an empty source is still stamped `google`. Attendees are matched **after** the event is found, so one rule serves both pulls (`_bf_commandes_participants`): additive when Odoo owns the attendees (booking-backed events), replacement everywhere else, and an address carried by several contact records no longer decides on its own (the one already invited, else the oldest). Email matching escapes `%` and `_`, which `=ilike` read as wildcards. A push to Google sends the attendee list only when Odoo wrote its own attendees, merged with the guests Google holds that Odoo cannot represent; removing the last guest in Odoo now reaches Google. The "one meeting shared by two Google accounts" guard (Google gives the organizer's copy and each domain guest's copy the same id) applies only when the other config is **active** and belongs to **another** account. Without a global default calendar, a new event is routed to the organizer's own `primary` Google calendar, and only when the authorized Google account is one of the organizer's own addresses (a service account may have authorized someone else's calendar). OAuth scopes are a method (`res.users._google_oauth_scopes`) that another module can extend. The Google pull no longer rewrites description and location with the echo of Odoo's own push. Retouches carry `LOCATION` (with the video-call link as a fallback) and `DESCRIPTION` (plain text; the HTML twin `X-ALT-DESC` and `X-APPLE-STRUCTURED-LOCATION` are removed with them, and `ALTREP` no longer follows a rewritten value): a location or a description changed in Odoo now reaches Nextcloud on an event that came through a pull. Test classes that were still `at_install` run `post_install` |
| 18.0.2.28.1 | 2026-11-08 | The Google OAuth client secret never travels back to the browser: Settings shows a mask when a secret is stored, and saving the mask (or blanks) changes nothing. The Settings form is built by `onchange`, so the field's `compute` never ran on display and the field looked empty while a secret was in place |
| 18.0.2.28.0 | 2026-10-27 | A new event is no longer routed to someone else's calendar when the default calendar is archived. With the default config archived or deleted, the organizer fallback picked the organizer's first active config, whatever it was: in production, personal events went to a config mirroring another organization's Nextcloud. Now an archived or deleted default routes nothing, exactly like a default of 0; the organizer fallback applies only when the organizer owns exactly one active config (several, none of them the default: no routing); archiving or deleting the default config sets the default to none and says so on the config, and Settings no longer shows an archived default. An archived config now receives no push at all (create, update, delete, series retouches; Nextcloud and Google): events already attached to it kept syncing there after it was archived. An event with no sync calendar is no longer stamped with a sync source and a UID. An explicit sync calendar on the event is still honoured, and one given by the context (the *Events* screen of a config) now wins over the routing and is stamped like an explicit one (it used to be filled after the stamping, without a UID, and its push failed); the *Push to Nextcloud* button refuses an archived config. **Limits:** archiving cuts a config off, so an event deleted or changed in Odoo while its config is archived is not deleted or changed remotely, even after the config is restored (the pull may then bring a deleted one back). The trash (`bf_calendar_trash`) and held slots (`bf_calendar_hold`) call Google directly and do not check that the config is active yet; their Nextcloud side goes through this module and is cut off. |
| 18.0.2.27.0 | 2026-10-17 | A meeting archived in Odoo is no longer recreated by the pull while Nextcloud still holds it: the lookup by UID only searched active records, so an archived meeting looked unknown and came back new, active and busy. It stays archived; its address and ETag are kept up to date. Two hooks for `bf_calendar_trash`: `_bf_nc_retirer_exclues` (a date excluded in Nextcloud on an unchanged series) and `_bf_nc_archivee_revient` (a meeting deleted in Nextcloud, then restored there). Without that module nothing changes |
| 18.0.2.26.0 | 2026-10-15 | `CLASS` and `CATEGORIES` both ways. Privacy is read on import (a meeting made private in Nextcloud came back without it); `CONFIDENTIAL` maps to `private` unless Odoo already had `confidential`. Making private in Odoo a meeting that came from Nextcloud is retouched there as `CLASS`. Calendar tags travel as `CATEGORIES`, created on import when missing. Neither enters the series fingerprint: applied in place, without recreating the series |
| 18.0.2.25.0 | 2026-10-11 | Odoo edits reach Nextcloud. An event that had been through the pull was never pushed again, and an occurrence never was. Time, title and status are now retouched in the resource under `If-Match`, never rewritten from Odoo's fields; a moved or cancelled occurrence becomes a `RECURRENCE-ID` exception, a deleted one an `EXDATE`, and the occurrence's original time is kept (`x_nc_recurrence_id`). On pull, a series' exceptions are read, and an unchanged series is no longer razed and recreated. **Security:** a resource address outside the configuration's collection is refused: `x_caldav_href` is writable by internal users, and an address on another host received the configuration's app password |
| 18.0.2.24.1 | 2026-10-11 | "My profile" opens for non-administrators (Google token computed in sudo, the profile's Google fields in `SELF_READABLE_FIELDS`, aliases in `SELF_WRITEABLE_FIELDS`). An alias that is another user's login or email is refused. Readable Google fields are restricted to internal users; tokens, state and PKCE verifier stay administrator-only |
| 18.0.2.24.0 | 2026-10-05 | Odoo's CalDAV `PUT` and `DELETE` carry `x-nc-scheduling: false`: the Nextcloud scheduling plugin no longer sends its own invitation a second after Odoo's, nor a cancellation when Odoo's cancellation notice is unticked. The attendee list still travels in the `VEVENT` |
| 18.0.2.20.0 to 18.0.2.23.0 | 2026-10-02 | Calendar colors through `bf_color` (new dependency): a Nextcloud calendar keeps the color Nextcloud gives it instead of the closest of Odoo's twelve, with a color rule per calendar, and the attendee calendar follows the resolved color |
| 18.0.2.19.3 | 2026-09-28 | The Fernet key is read outside the database (`odoo.conf` or environment variable); the former key stored in a system parameter is still read to decrypt, with a warning to move it |
| 18.0.2.19.2 | 2026-09-27 | The Google push writes the sync status on the configuration with elevated rights, like the Nextcloud push: an ordinary user only reads the configuration, so the status write used to fail and surface an access error on save |
| 18.0.2.19.1 | 2026-09-27 | **Security.** The Nextcloud app password and webhook secret (and their encrypted columns) are restricted to administrators: any internal user could read them in clear through the ORM; the sync engine reads them through dedicated helpers. The Google OAuth callback now requires a single-use, 10-minute state bound to the user who started the flow (and to the browser session when there is one): a colleague could otherwise send their own consent URL to a victim and receive the victim's tokens. Only the user or an administrator can disconnect a user's Google Calendar |
| 18.0.2.19.0 | 2026-09-21 | A change pulled from another calendar is no longer silent by construction. The pull writes under `no_mail_to_attendees` / `tracking_disable` / `dont_notify`, which was complete silence while the remote server was the one writing to guests; the pull (Nextcloud and Google alike) now also sets the `bf_remote_change` context key, so `bf_calendar_invite` (6.0.0+) can announce a meeting moved in Thunderbird, on a phone or in the web calendar — only when that module's `auto_change_notice` parameter is armed. Soft link: a tenant without `bf_calendar_invite` ignores the key. New read-only probe `bf_ecarts_non_rapatries()` on a Nextcloud sync config: a bounded CalDAV `REPORT` asking only for `etag` and last-modified, which lists what the server holds that Odoo never pulled (missing event, or ETag moved since). It answers the question an Odoo-side check cannot — *did a change happen without Odoo learning of it* — and returns `mesure = False` with the reason when it could not look, so "nothing found" is never confused with "nothing checked" |
| 18.0.2.18.0 | 2026-09-21 | The VEVENT pushed over CalDAV carries a `SEQUENCE` (RFC 5545 §3.8.7.4), taken from `bf_ics_sequence` when `bf_calendar_invite` is installed. Two revisions of the same meeting previously reached the server with neither declaring itself newer, so a client receiving them out of order could not tell which to keep. Without that module nothing is written, rather than a `SEQUENCE:0` that would make a revised meeting pass for the original |
| 18.0.2.17.0 | 2026-09-11 | One `X-` property threw away **every** `VTIMEZONE` of an `.ics`. `dateutil.tz.tzical` raises on any unknown property, and Nextcloud writes `X-TZINFO` in each of its blocks (Google writes `X-LIC-LOCATION`) although RFC 5545 §3.8.8.2 explicitly allows them; the empty table then fell back to reading local wall time as UTC — the same hours-off shift as the Windows timezone names, through another door. Blocks are now sanitised before parsing (RFC 5545 §3.1 unfolding, `X-` properties and lines without `:` dropped), and if batch parsing still fails each `VTIMEZONE` is parsed on its own, so one damaged block no longer takes the valid ones with it. The warning names the offending `TZID` |
| 18.0.2.16.0 | 2026-09-11 | A quoted `ETag` could hold a whole calendar in **full-pull** mode indefinitely. A CalDAV server returns its ETag quoted (RFC 9110 §8.8.3), which is the form any caller reading the `ETag` response header passes back; the pull path parsed `<d:getetag>` and stripped those quotes. Two spellings of the same ETag could therefore never compare equal: the event missed the unchanged-event skip on **every** pass, was rewritten for nothing, and when that rewrite hit a constraint the savepoint rolled the ETag back with it — a loop that never unwound. The ETag is now normalised at **both** ends, at write time and at comparison time, which also heals ETags already stored in their quoted form without a migration. Second and costlier defect: `_store_sync_token()` was only called when the status was `success` or `partial`, so a single permanent error meant no token at all, and a **full** pull every fifteen minutes instead of a delta. The token is now stored in every case — each error being contained by its own savepoint, the token describes a state actually reached — while the status stays `error` so the user-facing notice does not lie |
| 18.0.2.15.0 | 2026-09-05 | The round trip no longer loses the attendees of a booking. Events backed by a `resource.booking` are pushed **without** attendees on purpose, so the Nextcloud scheduling plugin does not send a second iMIP invitation competing with the branded confirmation — but the pull wrote `partner_ids = [(6, 0, …)]`, a replacement built from what the Nextcloud copy carries, that is the calendar owner alone. Every re-ingestion therefore reduced the event to its organiser. Ingestion is now **additive** for those events (Odoo is their source), and the `_bf_odoo_owns_attendees` predicate is the same at both ends so the two halves cannot drift apart again |
| 18.0.2.14.0 | 2026-09-01 | Windows timezone names for Australia, New Zealand and Fiji. A name absent from the map did not fail loudly: resolution returned nothing and the `.ics` parser then read local wall time as UTC, landing an Outlook or Calendly invitation whole hours off |
| 18.0.2.13.0 | 2026-09-01 | Carries the VEVENT `STATUS` both ways. The field itself lives in `bf_calendar_invite`; the link is soft (`in self._fields`), so a tenant without that module is unaffected — the case a "works on my machine" implementation forgets |
| 18.0.2.12.0 | 2026-08-22 | Pushed events carry their own timezone: `DTSTART;TZID=<zone>` with the matching `VTIMEZONE` (vobject, memoised per process) instead of `DTSTART:…Z`. Zone resolution: booking, then organiser, then instance default; UTC fallback wherever the `VTIMEZONE` cannot be produced. Soft link to the scheduling module (`hasattr`, no import) |
| 18.0.2.11.0 | 2026-08-19 | Direct CalDAV push: new `calendar.caldav.backend` doing `PUT`/`DELETE` with the pull credentials, storing `href` and `ETag` at push time. VALARM serialised on push and parsed on pull into `calendar.alarm` (skipping RFC 9074 snooze blocks, absolute and positive triggers, `EMAIL` actions). The deletion sweep now requires `x_caldav_href`, so an event never seen on the server goes to the push-retry path, not the delete path. Google backend: flattened Html description, video-call link as `LOCATION` fallback. Transport selectable via `calendar_nextcloud_sync.push_via_caldav` |
| 18.0.2.8.1 | 2026-08-11 | Security: reflected XSS on the Google OAuth callback. The `?error=` query parameter was interpolated into the HTML error page unescaped, on an `auth="public"` route served from the Odoo origin. Both parts are escaped now and the page carries a `default-src 'none'` CSP |
| 18.0.2.8.0 | 2026-07-25 | Robust event matching and pull quarantine: match against archived events so a hand-removed duplicate is updated in place instead of recreated, fall back to matching the uid across configs before creating, quarantine an event after 3 consecutive upsert failures (stored in `ir.config_parameter`, so no schema migration) |
| 18.0.2.7.0 | 2026-07-06 | Latest 2.x line: Google Calendar backend (OAuth2, API v3) alongside Nextcloud, per-config backend selection, self-alias attendee stripping, organizer-based calendar routing (new events route to the sync calendar owned by the organizer, falling back to the instance default), shared timezone normalization via `bf_timezone` |
| 18.0.1.23.0 | 2026-03-16 | Fix cron crash (savepoint isolation for resource_booking ValidationError), fix all-day events spanning 2 days (RFC 5545 exclusive DTEND), fix cron vs button inconsistency (scope UID search per calendar config), add full resync cron (6h safety net), fix cron intervals (15 min catch-up, 6h full resync) |
| 18.0.1.18.0 | 2026-02-15 | Fix VALARM property collision: skip nested ICS components (VALARM, VTIMEZONE) during parsing |
| 18.0.1.17.0 | 2026-02-15 | Add `calendar_owner_id` field for explicit calendar owner resolution (fixes invisible events for shared calendars) |
| 18.0.1.16.0 | 2026-02-15 | RRULE recurring event support (NC→Odoo): RRULE/EXDATE parsing, `calendar.recurrence` creation, instance post-processing, Windows TZ mapping |
| 18.0.1.15.0 | 2026-02-14 | Incremental sync via RFC 6578 sync-token; cron reduced to 1 min; "Force Full Resync" button |
| 18.0.1.8.0 | 2026-02-14 | "Push to Nextcloud" button; renamed buttons (Pull/Push); respects sync direction for button visibility |
| 18.0.1.7.0 | 2026-02-14 | Fix: calendar assignment triggers outbound sync + UUID generation; color auto-repair during pull sync |
| 18.0.1.6.0 | 2026-02-14 | Instance-level webhook defaults in Calendar Settings (auto-fill new configs) |
| 18.0.1.5.0 | 2026-02-14 | Calendar Settings integration (cron toggle, interval, config link) |
| 18.0.1.4.0 | 2026-02-14 | Catch-up cron job (15 min default), `_cron_sync_all()` method |
| 18.0.1.3.0 | 2026-02-14 | Calendar coloring: `odoo_color` on config, `color` on events, dedicated calendar view |
| 18.0.1.2.0 | 2026-02-14 | CalDAV REPORT pull sync ("Pull from Nextcloud" button), ICS parser, ETag skip, orphan detection |
| 18.0.1.1.0 | 2026-02-13 | Fernet encryption for app passwords and webhook secrets |
| 18.0.1.0.0 | 2026-02-13 | Initial release: bidirectional sync via n8n webhooks |

## License

LGPL-3.0
