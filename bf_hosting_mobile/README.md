# Hosting on mobile (`bf_hosting_mobile`)

Serves the state of the hosted fleet to the **Symbifox Mobile** app, which turns
it into a red banner across all its screens and a persistent notification.

## What it is, and what it is not

**Two routes, read-only.** Nothing here restarts, acknowledges or changes
anything. A banner offering an action button on a phone is the best way to
restart a stack at the wrong moment; the desktop is two clicks away when
someone really has to step in.

**It is not a second alert channel.** `hosting.ntfy` already publishes incidents
to an ntfy topic. This module answers a different question: *what should this
person's app show, right now*. Hence periodic polling rather than a push per
device, which would need one more subscriber registry for the same information.

## Contract

| Route | Auth | Returns |
|---|---|---|
| `GET /bf_hosting/mobile/v1/ping` | public | `{ok, module, api, version}` |
| `GET /bf_hosting/mobile/v1/alerts` | device bearer token | `{ok, enabled, severity, count, summary, alerts[]}` |

`severity` is `down` as soon as a service is down; `warning` for a lasting
slowness, a full disk, a late backup or an overdue maintenance; `none`
otherwise.

Kinds (`kind`, and the `kinds=` parameter of `/alerts`; absent means all):
`down`, `slow`, `storage`, `backup`, `maintenance`.

## Behaviour worth knowing

* **The device token is recognised without depending on the module that issued
  it.** The two halves of the app (`bf_sms_archive`, `bf_email_management`) are
  independent by design, and `hosting_management` must depend on neither. The
  controller tries the token-carrying models that are installed, in order. A
  token whose user is archived or a portal user is refused.
* **`enabled: false` is not an error.** Without the group
  `hosting_management.group_hosting_user`, the answer is a 200 with an empty
  list, and the app stops polling. A 403 would make it retry and log on every
  cycle.
* **Backup staleness is recomputed here**, from `latest_snapshot_date`, and never
  read from `hosting.backup.repository.is_stale`: that field is a *stored*
  compute that only depends on the last snapshot date, so a repository that goes
  stale because *time* passes never sees it move. The threshold is the shared
  `hosting.backup_stale_hours` parameter.
* **A service that was never probed is not "up".** It has no data, and the
  banner keeps it out of the red until it has been measured.
* **`degraded` is not slowness.** In `hosting_management`, it means an HTTP
  status ≥ 400 outside the accepted codes; a slow answer stays `up`.
* **An outage waits for two readings in a row.** `down` (HTTP error, cut-off or
  timeout) only shows when the last `hosting.health_alert_min_consecutive`
  readings (2 by default) are all off "up", the same rule as ntfy and email. On
  a real fleet most episodes lasted a single reading.
* **Real slowness waits for five slow readings in a row.** `slow` (orange): the
  last 5 readings are all "up" and slower than
  `hosting.response_time_threshold_ms`. `since_ms` is the oldest of those 5.
* **ntfy's silences apply to the phone too.** During the maintenance window
  (`hosting.maintenance_window_*`) and for a service under a deployment silence
  (`health_silence_until`), `down` and `slow` stay quiet. Disks, backups and
  maintenance remain.
* **`count` is the real total; `alerts` is capped at 25.** Counting the list
  would make a fleet with forty alerts read "25".
* **No `sudo()` in the collection.** `hosting.service` record rules apply, so the
  banner cannot disclose another company's fleet.

## Requirements

`hosting_management`. The device tokens come from `bf_sms_archive` or
`bf_email_management`, whichever is installed.

## Tests

```
odoo -d <db> --test-enable --test-tags /bf_hosting_mobile --stop-after-init
```

## Languages

The few user-facing strings (alert labels) are French in the source.

## Licence

LGPL-3, see `LICENSE`.
