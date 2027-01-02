# Hosting Management for Odoo 18

A comprehensive Odoo 18 module for managing hosting services, including version tracking, health monitoring, storage alerts, maintenance automation, and client billing integration.

## Features

### Service Management
- **Complete Service Lifecycle**: Track services from draft to active, suspended, expired, or cancelled states
- **Multi-Environment Support**: Manage production, staging, development, and testing environments with visual indicators
- **Client Association**: Link services to partners with smart buttons for quick access to service counts and alerts
- **Tagging System**: Organize services with customizable color-coded tags
- **Contract Integration**: Link services to the OCA Contract module for automated invoicing (through the `hosting_management_contract` bridge, which installs itself with `contract`)
- **Server Assignment**: Associate services with physical or virtual servers for infrastructure tracking

### Software Catalog
- **Centralized Software Registry**: Maintain a catalog of all software you host (Odoo, Nextcloud, Vaultwarden, etc.)
- **Version Tracking**: Track installed versions across all services
- **Support Status**: Mark versions as supported, deprecated, or end-of-life
- **Maintenance Templates**: Define default maintenance tasks per software type

### Automatic Version Checking
- **GitHub Releases**: Automatically check for new versions from GitHub release pages
- **Docker Hub**: Check for new image tags from Docker Hub repositories
- **GitLab Releases**: Support for self-hosted GitLab instances
- **Configurable Regex**: Custom version extraction patterns for non-standard tag formats
- **Scheduled Checks**: Automatic daily version checks via cron job

### Docker Container Version Detection
- **Remote SSH Checking**: Connect to Docker hosts via SSH to inspect running containers
- **Automatic Version Sync**: Extract image versions from running containers and update service records
- **Multi-Host Support**: Configure different Docker hosts for each service

### Health Monitoring
- **HTTP Health Checks**: Periodic health checks for all services with URLs configured
- **Accepted HTTP Codes**: Per-service configurable list of HTTP status codes (e.g. 404) treated as "up" instead of "degraded" — useful for services like Shlink that return 404 on their root URL
- **Rapid Retry Confirmation**: On failure, immediately retries within 10 seconds (configurable count, default 3 checks) to filter transient glitches before alerting
- **One transaction per service**: each result is committed on its own and replayed if a concurrent write on the service record collides with it, so a deployment touching one record no longer discards the whole pass
- **Response Time Tracking**: Monitor response times and detect slow services
- **Status Tracking**: Online, degraded, offline, timed out, **unknown** (a reading is too old to mean anything) and **no reading** (nothing has ever measured this service), with visual indicators
- **30-Day Uptime Calculation**: Automatic uptime percentage based on health check history. A service that nothing has ever measured shows **no** percentage rather than 100 %: an uptime of 100 % on an unprobed service reads as good news when it means "no data", which is worse than no figure at all
- **Email Alerts**: Configurable email notifications for service outages and recoveries
- **Push Notifications (ntfy)**: Instant push notifications via self-hosted ntfy server when services go down or recover
- **Maintenance Window**: Suppress alerts (email and push) during scheduled maintenance periods (configurable start/end times and timezone)

### What the Monitoring Measures (18.0.2.68.0)

Monitoring used to answer "is it up?" with a single HTTP request, and a service with no URL
simply had no answer — which the dashboard counted as up. A service is now described by
**how** it is watched and by **whether** anything has measured it:

- `health_kind` chooses the probe: **HTTP request**, **Docker container state**, **container
  agent freshness**, and two semantic probes (softphone push wake-up, appointment change
  notice). A service with nothing to query over HTTP is no longer a blind spot by default;
- `health_coverage` says what is actually known: **Probed**, **No reading**, or **Not
  applicable** — the last one only with a written reason, because an exemption without one is
  how a real gap closes itself by mistake;
- `last_health_status` gains **Unknown** (the reading is too old to mean anything) and **No
  reading** (nothing has measured this service yet). The dashboard counts services without a
  probe instead of diluting them into a percentage.

**The container agent.** A container with no published port and no network in common with
Odoo cannot be reached from Odoo, and giving Odoo a Docker socket would turn any Odoo flaw
into root on the host. So the host speaks and Odoo listens: a timed agent posts the state of
its containers to `/api/hosting/agent/containers/public`, guarded by its own token
(`hosting.agent_api_token`), and a cron judges the deposit. Odoo never runs a command and
never reaches out to the host.

The route writes nothing but five fields, and only on service records that already asked for
this probe (`health_kind = docker`, active, not exempt): it creates no service, archives
none, and writes no health reading. Every value in the payload is constrained — the container
name must match a pattern, the health must be one of a closed list, `running` must be a real
boolean, the restart count is clamped and the detail truncated. The answer names only what
the caller itself sent.

Two things worth knowing before you deploy it:

- **the token is required.** Until `hosting.agent_api_token` is set to something other than
  `CHANGE_ME`, the route answers `503` and refuses the deposit;
- **one token writes for the whole host.** The agent reports every container it sees, so the
  deposit is matched across all companies. That is the intent — the operator of a host is one
  party — but it means the token is as sensitive as the host itself.

A **canary** cries once when the agent stops talking, rather than once per service: the
freshness of the deposit is itself a probe (`container agent freshness`).

### Push Priority Per Service (18.0.2.68.3)

`health_ntfy_priority` sets how loudly a service's outage pushes: **By environment** (the
default), **Urgent**, **High**, **Normal**, **Silent**, or **No push (email only)**. And
`Ntfy.send()` now takes a topic, so a client service going down and a daily version report no
longer have to arrive in the same place — which forced a choice between missing the first and
enduring the second.

### Addressing the Assignee (18.0.2.68.4)

Activities and notices are written in the assignee's own language, in their own environment.
The fallback used to be "the assignee, or else the current user", which could land on an
account nobody reads: an archived account, a portal account, or a service account. It now
walks to a live internal account, and the default owner of a service is no longer left to
chance — the public provisioning route runs as the superuser, and services created through it
had the superuser as their owner.

### What a Reading Says (18.0.2.68.5)

The verdict of a container probe now quotes the **detail the agent deposited**, and quotes
it first. A push alert truncates the message at eighty characters, and that is the alert
read on a phone: a figure placed after the sentence never arrived, so the operator learned
that something needed looking at and never what. An agent that reports a queue length, a
backlog or a stuck job now has that figure reach the alert itself.

For the same reason, the liveness-only green no longer asserts that "nothing is known about
what it serves". The image declares no probe of its own, so the reading is whatever the
agent said, and it is now quoted rather than dismissed.

### Published Image Freshness (18.0.2.69.0)

A publishing chain (a timer that rebuilds and republishes container or system images) can
stay frozen for weeks without anything saying so: `systemctl show` reports `Result=success`
for an unloaded unit, and `is-enabled` reports `enabled` for a stopped timer. The new
`health_kind` **Published image freshness** (`oci_image`) therefore does not ask the chain
how it is doing. It reads the **artefact** the chain produces: the build date each image
declares about itself in its registry.

- `oci_image_refs`: one image reference per line (`ghcr.io/owner/name:latest`). Only
  `ghcr.io` is read, public packages only, with an anonymous pull token: the check fetches
  the tag's manifest and its few-kilobyte configuration blob, and **never pulls an image**.
  A line starting with `#` is skipped, which is how an image is set aside without losing the
  note of why. A digest reference (`@sha256:…`) is refused: a pinned image says nothing about
  what the chain publishes today.
- `oci_max_age_days` (default 10): past this age the chain counts as broken and the service
  goes **offline**, naming the late images and their age. Left empty, the check refuses to
  conclude rather than invent a limit.
- `oci_detail` shows one line per image (build date in UTC, age, revision label), and
  `oci_last_attempt_at`, `oci_last_read_at` and `oci_last_built_at` show when the registry was
  last tried, last fully read, and how old the oldest image was at that read.

Silence is never green, and it does not last. No image to measure, no age limit, a registry
never read, a list read halfway and a registry that stays unreadable all end in **degraded**
or **unknown**, never **online**. An unreadable registry falls back on the last complete
reading: if the oldest build known is already past the limit the service is offline, and
if the registry has not been fully read for six hours the service is degraded. A build date
in the future is reported as such rather than read as fresh.

The check runs at most **once an hour** (the health cron beats every minute; in between, the
last real measurement is repeated), retries a failing reference itself, and is exempt from
the cron's rapid retry. The **Check now** button always measures. The reported response time
is that of the slowest read, not their sum, so the "slow service" email compares like with
like. Outbound traffic: HTTPS to `ghcr.io` (image blobs are served through its redirect to
`pkg-containers.githubusercontent.com`), a few requests per image per hour.

**A probe that raises no longer kills the health pass.** Any unexpected error inside one
probe (database errors excepted, since they abort the transaction) turns that service into
**unknown**, with the error as its finding, and the pass goes on to the next service. Before, one failing probe left every service of the pass without a
reading, minute after minute.

### Counting Readings, Not Checks (18.0.2.69.2)

A probe that reads the container agent's deposit (**Docker container state**, **container
agent freshness**) does not measure anything itself: it re-reads the agent's last reading,
which arrives every five minutes while the health cron judges every minute. The anti-flapping
rule ("N non-green checks in a row") could therefore be satisfied by one sick reading re-read
three times, and send an offline alert for a container that was healthy at the next reading.
Each health check now records which agent reading it was judged on (`agent_report_at`), and
for Docker container state probes the rule counts **distinct readings** in the non-green
streak. The agent freshness canary, which has no reading of its own, and HTTP probes, which
do measure, keep counting checks.

An alert made only of services that are running but **degraded** is now titled "ALERT: N
hosting service(s) degraded" instead of "offline"; a single real outage in the list keeps the
strong title. The error column of the alert email shows 160 characters instead of 50, so a
finding is no longer cut before the part that says what to look at.

### Storage Monitoring
- **Quota Tracking**: Set storage quotas and monitor usage for each service
- **Storage Alerts**: Automatic alerts when usage exceeds configurable thresholds
- **Visual Progress Bars**: See storage usage at a glance in list and form views

### Dashboard
- **KPI Overview**: At-a-glance view of expiring services, updates available, storage alerts, and health issues
- **Domain Overview**: Track total domains, expiring domains, SSL expiring, and domains without auto-renewal
- **Maintenance Tasks Section**: View overdue, due this week, and due this month maintenance at a glance
- **Color-Coded Cards**: Visual indicators that highlight issues needing attention (red for critical, orange for warning, blue for info)
- **Quick Actions**: One-click access to filtered lists of services or tasks needing attention
- **Refresh All**: Button to run all checks (health, versions, Docker) and update all computed fields

### Dashboard opening speed and kept figures (18.0.2.71.9)

Opening the dashboard runs no probe: it only reads. On a large fleet probed
every minute, the per-service uptime (24 h, 7 days, 30 days) used to re-read every
raw check of the last 30 days at each opening: millions of rows, and a long wait.

- **Hourly roll-up** (`hosting.health.hourly`): a cron (every 10 minutes) counts,
  per service and per hour, the checks that enter the uptime (neither excluded from
  statistics nor of unknown state). The dashboard adds up the complete hours and
  reads raw checks only for what the roll-up does not cover: the partial hour at
  the start of each window, and everything after the last rolled-up hour (the
  current hour, checks dated in the future). The figures are the same as before,
  to the check: a window still starts at "now minus 24 hours", not on a round hour.
  A check created, edited or deleted in an hour already rolled up recomputes that
  hour at once; the purge of old checks removes their hours from the roll-up; the
  cron also recomputes the last 3 hours at each run, for probes committed late.
- **Kept figures**: when the dashboard opens, it shows your last computation if it
  is younger than the "Kept dashboard figures" setting (15 minutes by default),
  with its time and a "kept" badge. **Reload** always recomputes, and so does the
  dashboard after Refresh all, Health or Versions. A kept computation belongs to
  one user, in one language and for one set of companies; 0 minutes turns it off.
  Other callers of `get_dashboard_data` (XML-RPC tools) get fresh figures unless
  they pass `use_kept=True`.

### Client Email Templates
- **Branded Communications**: 5 sleek, client-facing email templates with corporate branding
- **Generic Template**: Multipurpose template for any client communication via `ctx.message_body`
- **Monthly Report**: Service summary with KPI grid (services count, uptime, backups, updates) and next maintenance callout
- **Maintenance Notice**: Notification with structured details (date, duration, affected services, impact)
- **Intervention Report**: Post-intervention summary (work done, duration, result, recommendations)
- **Welcome / Onboarding**: Welcome message with the activated services list, contact info, and a call-to-action button
- **Shared mail layout**: the templates carry only their content; the header (company logo), colours and footer come from the shared layout of `bf_onboarding_base`, which `bluefox_branding` replaces with its own. The digest sent by the scheduled job is still built in code with its own wrapper

### Scheduled Digests
- **Email Summaries**: Configurable email digests with service status summaries
- **Flexible Scheduling**: Daily, weekly, or monthly delivery options
- **Customizable Content**: Choose which alerts to include (expiring, updates, storage, health, maintenance)
- **Multiple Recipients**: Send to any number of users

### Tenant Provisioning Reporting
- **External Provisioning Integration**: Receive verbose output and structured metadata from host-side tenant creation scripts (`create_nextcloud_tenant.sh`, `create_odoo_client.sh`) via REST API
- **Auto-Upsert Service Records**: Endpoint creates or updates `hosting.service` records, resolves software/server by code/hostname, and auto-creates a `res.partner` company stub when missing
- **Verbose Log as Attachment**: Full stdout/stderr (with secrets redacted) is attached to the service chatter as a downloadable `.log` file
- **Audit Trail**: Every provisioning event creates an immutable `hosting.audit.log` entry with severity scaled by exit status

### Backup Reporting
- **External Backup Integration**: Receive backup reports from external scripts via REST API
- **Detailed Logging**: Track each backup run with service-level details, file checksums, and verification status
- **Email Notifications**: Automatic email reports with corporate styling when backups complete
- **Status Overview**: Visual indicators for success, partial success, and failed backups
- **File Verification Tracking**: Track SHA256 checksums and verification status for each backup file

### Partial Backups Are Not Successes (18.0.2.69.3)

One backup line can cover several sub-targets (one service, several databases). A
`partial` line that still produced a snapshot used to count as a **success**, and a run made
of such lines was shown as "warning", titled "all backups succeeded (with warnings)", with no
push alert: a run where several databases had no backup at all read as green. A partial line
now counts as a warning and never as a success, and any run that holds one is **partial**:
the email subject reads `[PARTIAL]`, the banner says that data is missing, and the ntfy alert
fires. `failed` stays reserved for a run where nothing at all was saved. Since 18.0.2.69.4
the push alert names each partial service with the first line of its error, as it already
did for failed ones. The `warning` state is no longer produced; it stays in the selection and
the email template for runs already in the database.

### Backup Coverage (18.0.2.66.0)

Three screens used to answer the same question with silence: a service with no linked repository showed an empty date and "Stale: no", which reads exactly like a service backed up an hour ago. Coverage now states what was decided and what was observed, and keeps the two apart.

- **A written expectation per service** (`backup_expectation`): backed up by the in-house pipeline, backed up by the software vendor, nothing worth keeping, or rebuilt from an image. Anything other than the pipeline needs a reason, and the reason is tracked.
- **A status crossed from both** (`backup_status`, not stored): backed up, stale, no backup seen, out of scope, or undecided. It is computed on read because staleness depends on the clock, and a stored status would still say "backed up" long after the backups had stopped.
- **Evidence by container, not by naming convention**: every `hosting.backup.snapshot` carries the name of the Docker container that produced it, and so does the service. A container shared by several services resolves to nothing rather than to one of them, because a wrong link reads as a backup that does not exist. Once a service has evidence of its own, that evidence alone decides; a repository's date only answers for services that cannot be resolved.
- **Destinations the registry did not know are recorded**, instead of being dropped with a log line nobody reads. They arrive flagged "to acknowledge", cover no service until someone acknowledges them, and are counted on the dashboard. The payload is authenticated but not trusted: every value is validated, and discovery is capped per payload and in total.
- **One threshold, in one place**: `hosting.backup_stale_hours`, 27 hours by default. The list filters and the badges both read it, so a number copied into a domain cannot disagree with what the screen shows.
- **A dashboard tile that counts services**, not repositories: expected, backed up, stale, missing, out of scope, undecided, and the destinations waiting to be acknowledged. Each figure opens the list it stands for.

### Backing Up On Demand (18.0.2.67.0)

A hosting manager can ask for a backup of one service from its form, without Odoo running anything.

🔴 **Odoo runs nothing and hands over no command.** It writes a request that carries a service and the name of its container. An agent scheduled on the host comes for it over a token route and decides *by itself*, from a hard-coded table, which backup script to run. The reason is plain: those scripts read every container's password, dump every database, touch the reverse proxy's private keys and write to object storage, while no Odoo container can see the Docker socket. A webhook on the host would turn any flaw in Odoo into a command on that machine.

- **A request is a dated fact**, not a form: `hosting.backup.request` records who asked, when, which agent took it, what it reported, and the backup run it produced. Its service, its author and its date cannot be rewritten.
- **What refuses a request**, and each refusal says why: anything outside the hosting manager group (the check is in `create`, not only on the button, because a hidden button is still callable over RPC); a service the in-house pipeline does not back up; a service with no container or no server recorded; a request already under way for the same service; and a cooldown since the last one.
- **A request nobody comes for expires**, and one an agent took but never reported is closed as failed. Without both, an agent restarted the next day would run yesterday's request, and a service could stay blocked behind a request nobody is playing.
- **The agent yields to the nightly chain.** A shared lock means the nightly pass has priority, and the agent starts nothing during a configurable night window.
- **A backup asked for by hand does not steal the daily report's slot**, which keeps only the most recent run per company and host.
- **Its routes use their own token** (`hosting.backup_request_token`), separate from the one that receives backup reports: the first drives a state machine, the second carries telemetry.

Settings: `hosting.backup_request_cooldown_minutes` (30), `hosting.backup_request_expiry_minutes` (60), `hosting.backup_request_stuck_minutes` (120).

### Maintenance Templates

Templates allow you to define standard maintenance tasks that are automatically applied when services are activated.

#### Template Types
- **Software-Specific Templates**: Define maintenance tasks specific to each software type (e.g., Nextcloud app updates, Odoo database maintenance)
- **Default Template**: Fallback tasks applied to all services regardless of software (e.g., backup verification, SSL checks)

#### Pre-Populated Templates
The module includes ready-to-use templates for common software:

| Software | Tasks Included |
|----------|----------------|
| **Nextcloud** | Backup setup, admin warnings check (biweekly), app updates (biweekly), DB optimization (monthly), storage cleanup (quarterly) |
| **Vaultwarden** | Backup setup, container updates (monthly), security log review (monthly) |
| **Odoo** | Backup setup, DB maintenance (weekly), module updates (monthly), security audit (quarterly), performance review (quarterly) |
| **CryptPad** | Backup setup, container updates (biweekly), storage cleanup (monthly) |
| **OnlyOffice** | Container updates (monthly), log cleanup (monthly) |
| **PrivateBin** | Container updates (monthly), storage cleanup (quarterly) |
| **Grist** | Backup setup, container updates (monthly) |
| **Default** | Backup setup (1 day after activation), SSL check (monthly), backup verification (monthly) |

#### Template Task Frequencies
- **Once (On Activation)**: One-time setup tasks with optional activity creation
- **Weekly**: Every 7 days
- **Biweekly**: Every 14 days
- **Monthly**: Every 30 days
- **Quarterly**: Every 3 months
- **Biannually**: Every 6 months
- **Yearly**: Every 12 months

#### Auto-Apply on Activation
When a service is activated:
1. The system finds applicable templates (software-specific + default)
2. Creates maintenance schedules for recurring tasks
3. Creates activities for one-time setup tasks
4. Posts a summary to the service chatter

### Preventive Maintenance Schedules
- **Maintenance Task Tracking**: Schedule recurring maintenance tasks for each service
- **Multiple Maintenance Types**: Security patching, database optimization, backup verification, backup setup, log cleanup, container updates, SSL renewal, storage cleanup, performance review, app updates, admin panel checks, security audits, and custom tasks
- **Flexible Frequencies**: Weekly, biweekly, monthly, quarterly, biannually, or yearly schedules
- **Automatic Due Date Calculation**: Next due date computed from last performed date and frequency
- **Overdue Detection**: Visual indicators and filters for overdue maintenance tasks
- **Assignment Tracking**: Assign maintenance tasks to specific users
- **Service Integration**: View and manage maintenance schedules directly from service forms
- **Digest Integration**: Include overdue and upcoming maintenance in email digests
- **Multiple Views**: List, kanban, and calendar views for maintenance schedules

### Announced Maintenance Windows (18.0.2.63.1)
- **One record per announced interruption**: subject, start, end, server, the services affected and the expected impact, under Hosting > Maintenance > Maintenance windows
- **Services filled from the server**: choosing a server lists every active service on it; the list can then be edited by hand, and choosing the server again replaces it
- **Draft, Announced, Cancelled**: only announced windows are read by client-facing surfaces, and a window cannot be announced without at least one service
- **Phase computed from the clock**: upcoming, in progress or done
- **Per-client notice context**: `_hosting_notice_context(partner)` gives a notice template the window's date in the client's language and time zone (the end time alone when the window starts and ends on the same local day, the full end date otherwise), its duration, the expected impact, and only that client's own services
- **Client resolution that does not trust a stored value**: the client of a contact is found by Odoo's rule (company, or contact without a parent) rather than by the stored `commercial_partner_id`, which older records can hold empty: otherwise two clients with an empty value would see each other's services
- **Subject and impact are shared text**: every client a window touches reads them, so they must never name a client (the field help says so); services, by contrast, are filtered per client
- **Access**: hosting users read windows, hosting managers create and edit them; the "Clients affected" list is restricted to managers
- The daily alert-suppression window (Settings > Maintenance Window, below) is a separate mechanism and does not read these records

### Merging Contacts (18.0.2.63.2)
Odoo's contact merge rewrites every foreign key to the merged record in SQL, hosting services included, and moves the merged record's own contacts under the destination: merging a record into a client would put its services in that client's maintenance notices and on its status page. Outside the Hosting Manager group, administrators included, the merge is refused:
- when a record that would disappear, or one of its contacts at any depth, carries a hosting service, whatever its state or archiving;
- when the record that stays carries services and would change client: Odoo gives it a source's parent when it has none, and makes it a company when a source is one;
- when it would make the destination a contact of one of its own archived contacts, a parent loop that Odoo's own check misses.

The wizard's "merge everything automatically" button is refused too when a subsidiary carries hosting services, since it turns every subsidiary into a plain contact of its parent company in raw SQL. Keeping the record that carries the services as the destination is usually enough; the refusal says so.

### Hosting Recipients (18.0.2.64.0)
Each client company keeps a list of **hosting recipients** (`hosting_recipient_ids`, on the company form, Hosting group only): the people who receive its maintenance notices and who, with a portal account, see its status page when `bf_hosting_status` is installed. A recipient is the company itself or one of its own contacts, by Odoo's rule; a contact later moved under another company stops receiving anything, even while its line is still in the list.

`_hosting_destinataires()` returns the people to write to: the active entries of that list that have an email, otherwise the old rule (the company's email, else its first contact with one). It never invents an address and may return nothing.

The maintenance notice template shows a "your status page" paragraph only when its context carries `status_url`, which `bf_hosting_status` sets for a published page and a named recipient. Migration 18.0.2.64.0 reloads the template's French translation from the catalogue, so the French notice gets the paragraph too; the other templates and their in-database edits are left alone.

Without the Hosting User group, nobody changes the email of a named recipient (that would hand over their notices, and their portal account through a password reset; the portal invitation wizard goes through the same check), and the contact merge refuses to make a named recipient disappear. The notice's date is written in the recipient's language, like the rest of the template (18.0.2.65.0).

The field carries `groups=` on the model and on the view node, so an internal user without the Hosting group still opens contact forms. Odoo 18 does not check a field's `groups=` at creation: `create` refuses a list from a user without the group. The field is `copy=False`, so duplicating a contact or a user works without the group, and a copied company does not inherit another company's recipients.

### Activity Integration
- **Automatic Activity Creation**: Maintenance schedules automatically create Odoo activities
- **Activity Inbox**: Tasks appear in the clock icon (activity inbox) for easy tracking
- **Detailed Activity Notes**: Activities include formatted details with service name, client, type, frequency, and instructions
- **Auto-Recreation**: When a task is marked done, a new activity is created for the next due date
- **Activity Feedback**: Completed activities are marked with completion date

### Expiration Management
- **Automatic Tracking**: Days until expiration calculated and displayed
- **Activity Creation**: Automatic activities created for services expiring within configurable days
- **Auto-Expire**: Optional automatic state change when services expire
- **Visual Warnings**: List and kanban views highlight expiring services

### Domain Name Management
- **Dedicated Domain Model**: Track domain names independently from services (one domain can serve many services)
- **Registrar & DNS Tracking**: Record registrar, DNS provider, registration and expiration dates
- **SSL Certificate Tracking**: Monitor SSL type (Let's Encrypt, commercial, self-signed), issuer, and expiry dates
- **Renewal Reminders**: Automatic activities created for domains and SSL certificates approaching expiration
- **Configurable Thresholds**: Set warning days for domain expiration (default: 60) and SSL expiration (default: 30) in Settings
- **Auto-Expire**: Domains past their expiration date are automatically marked as expired
- **Cost Tracking**: Track annual renewal costs per domain
- **Service Association**: Link domains to services via Many2one relation; stat button shows linked services
- **Dashboard Integration**: Domains section with total, expiring, SSL expiring, and no-auto-renew counts

### Client Portal Integration
- **Smart Buttons on Partners**: See hosting service counts and alerts directly on partner forms
- **Filtered Views**: Quick access to expiring, update-needed, and storage-alert services per client

## Installation

### Requirements
- Odoo 18.0
- Python packages: `requests` (for health checks and version API calls)
- SSH access configured for Docker version checking (optional)

### Dependencies
- `base`
- `mail`
- `contacts`
- `project`
- `account`
- `project_knowledge_matrix`
- `bluefox_branding`
- `bf_color`

The link from a service to the contract that bills it (field, button, export column) is in the
`hosting_management_contract` bridge since 18.0.2.68.10. It installs itself with the OCA
`contract` module. When upgrading from an earlier version, install it in the same command:
`-u hosting_management -i hosting_management_contract`.

### Installation Steps

1. Clone or copy the module to your Odoo addons directory:
   ```bash
   cp -r hosting_management /path/to/odoo/addons/
   ```

2. Update the addons list:
   ```bash
   ./odoo-bin -c odoo.conf -u base --stop-after-init
   ```

3. Install via Odoo Apps menu or command line:
   ```bash
   ./odoo-bin -c odoo.conf -i hosting_management --stop-after-init
   ```

## Configuration

### Settings UI

The module provides a dedicated settings page accessible via **Hosting > Configuration > Settings**. This is the recommended way to configure the module.

#### Health Check Alerts
| Setting | Default | Description |
|---------|---------|-------------|
| Alert Email | (empty) | Email address for health alert notifications |
| Response Time Threshold | 5000 ms | Response time threshold for slow service warnings |
| Alert Threshold | 3 | Number of rapid-retry checks (within ~10s) that must all fail before a down alert is sent |
| Kept dashboard figures | 15 min | When the dashboard opens, show your last computation if younger than this, instead of recomputing. 0 = always recompute |
| Expiration Warning Days | 90 | Days before expiration to create warning activities |

#### Push Notifications (ntfy)
| Setting | Default | Description |
|---------|---------|-------------|
| Server URL | (empty) | URL of the ntfy server (e.g., `http://push-ntfy:80` for internal Docker, or `https://ntfy.example.com`) |
| Token | (empty) | Bearer token for publishing to the ntfy server |
| Topic | `hosting-alerts` | ntfy topic name for hosting alerts |

When configured, push notifications are sent alongside email alerts:
- **Service down/timeout/degraded**: Urgent priority with rotating light icon (only after rapid-retry confirmation)
- **Service recovered**: Default priority with checkmark icon (only if a down alert was previously sent)
- Slow service warnings do not trigger push notifications (to reduce noise)
- Push notifications are suppressed during the maintenance window, same as emails

#### Maintenance Window
| Setting | Default | Description |
|---------|---------|-------------|
| Enable Maintenance Window | Yes | Toggle to enable/disable alert suppression |
| Start Time | 1:30 AM | Start of daily maintenance window |
| End Time | 2:30 AM | End of daily maintenance window |
| Timezone | America/Toronto | Timezone for the maintenance window schedule |

During the maintenance window:
- Health checks continue to run and data is recorded
- Alert emails (down, recovered, slow) are suppressed
- Suppressed events are logged for audit purposes

### System Parameters (Alternative)

These can also be configured in Settings > Technical > Parameters > System Parameters:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `hosting.expiration_warning_days` | 90 | Days before expiration to create warning activities |
| `hosting.health_alert_email` | (empty) | Email address for health alert notifications |
| `hosting.response_time_threshold_ms` | 5000 | Response time threshold for slow service warnings |
| `hosting.dashboard_keep_minutes` | 15 | Minutes a dashboard computation is kept and shown again when the dashboard opens (0 = never) |
| `hosting.maintenance_window_enabled` | True | Enable/disable maintenance window |
| `hosting.maintenance_start_hour` | 1.5 | Start hour in decimal (1.5 = 1:30 AM) |
| `hosting.maintenance_end_hour` | 2.5 | End hour in decimal (2.5 = 2:30 AM) |
| `hosting.maintenance_timezone` | America/Toronto | Timezone for maintenance window |
| `hosting.ntfy_url` | (empty) | ntfy server URL for push notifications |
| `hosting.ntfy_token` | (empty) | Bearer token for ntfy publishing |
| `hosting.ntfy_topic` | (empty) | ntfy topic name for alerts |
| `hosting.health_alert_threshold` | 3 | Number of consecutive failed checks (within ~10s) required before firing a down alert |
| `hosting.backup_api_token` | (change me) | API token for backup report webhook authentication |
| `hosting.domain_expiration_warning_days` | 60 | Days before domain expiration to create warning activities |
| `hosting.ssl_expiration_warning_days` | 30 | Days before SSL expiration to create warning activities |

### Security Groups

- **Hosting User**: Can view and manage their own assigned services
- **Hosting Manager**: Full access to all hosting management features, including templates

### Docker Version Checking Setup

For automatic Docker container version detection:

1. Ensure SSH access is configured to Docker hosts (key-based authentication recommended)
2. On each service, fill in:
   - **Docker Host**: The hostname or IP (e.g., `server1.example.com`)
   - **Container Name**: The container name (e.g., `nextcloud-client1`)
3. The "Refresh All" button on the dashboard will check all configured containers

## Usage

### Adding a New Software

1. Go to Hosting > Software > Software Catalog
2. Create a new software entry with:
   - Name and short code
   - Version check method (GitHub, Docker Hub, GitLab, or Manual)
   - Repository URL or path
   - Version extraction regex (if needed)

### Creating Maintenance Templates

1. Go to Hosting > Maintenance > Templates
2. Create a new template with:
   - Template name
   - Software (leave empty for default template)
3. Add maintenance task lines with:
   - Task name
   - Maintenance type
   - Frequency
   - Days after activation (for one-time tasks)
   - Create activity checkbox (for one-time tasks)
   - Instructions

### Creating a Hosting Service

1. Go to Hosting > Services > All Services
2. Click Create and fill in:
   - Service name and client
   - Software and installed version
   - Environment type
   - Server URL (for health checks)
   - Storage quota (optional)
   - Expiration date (optional)
3. Click **Activate** to begin tracking
   - Maintenance templates are automatically applied
   - Activities are created for setup tasks
   - Recurring schedules are created

### Applying Templates to Existing Services

For services that were activated before templates were configured:

1. Open the service form
2. Go to the **Maintenance** tab
3. Click **Apply Maintenance Templates**
4. Templates will be applied without duplicating existing schedules

### Using the Dashboard

1. Go to Hosting > Reporting > Dashboard
2. View KPIs organized in sections:
   - **Services Expiring**: 30, 60, 90 day warnings
   - **Alerts**: Updates available, storage alerts, health issues
   - **Domains**: Total, expiring 30 days, SSL expiring, no auto-renew
   - **Maintenance Tasks**: Overdue, due this week, due this month
   - **Service Status**: Active, suspended, expired counts
3. Click any card to see the filtered list
4. Use "Refresh All" to update all checks and computed fields
5. The line under the title gives the time of the figures shown; "kept" means they
   come from your last visit. Use "Reload" to recompute them

### Backup Report API

The module provides a REST API endpoint for receiving backup reports from external scripts.

#### API Endpoint

**URL:** `/api/hosting/backup/report/public`
**Method:** `POST`
**Authentication:** Token-based via `X-Backup-Token` header
**Content-Type:** `application/json`

#### Configuration

1. Set the API token in **Settings → Technical → System Parameters**:
   - Key: `hosting.backup_api_token`
   - Value: A secure random token (e.g., generate with `openssl rand -hex 32`)

2. Store the same token on your backup server (e.g., `/etc/hosting/backup-api-token`)

#### Request Payload

```json
{
  "timestamp": "2026-02-03 18:30:00",
  "hostname": "server1.example.com",
  "backup_root": "/mnt/backups",
  "summary": {
    "total": 13,
    "success": 10,
    "failed": 1,
    "skipped": 2
  },
  "results": [
    {
      "service": "Nextcloud",
      "status": "success",
      "duration": "245s",
      "error": "",
      "files": [
        {
          "name": "nextcloud-client1-20260203_OK.zip",
          "size": "1.2G",
          "checksum": "abc123def456...",
          "verified": true
        }
      ]
    },
    {
      "service": "Odoo",
      "status": "failed",
      "duration": "30s",
      "error": "Database connection timeout",
      "files": []
    }
  ]
}
```

#### Example Request

```bash
curl -X POST \
  -H "Content-Type: application/json" \
  -H "X-Backup-Token: YOUR_TOKEN_HERE" \
  -d @backup-report.json \
  https://odoo.example.com/api/hosting/backup/report/public
```

#### Response

```json
{
  "success": true,
  "backup_run_id": 42,
  "backup_run_name": "BKP-00042",
  "message": "Backup report created and email sent"
}
```

#### Automated Backup Script Integration

The companion script `backup-all-services.sh` supports two modes:

1. **Direct Odoo API** (recommended):
   ```bash
   WEBHOOK_MODE=odoo ./backup-all-services.sh
   # Or use the flag:
   ./backup-all-services.sh --odoo-direct
   ```

2. **n8n Webhook** (for additional processing):
   ```bash
   N8N_WEBHOOK_URL=https://n8n.example.com/webhook/backup-report ./backup-all-services.sh
   ```

**Additional flags:**
- `--dry-run` - Show what would run without executing
- `--no-webhook` - Run backups but don't send report to Odoo/n8n
- `--no-downtime` - Skip backups that cause service downtime (e.g., Nextcloud maintenance mode)

The token is loaded from `$BACKUP_TOKEN_FILE` (default `/etc/hosting/backup-api-token`) or the `ODOO_BACKUP_TOKEN` environment variable.

### Tenant Provisioning Report API

The module provides a REST API endpoint that receives verbose output and structured metadata from host-side tenant creation scripts (`create_nextcloud_tenant.sh`, `create_odoo_client.sh`). On every provisioning run — whether successful or not — a `hosting.service` record is created or updated, the full log is attached to its chatter, and an immutable audit log entry is written.

#### API Endpoint

**URL:** `/api/hosting/provision/report`
**Method:** `POST`
**Authentication:** Token-based via `X-Provision-Token` header
**Content-Type:** `application/json`

#### Configuration

1. Set the API token in **Settings → Hosting → Provisioning de tenants (API)** (or directly via `Settings → Technical → System Parameters`):
   - Key: `hosting.provision_api_token`
   - Value: a secure random token (e.g., `openssl rand -hex 32`)
2. Mirror the token on the host running the provisioning scripts:
   - Default path: `~/.config/hosting-report/token` (chmod 600)
   - Override with `ODOO_REPORT_TOKEN_FILE` env var

#### Request Payload

```json
{
  "slug": "acme",
  "client_name": "Acme Inc.",
  "software_code": "NC",
  "software_name": "Nextcloud",
  "hostname": "server1.example.com",
  "server_url": "https://acme.cloud.example.com",
  "domain_name": "acme.cloud.example.com",
  "admin_url": "https://acme.cloud.example.com",
  "docker_container": "acme-nc-app",
  "db_name": "nextcloud",
  "npm_port": 9612,
  "started_at": "2026-04-15 20:40:00",
  "ended_at": "2026-04-15 20:48:32",
  "status": "success",
  "log": "<full stdout+stderr, secrets redacted>"
}
```

`software_code` matches `hosting.software.code`; `software_name` is a fallback if the code is unknown. `hostname` resolves a `hosting.server` by hostname or code. The partner is resolved by `res.partner.ref = slug`, then by name; if neither matches, a company partner stub is auto-created.

#### Response

```json
{
  "success": true,
  "action": "created",
  "service_id": 12,
  "service_code": "HST-XXXX",
  "partner_id": 345
}
```

`action` is either `"created"` or `"updated"`. On token failure the endpoint returns 401; on missing required fields or unknown software, 400; on internal errors, 500.

#### Companion Bash Helper

The shared helper at `~/lib/hosting-report.sh` is sourced by both wizard scripts. It captures stdout/stderr to a temp log via `tee`, redacts common secret patterns (passwords, tokens, secrets, `POSTGRES_PASSWORD`, `MASTER_PASSWORD`, etc.), and POSTs the report on EXIT (covering both success and failure paths). Override the destination via `ODOO_REPORT_URL` or disable entirely with `ODOO_REPORT_DISABLE=1`.

### Setting Up Email Digests

1. Go to Hosting > Configuration > Digests
2. Create a new digest with:
   - Recipients (users who should receive the email)
   - Frequency (daily, weekly, monthly)
   - Content options (which alerts to include)
3. Use "Send Now" for testing

### Managing Maintenance Schedules

1. **Via Service Form**:
   - Open any hosting service
   - Go to the "Maintenance" tab
   - Click "Add Maintenance Schedule" or "Apply Maintenance Templates"

2. **Via Maintenance Menu**:
   - Go to Hosting > Maintenance > All Schedules
   - Create schedules for any service
   - Use filters to find overdue or due-soon tasks

3. **Marking Tasks Complete**:
   - Click the "Done" button on any schedule
   - The activity is marked complete with feedback
   - A new activity is created for the next due date
   - A message is posted to the schedule's chatter

4. **Via Activity Inbox**:
   - Click the clock icon in the top navbar
   - Find maintenance activities with detailed notes
   - Mark as done directly from the activity

5. **Maintenance Types Available**:
   - Security Patching
   - Database Optimization
   - Backup Verification
   - Backup Setup
   - Log Cleanup/Rotation
   - Container Image Update
   - SSL Certificate Renewal
   - Storage Cleanup
   - Performance Review
   - Application Updates
   - Admin Panel Check
   - Security Audit
   - Other (Custom)

## Data Model

### Core Models

| Model | Description |
|-------|-------------|
| `hosting.server` | Physical or virtual server infrastructure |
| `hosting.service` | Main service records with version, storage, and health tracking |
| `hosting.software` | Software catalog with version checking configuration |
| `hosting.software.version` | Version records with support status |
| `hosting.service.tag` | Color-coded tags for service organization |
| `hosting.domain` | Domain name records with expiration and SSL tracking |
| `hosting.update.log` | History of version updates |
| `hosting.health.check` | Health check results with timestamps |
| `hosting.health.hourly` | Hourly roll-up of the checks that count toward uptime, read by the dashboard |
| `hosting.dashboard.snapshot` | Last dashboard computation of each user, shown again on opening |
| `hosting.maintenance.schedule` | Scheduled maintenance tasks for services |
| `hosting.maintenance.template` | Maintenance task templates by software type |
| `hosting.maintenance.window` | Announced, one-off maintenance windows shown to the clients concerned |
| `hosting.maintenance.template.line` | Individual task definitions within templates |
| `hosting.digest` | Email digest configuration |
| `hosting.dashboard` | Transient model for dashboard KPIs |
| `hosting.backup.run` | Backup run records from external scripts |
| `hosting.backup.line` | Individual service backup details within a run |
| `hosting.backup.file` | Backup file records with checksums and verification |

### Key Fields on hosting.service

| Field | Type | Description |
|-------|------|-------------|
| `code` | Char | Auto-generated reference (e.g., HS00001) |
| `partner_id` | Many2one | Client company |
| `software_id` | Many2one | Software being hosted |
| `server_id` | Many2one | Server hosting this service |
| `installed_version_id` | Many2one | Current version |
| `environment` | Selection | production/staging/development/testing |
| `domain_id` | Many2one | Linked domain record |
| `server_url` | Char | URL for health checks |
| `accepted_http_code_ids` | Many2many | HTTP codes (e.g. 404) treated as "up" |
| `docker_host` | Char | Docker host for version checking |
| `docker_container` | Char | Container name for version checking |
| `storage_quota_gb` | Float | Storage limit in GB |
| `storage_used_gb` | Float | Current storage usage |
| `date_expiration` | Date | Service expiration date |
| `state` | Selection | draft/active/suspended/expired/cancelled |
| `maintenance_schedule_ids` | One2many | Related maintenance schedules |

### Key Fields on hosting.maintenance.template

| Field | Type | Description |
|-------|------|-------------|
| `name` | Char | Template name |
| `software_id` | Many2one | Software this template applies to (empty = default) |
| `is_default` | Boolean | Computed: True if no software specified |
| `line_ids` | One2many | Maintenance task definitions |
| `task_count` | Integer | Number of tasks in template |

### Key Fields on hosting.maintenance.schedule

| Field | Type | Description |
|-------|------|-------------|
| `name` | Char | Task name |
| `service_id` | Many2one | Related hosting service |
| `maintenance_type` | Selection | Type of maintenance task |
| `frequency` | Selection | weekly/biweekly/monthly/quarterly/biannually/yearly |
| `template_line_id` | Many2one | Source template line (if from template) |
| `last_performed` | Date | When task was last completed |
| `next_due` | Date | Computed next due date |
| `is_overdue` | Boolean | Computed: True if past due |
| `user_id` | Many2one | Assigned user |
| `instructions` | Text | Task instructions |

## Cron Jobs

The module includes several automated jobs:

| Job | Schedule | Description |
|-----|----------|-------------|
| Check Expirations | Daily | Creates activities for expiring services |
| Check Domain Expirations | Daily | Creates activities for expiring domains and SSL certificates |
| Auto-Expire | Daily | Changes state of expired services |
| Health Check | Every 30 minutes | Checks health of all active services |
| Roll Up Health Checks | Every 10 minutes | Adds up health checks by service and by hour, so the dashboard does not re-read the raw checks |
| Version Check | Daily | Checks for new software versions |
| Send Digests | Daily | Sends scheduled email digests |
| License Expiry Alerts | Weekly | Emails the licenses expiring within 90 days, grouped by owner. A license marked **Automatic renewal** appears only once its expiry date is more than 14 days past, as "Renewal not recorded" |
| Refresh Due Indicators | Hourly | Recomputes the maintenance `days_until_due` and `is_overdue` fields, which are stored and would otherwise stay frozen at their last write as the calendar advances |

## Menu Structure

```
Hosting
├── Services
│   ├── All Services
│   ├── Active Services
│   ├── Expiring Soon
│   └── Updates Available
├── Maintenance
│   ├── Maintenance Windows
│   ├── All Schedules
│   ├── Overdue
│   ├── Due This Week
│   └── Templates (Managers only)
├── Infrastructure
│   ├── Servers
│   ├── Domains
│   └── Domains Expiring
├── Software
│   ├── Software Catalog
│   └── Versions
├── Reporting
│   ├── Dashboard
│   ├── Update History
│   ├── Health Checks
│   ├── Backup Runs
│   ├── Cloud Backups
│   ├── Cloud Backup Failures
│   └── Cloud Readings
└── Configuration
    ├── Service Tags
    ├── Email Digests
    └── Settings
```

## Languages (18.0.2.63.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. Each text is written in the language of whoever will read it, not of whatever triggers it. What the hosting team reads is written in the company's language, even when a scheduled job, a public route (backup and provisioning reports) or a user set to another language triggers it: health alerts by email and ntfy, the probes' findings, notes left on services, domains and backups, the audit log, stored names and the end-of-support tag of an endpoint. Activities (service, domain and SSL expiry, setup tasks from a template, maintenance) are written in the assignee's language and created in their environment, so Odoo's "assigned to you" notice follows the assignee too. The email digest is written in each recipient's language, subject and status badges included. The fleet warranty alert follows the user in charge of the client's service, and the license expiry email its recipient. Action names, validation errors, VOIP.ms errors and notifications shown to a user follow that user. A language that a contact or the company still holds but that has been deactivated is passed over for an installed one. On upgrade, the shipped scheduled jobs, activity types, backup report template, maintenance colour rule and software notes switch to English only where the database still holds the text that was shipped; an edited value is left alone.

## Changelog

### Version 18.0.2.73.0
- One ntfy thread for service health. The **alert** and the **recovery** of services carry the
  same sequence (`X-Sequence-ID`, suffixed with the database name, so a test copy publishing on
  the same topic never replaces production's notice): each notice replaces the previous one on
  the phone instead of piling up. Each notice therefore states the whole current picture: the
  services of the event, then those still offline outside it (probed only), so a partial
  recovery does not hide an outage that lasts. It takes the highest priority of the outages in
  progress and its title says "N still offline". In one pass, the recovery leaves before the
  outage.
- Scheduled syncs (VoIP.ms every 6 hours and its balance alert, Cloudflare, Action1) keep their
  watermarks **outside** the `get_param` cache: writing them through `set_param` cleared every
  cache in every worker at each run, and the next page of each worker paid for it. They are read
  and written in parametrized SQL (`models/filigrane.py`), always through `read_watermarks`.
- Includes 18.0.2.71.9 below; its migration is the one that runs.

### Version 18.0.2.71.9
- The dashboard opens much faster on a large fleet: per-service uptime adds up an **hourly
  roll-up** of the health checks instead of re-reading 30 days of raw checks. The figures do
  not change. The upgrade fills the roll-up, then a new scheduled job keeps it current.
- New setting **Kept dashboard figures** (15 minutes by default, 0 to turn it off): opening the
  dashboard shows your last computation with its time, unless a service changed state since.
  **Reload** always recomputes.
- Excluding many health checks from the statistics at once writes them together instead of one
  by one.

### Version 18.0.2.71.0
- New: **Automatic renewal** (`auto_renew`) on licenses, for subscriptions the vendor renews
  and bills on its own. The weekly expiry digest leaves such a license out until its expiry
  date is more than 14 days past; after that it comes back with the status "Renewal not
  recorded" (the renewal was not entered, or it did not happen). The license list stops
  highlighting it in the meantime, the Expired ribbon waits for the same delay, and a
  "No automatic renewal" filter is added to the search view. The SaaS reading fields now sit
  after the new checkbox on the license form.

### Version 18.0.2.70.0
This version joins the line installed in production; 18.0.2.68.9 and 18.0.2.68.10 had
published the owner rules and the contract split on their own. It brings the 18.0.2.69.x
work that had not been published:
- New (18.0.2.69.0): `health_kind` **Published image freshness** (`oci_image`), which dates
  the images a publishing chain produces from their registry, without pulling them. A probe
  that raises now leaves its service **unknown** instead of killing the whole health pass.
  HTTP checks from the dashboard only run on services whose `health_kind` is HTTP. On upgrade,
  the French help of `health_kind` is completed where the database already held a translation.
  See the "Published Image Freshness" section.
- Change (18.0.2.69.1): `oci_last_attempt_at` is shown on the service form.
- Fix (18.0.2.69.2): probes that read the agent's deposit count distinct agent readings, not
  checks, before alerting (`agent_report_at` on each health check); an alert of degraded
  services only is titled "degraded", not "offline"; the alert email shows 160 characters of
  each error. See the "Counting Readings, Not Checks" section.
- Fix (18.0.2.69.3): a partial backup line no longer counts as a success, and a run holding
  one is `partial`, which raises the push alert. See the "Partial Backups Are Not Successes"
  section.
- Fix (18.0.2.69.4): the push alert of a partial run names each partial service and its
  first error line.
- 18.0.2.69.5 and 18.0.2.69.6: comment clean-up, and the owner rules already published as
  18.0.2.68.9.

### Version 18.0.2.68.10
- Change: `contract` (OCA, AGPL-3) is no longer a dependency. The `contract_id` field, the Contract button and the contract column of the full export move to the `hosting_management_contract` bridge, under the same field name and database column. The upgrade refuses to run when services are linked to a contract and the bridge is neither installed nor being installed: `-u hosting_management -i hosting_management_contract`.

### Version 18.0.2.68.9
- Change: each wizard is readable by its author only. See the "Wizards are owner-scoped" section.

### Version 18.0.2.68.5
- Change: a container probe's verdict quotes the detail the agent deposited, first in the message, so a figure survives the eighty-character truncation of a push alert. The liveness-only green no longer claims that nothing is known about what the container serves. See the "What a Reading Says" section.

### Version 18.0.2.68.4
- Fix: the assignee fallback for activities and notices never lands on an archived, portal or service account any more, and `hosting.service.user_id` no longer defaults to whoever the route runs as. See the "Addressing the Assignee" section.

### Version 18.0.2.68.3
- New: `health_ntfy_priority` per service, and `Ntfy.send()` accepts a topic so different kinds of alert can go to different places. See the "Push Priority Per Service" section.

### Version 18.0.2.68.1
- Fix: uptime for a window with no reading returned `None`, which Odoo's XML-RPC marshaller refuses — every XML-RPC reader of the dashboard raised, while a browser (JSON-RPC) accepted `null` and showed nothing wrong. It now returns `False`, which serialises, reads as false in JavaScript, and stays distinct from zero per cent.

### Version 18.0.2.68.0
- New: monitoring says what it measures. `health_kind` gains **Docker container state** and **container agent freshness**, `health_coverage` says whether a service is probed, unread or exempt (with a mandatory reason), and `last_health_status` gains **Unknown** and **No reading**. See the "What the Monitoring Measures" section.
- New: the container agent deposit route `/api/hosting/agent/containers/public`, guarded by `hosting.agent_api_token`, with a canary that cries once when the agent falls silent.
- Change: a service that nothing has ever measured no longer shows 100 % uptime. **Readers of these fields must be checked**: an unprobed service used to read as online.
- Migration included: `health_coverage` and its siblings are stored computed fields, so Odoo does not recompute them because the code changed.

### Version 18.0.2.67.1
- Fix: the "asked for by hand" flag was set on the legacy ZIP report route instead of the restic one, which is the only one the agent calls, so a backup asked for in the morning could still take the daily report's slot.

### Version 18.0.2.67.0
- New: backing up on demand from a service form. See the "Backing Up On Demand" section.
- New model `hosting.backup.request`, its own record rules, a reference sequence, and a cron that expires what nobody came for and closes what an agent took but never reported.
- New routes `/api/hosting/backup/requests/public` and `/api/hosting/backup/requests/report/public`, guarded by `hosting.backup_request_token`. The answer carries a service and a container, never a script, a path or a command: a test pins that.
- New: `on_demand` on `hosting.backup.run`, excluded from the daily report.
- New test `tests/test_backup_request.py`: every refusal, the claim being atomic and scoped to the service's host, a report that must name its agent, the expiry of both the forgotten and the stuck, the partial unique index that holds where the Python guard cannot, and the agent's message escaped in the chatter.

### Version 18.0.2.66.0
- New: backup coverage, on the service form, in the list and on the dashboard. See the "Backup Coverage" section.
- Fix: report timestamps were the host's local time stored as if they were UTC, so a backup was declared stale hours too early, every day. The controller now converts on arrival, reading `hosting.backup_report_timezone`, and migration 18.0.2.66.0 rewrites the history date by date, so a daylight-saving change is honoured.
- New: `hosting.backup.snapshot.service_id`, resolved from the container name, with a bounded nightly catch-up for the snapshots a later service record makes resolvable.
- New: `discovered` and `discovered_date` on the repository, with an "Acknowledge" button reserved to the hosting manager. The watchdog route records an unknown destination instead of dropping it.
- New test `tests/test_backup_coverage.py`: the expectation and its mandatory reason, the status crossed from the evidence, a shared container resolving to nothing, searching a field that is not stored, the timezone conversion across a daylight-saving change, an archived repository the host still reports, and the discovery caps.

### Version 18.0.2.65.0
- Fix: the maintenance notice's date was formatted in the client's language while the template renders in the recipient's; it now follows the recipient.
- New: without the Hosting User group, the email of a named hosting recipient cannot be changed, and the contact merge refuses a named recipient among the records that would disappear.
- The status link paragraph of the notice carries the class `o_hosting_status_link`, read by `bf_hosting_status` at send time; migration 18.0.2.65.0 reloads the template's French translation.
- Tests: email guard (case-insensitive, archived recipient, French message), merge guard, date language.

### Version 18.0.2.64.0
- New: hosting recipients per client company. See the "Hosting Recipients" section.
- New: the maintenance notice links to the client's status page when one is published (context key `status_url`); its French translation is reloaded by migration.
- New test `tests/test_destinataires.py`: who can be named, list before fallback, a contact moved elsewhere, the fallback skipping a subsidiary company, group restriction at creation and at write, duplication without the group, the contact form without the group, and the link in the English and French notice.

### Version 18.0.2.63.2
- New: a guard on Odoo's contact merge. See the "Merging Contacts" section.
- Fix: the error messages added in 18.0.2.63.1 showed in English to French users. Odoo only translates a Python message when the catalogue marks it `#. odoo-python`; the `fr_CA.po` entries now carry it. The new messages are also in `fr.po`.
- New test `tests/test_fusion_contacts.py`, and a French-language check in `tests/test_fenetres_maintenance.py`.

### Version 18.0.2.63.1
- New: announced maintenance windows (`hosting.maintenance.window`). See the "Announced Maintenance Windows" section.
- `_hosting_windows_for_services(services)` returns the announced windows touching those services, upcoming ones and those that ended within the last 30 days, for a client-facing status page. It flushes the computed service list first, so a window created in the same transaction is found.
- New test `tests/test_fenetres_maintenance.py`: services filled from the server, dates, draft and cancelled windows left out, phase, per-client services in the notice, two-day windows, English notice, empty `commercial_partner_id`, announcing without a service, and access rights.

### Version 18.0.2.63.0
- Change: labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Each text follows its reader: the company's language for what the hosting team reads, the assignee's for activities, the recipient's for the digest and the expiry emails, the user's for what is shown on screen. See the Languages section.
- Migration 18.0.2.63.0 switches the shipped records that still hold the French text (scheduled jobs, activity types, backup report template, colour rule, software notes) to English, keeps the French in `fr_CA`, and leaves an edited value alone.
- New tests `tests/test_langue_lecteur_a.py` and `tests/test_langue_lecteur_b.py`: each puts the reader in one language and the trigger in the other.

### Version 18.0.2.62.2
- An internal user without the "Hosting user" group can open contact forms and projects again. The hosting smart buttons, the "Client under SLA" toggle and the "IT assets" tab on the contact form, and the "Licences" button on the project form, now carry the group: the web client reads every field of a form, hidden ones included, and one field over a hosting model was enough to refuse the whole form to anyone without access to that model.
- New test `tests/test_fiche_sans_groupe.py`: opens both forms as a user without the group, field by field.

### Version 18.0.2.62.1
- Fix: the "booking change notices" health check read `nextcloud.calendar.sync.config` one line before checking that the model exists. Without `calendar_nextcloud_sync` it raised a `KeyError` instead of reporting that the independent half was not measured.
- Tests: the restic test posts what the agent really sends (`partial` with a non-zero exit) and expects `warning`; the notices check skips unless both `calendar_nextcloud_sync` and `bf_calendar_invite` are installed.

### Version 18.0.2.62.0
- Change: the seven email templates (backup report, digest and the five client templates) keep only their content. The shared layout (`bf_onboarding_base.bf_mail_layout`, which `bluefox_branding`, a dependency, replaces with its own) wraps them with the company's logo, colours and footer. The old header title becomes a small heading above the content; the "generated automatically" note stays in small print. The digest sent by the scheduled job is built in code and is not affected yet.
- Migration 18.0.2.62.0 strips the old wrapper from every stored language, all or nothing per template: text it does not recognise outside the content makes it leave the template untouched rather than lose it.
- The translations no longer copy whole bodies (`model:mail.template,body_html` entries removed from the `.po` and `.pot`): a database installed in French would otherwise get the old wrapper back, and the shared layout would wrap it a second time.

### Versions 18.0.2.57.1 to 18.0.2.61.0
Published together, as one catch-up release.
- Change: the email templates no longer fall back on the publisher's name, website, logo, support address or slogan. A migration replaces those literals in every stored language and leaves anything a tenant customised untouched; it can be replayed safely.
- New: maintenance schedules, endpoint groups and service tags take a free colour from `bf_color` (any colour, not only Odoo's twelve), and the service tags open the `bf_color` picker. An empty colour rule on the maintenance type is provided: add a colour per type to it and the calendar colours maintenance schedules accordingly; it is never rewritten. `bf_color` becomes a dependency.
- Fix: the health pass no longer loses its run to a concurrent write. Each measurement is written in its own short transaction after the probe and replayed (three attempts) if it collides; a measurement that fails every attempt is dropped alone, with a warning in the log. Alert state changes are committed before the alerts are sent, so a pass rolled back after sending does not send the same alert again.
- New: alert silence during a container update. `hosting.service.suspendre_alertes_conteneur(container, minutes)` silences the outage alert of the services running in that container ("slow" alerts and recovery notices still go out), capped at one hour when set through this method so a tool killed before lifting it cannot hide anything longer. Checks are still recorded during the silence, and if it expires on an outage the alert fires at the next cycle with the silenced failures counted. The silence end shows on the service form (`health_silence_until`).
- New: software without a version (SaaS, probes, internal tools). A "Sans notion de version" box on the software hides the version fields of its services; a new "Version à renseigner" filter on services lists only the real omissions (services without an installed version whose software is not flagged as versionless), and a "Sans notion de version" filter on software lists the flagged ones.
- Fix: the softphone wake-up check counts its cadence from the last real measurement, not from the last row. Repeats carry no response time, so they no longer keep the probe from measuring again or weigh on the dashboard averages.

### Version 18.0.2.57.0
- New: cloud backup tracking for a third-party backup product (CubeBackup to start). The backup report endpoint accepts a `saas` report type that records one run per organisation and per night, with the failing mailboxes or sites and the provider's error code, never the backed-up content. Runs live in their own models (`hosting.saas.backup.run`, `hosting.saas.backup.failure`), so nothing that reads `hosting.backup.run` can mistake a cloud night for the latest restic run. The service form shows the last cloud backup date and result, and a replayed or out-of-order backfill never moves them backwards.
- New: periodic provider readings (`hosting.saas.backup.reading`): licence seats and expiry, storage, and per-organisation counters, as the provider reports them. A licence linked to the product shows the reported seat usage and whether it was saturated at the last reading, without inventing seat records to match.
- New: health checks that are not HTTP requests. A service's check kind can test the softphone push wake-up chain end to end (no phone rings, and the wake route must refuse an invalid token), or verify once a day that every appointment change notice actually went out, reading both Odoo's register and the remote calendar copy. A discrepancy opens one task in a designated project and comments on it afterwards, instead of one task per cron pass.
- Change: every maintenance reader (dashboard, digest, due and overdue lists) now goes through `_target_active_domain()` and `_target_display()` on `hosting.maintenance.schedule` instead of its own copy of the filter, so a module that adds another kind of target, such as a machine rather than a service, extends a single domain.
- Fix: GitHub version checks rank recent releases by semantic version instead of trusting `/releases/latest`, which returns the most recently published release rather than the highest when a project ships several branches on the same day.
- Fix: a ntfy publication refused by the server (for example an HTTP 403) is reported as not sent instead of sent.
- Fix: the restic email report switch is read tolerantly, so saving the settings page, which writes "True", no longer silences it; `_icp_truthy` also honours its default when the parameter is absent.

### Version 18.0.2.51.4
- Fix: on a multi-company database, the logo in branded emails and public pages now goes through `/brand/logo/<company>[/<variant>]` (bf_onboarding_base) instead of `/web/image/res.company/...`. The latter only serves the real image for the company of the website and returns Odoo's grey placeholder **with an HTTP 200** for every other one, so a secondary company's logo vanished from emails with no error code to show for it. No functional change elsewhere.

### Version 18.0.2.51.3
- Fix: the test that guards the refresh cadence no longer requires the scheduled job to be enabled. A database may switch its scheduled actions off deliberately (a demo, a bench, a restored clone), and the test turned that operating choice into a failure. What the module guarantees is the cadence, not the activation.

### Version 18.0.2.51.2
- Fix: the maintenance due indicators (`days_until_due`, `is_overdue`) are stored computed fields whose value depends on today's date, so the calendar advancing is not a dependency and they freeze at their last write. The refresh job introduced in 18.0.2.51.1 ran once a day at whatever time Odoo anchored it on install, which left the values a full day stale for most of the day; it now runs hourly, which bounds the error to an hour whatever the server timezone. A migration re-cadences the job on existing databases, since the cron data file is `noupdate="1"`.
- Fix: the refresh now marks the fields for recomputation and lets the flush write them, instead of calling the compute methods directly. A direct call assigns to a stored field on unprotected records, which Odoo routes through a single-record `write()` per field, once per record.
- Fix: a health-check retry did not carry the service's accepted HTTP codes, so a service whose expected status is an error code (for example 401) passed the first probe and failed every retry.

### Version 18.0.2.51.1
- `hosting.dashboard` is tableless and is now declared abstract.
- Added the scheduled job that refreshes the maintenance due indicators, and moved the overdue filters, the dedicated action and the service counter off the stored flag onto the `next_due` date, so a missed refresh costs the colour and never the row.

### Version 18.0.2.50.1
- Security: `/backup/report` authenticated with an `api_key`, which only proves *who* the caller is, and any internal user can mint one for themselves. Backup telemetry is written as sudo, so any user could forge successful or failed runs and trigger the report emails and ntfy notifications. The route now requires `hosting_management.group_hosting_manager`; backup agents keep using `/report/public` with the `X-Backup-Token`.

### Version 18.0.2.50.0
- VOIP.ms telephony (DID, CDR, transactions), DMARC report ingestion, and a reworked maintenance window. Catch-up release covering everything between 2.46.0 and 2.50.0.

### Version 18.0.2.46.0
- Documentation and metadata sync (license/LICENSE; manifest license comment corrected to LGPL-3; README dependency list completed). See git history for intermediate changes.

### Version 18.0.2.29.0 (2026-05-04)
- **Version-capture reliability — 4 bugs fixed**
  - **Critical: every cron version check was failing silently.** `_extract_version` used `signal.SIGALRM` to bound regex evaluation, but `signal.signal()` raises `ValueError: signal only works in main thread of the main interpreter` when called from Odoo's threaded HTTP workers. The caller's `try/except (re.error, TimeoutError)` did not catch this, so every check stored an error in `version_check_error` and `latest_version` was frozen to its initial seed. Removed the signal-based timeout (input is admin-controlled and bounded to 500 chars).
  - **Docker Hub semver sort.** `_check_docker_hub_version` was sorting candidate tags by `last_updated` (upload date), which mis-ranked hotfixes on old branches as "latest". Now parses each tag through a new `_parse_version_tuple` helper and sorts tuples in descending order. Same fix applied to GitHub/GitLab tag-fallback paths via a new `_pick_highest_semver_tag` helper.
  - **`version_policy='lts'` now honored.** `_compute_update_available` previously compared every service to `software.latest_version` regardless of policy. New `_compute_update_target()` helper returns the highest `is_lts=True` version when policy=lts (falling back to `software.latest_version` for other policies). `action_update_to_latest` updated to use the same helper. **Operational note**: for the LTS policy to flag updates, at least one `hosting.software.version` record per software must be marked `is_lts=True` manually; this is a per-software data decision (e.g., for Nextcloud LTS branches).
  - **Pre-release tag rejection.** New static helper `_is_floating_or_prerelease` rejects floating tags (`latest`, `main`, `master`, `head`, `nightly`, …) and suffix-based pre-releases (`-rc`, `-beta`, `-alpha`, `-pre`, `-dev`, `-edge`, `-snapshot`). GitHub `releases/latest` also checks the `prerelease` flag for defense in depth.
- **New public method**: `hosting.software.action_check_versions_now()` — accessible via XML-RPC for ad-hoc version-check scripts (the cron `_cron_check_versions` is `@api.model`-private).

### Version 18.0.2.26.0 (2026-04-15)
- **NEW: Tenant Provisioning Report API**
  - REST endpoint `/api/hosting/provision/report` (token-auth via `X-Provision-Token`)
  - Auto-upserts `hosting.service` from host-side script output, resolving software by code (with name fallback), server by hostname, and partner by `ref`/name (auto-creating a company stub when missing)
  - Full verbose log attached to the service chatter as `.log` file; an immutable `hosting.audit.log` entry is written on every call
  - New setting under **Hosting → Provisioning de tenants (API)** to manage the shared token
  - Companion bash helper `~/lib/hosting-report.sh` wired into `create_nextcloud_tenant.sh` and `create_odoo_client.sh` (captures stdout/stderr, redacts secret patterns, POSTs on EXIT for both success and failure)

### Version 18.0.2.23.0 (2026-04-07)
- **Accepted HTTP Status Codes per Service**
  - New `hosting.accepted.http.code` model with 9 pre-seeded codes (400, 401, 403, 404, 405, 500, 502, 503, 504)
  - New `accepted_http_code_ids` Many2many field on `hosting.service` displayed as tags in the form view
  - Health check logic (`_do_health_check`, `_cron_health_check`, `action_run_health_check`) now considers per-service accepted codes as "up" instead of "degraded"
  - Solves false degraded status for services like Shlink that return 404 on their root URL when healthy
  - Tags visible under "URL du serveur" only when a server URL is configured

- **Security Hardening**
  - **SSRF prevention**: `@api.constrains` on `server_url` rejects private IPs (RFC 1918, loopback, link-local), non-HTTP schemes, and `.internal`/`.local` domains
  - **Command injection prevention**: `hostname` field on `hosting.server` now validated with strict regex (`^[a-zA-Z0-9._-]+$`); SSH commands use `shlex.quote()` on both hostname and user
  - **IP address validation**: `@api.constrains` on `ip_address` field ensures valid IP format
  - **Default API token removed**: backup API token no longer seeded with a guessable default; endpoint rejects `CHANGE_ME_TO_SECURE_TOKEN` explicitly
  - **API error messages sanitized**: backup API endpoints no longer leak exception details to callers
  - **SSH host key policy tightened**: changed from `StrictHostKeyChecking=accept-new` to `StrictHostKeyChecking=yes`
  - **ReDoS bound**: `version_regex` evaluation truncates input to 500 chars (the original SIGALRM timeout was removed in 18.0.2.29.0 because it broke in threaded workers; admin-controlled input + length cap is the residual mitigation)
  - **Data sanitization**: removed real hostnames, paths, and credentials from data files and migrations for safe publication

### Version 18.0.2.22.0 (2026-03-17)
- **Health Check Rapid Retry (False Positive Reduction)**
  - On first failure, immediately retries N-1 more times within ~10 seconds (default N=3)
  - Down alert only fires if ALL retry checks also fail, eliminating transient false positives
  - Recovery alert only fires if a down alert was previously sent for that service
  - New `health_alert_active` field on `hosting.service` tracks whether an outage alert is active
  - New system parameter `hosting.health_alert_threshold` (default 3) controls the number of checks
  - Retry delay auto-calculated to spread checks evenly within 10 seconds
  - Extracted `_do_health_check()` static method for single HTTP check execution
  - Only the final confirmed result is recorded as a `hosting.health.check` entry

### Version 18.0.2.21.0 (2026-02-23)
- **NEW: Push Notifications via ntfy**
  - Instant push notifications when services go down or recover, via self-hosted ntfy server
  - New `_send_ntfy_alert()` method in `hosting.service` called from `_cron_health_check()`
  - Urgent priority for down alerts, default priority for recovery notifications
  - New Settings block "Notifications push (ntfy)" with server URL, token (masked), and topic fields
  - System parameters: `hosting.ntfy_url`, `hosting.ntfy_token`, `hosting.ntfy_topic`
  - Respects maintenance window suppression (no push during maintenance)
  - Docker networking: Odoo container connected to `npm_push-server` network for internal communication

- **Activity View for Maintenance Schedules**
  - Added `activity` view type to all maintenance schedule actions
  - Activities now visible in the view switcher alongside list, kanban, and calendar
  - French translations for remaining English UI labels in maintenance schedule views

### Version 18.0.2.20.0 (2026-02-15)
- **NEW: Cloudflare Registrar API Sync**
  - Automatic daily synchronization of domain expiration dates and auto-renew status from Cloudflare Registrar API
  - New Settings block "Intégration Cloudflare Registrar" with email, Global API Key (masked), and Account ID fields
  - Manual "Synchroniser Cloudflare" button with confirmation dialog and success notification
  - Last sync timestamp displayed in Settings (readonly)
  - Daily cron `ir_cron_hosting_sync_cloudflare_domains` calls `_cron_sync_cloudflare_domains()`
  - Updates existing domains by name (`=ilike` match): `date_expiration`, `auto_renew`, `registrar`
  - Creates new domains automatically if returned by Cloudflare but not in Odoo
  - Chatter messages on each updated/created domain with change details
  - Graceful handling: skips silently if credentials not configured, logs API errors
  - Requires Global API Key (API Tokens do not work with Registrar endpoints)

### Version 18.0.2.18.0 (2026-02-13)
- **NEW: Client Email Templates**
  - 5 sleek, client-facing email templates with corporate branding
  - New data file `hosting_client_email_templates.xml` with `noupdate="0"` for easy iteration
  - All templates use `res.partner` as model, data passed via `ctx` dictionary
  - **Template 1 — Generic**: Multipurpose template for any client communication; accepts `email_subject` and `message_body` via ctx
  - **Template 2 — Monthly Report**: KPI grid with 4 metrics (services count, uptime rate, backups OK, updates applied) + next maintenance callout; accepts `report_month`, `services_count`, `uptime_rate`, `backups_ok`, `updates_count`, `next_maintenance`
  - **Template 3 — Maintenance Notice**: Amber accent bar (`#F59E0B`); structured details card (date/time, duration, affected services, expected impact); accepts `maintenance_date`, `maintenance_duration`, `affected_services`, `expected_impact`
  - **Template 4 — Intervention Report**: Green accent bar (`#059669`); success badge + structured sections (work done, duration, result, recommendations); accepts `intervention_summary`, `intervention_duration`, `intervention_result`, `recommendations`
  - **Template 5 — Welcome/Onboarding**: Centered header, gradient tri-color accent bar, activated services card, contact info card, CTA button; accepts `activated_services`, `support_email`, `support_phone`, `portal_url`

- **Design System (Client-Facing)**
  - Light background `#F8FAFC` (vs internal dark `#2E3132`)
  - Card: 600px, `border-radius: 16px`, `box-shadow: 0 4px 24px rgba(0,0,0,0.08)`
  - Header: `#22303B` with Symbifox logo + contextual title
  - Variable accent bars: blue (generic/monthly), amber (maintenance), green (intervention), gradient (welcome)
  - Typography: Lexend, `font-weight: 300` body, `font-weight: 500-700` headings
  - Enriched footer: company tagline, full contact (email, phone, website), privacy/terms links
  - Double accent bottom bar maintained (Symbifox signature)
  - All accented characters encoded as HTML entities for email client safety

### Version 18.0.2.17.0 (2026-02-10)
- **NEW: Domain Name Management**
  - New `hosting.domain` model with `mail.thread` and `mail.activity.mixin`
  - Track domain registrar, DNS provider, registration/expiration dates, and annual cost
  - SSL certificate tracking: type (Let's Encrypt/commercial/self-signed), issuer, expiry date
  - States: active, expiring_soon, expired, transferred
  - Unique constraint on domain name (FQDN)
  - One2many relation to `hosting.service` via new `domain_id` field

- **Domain & SSL Expiration Cron**
  - Daily cron checks domain and SSL expirations against configurable thresholds
  - Creates Odoo activities for domains expiring within warning window (default: 60 days)
  - Creates Odoo activities for SSL certificates expiring within warning window (default: 30 days)
  - Auto-transitions domains to "expiring_soon" and "expired" states
  - Duplicate prevention via `domain_activity_created` / `ssl_activity_created` flags

- **Dashboard Integration**
  - New "Domains" card row with 4 clickable cards: Total, Expiring 30d, SSL Expiring, No Auto-Renew

- **Settings**
  - New "Domains & SSL" block in Settings with configurable warning days

- **Data Migration**
  - Post-migration script migrates existing `domain_name` values on services to `hosting.domain` records
  - Existing `domain_name` Char field preserved for backward compatibility

### Version 18.0.2.9.0 (2026-02-03)
- **NEW: Backup Reporting System**
  - New `hosting.backup.run` model for tracking backup executions
  - New `hosting.backup.line` model for per-service backup details
  - New `hosting.backup.file` model for individual backup files with checksums
  - REST API endpoint `/api/hosting/backup/report/public` for receiving reports
  - Token-based authentication via `X-Backup-Token` header
  - Automatic email notifications with Symbifox corporate template
  - "Backup Runs" menu under Reporting section
  - Visual status indicators (success/partial/failed)
  - File verification tracking with SHA256 checksums

- **Integration with backup-all-services.sh**
  - Script updated to send webhooks to Odoo API
  - Supports direct Odoo API mode (`--odoo-direct`) or n8n webhook
  - Token loaded from secrets file or environment variable

### Version 18.0.2.6.0 (2026-02-01)
- **NEW: Maintenance Templates**
  - New `hosting.maintenance.template` and `hosting.maintenance.template.line` models
  - Pre-populated templates for Nextcloud, Vaultwarden, Odoo, CryptPad, OnlyOffice, PrivateBin, Grist
  - Default template with common tasks (backup setup, SSL check, backup verification)
  - Auto-apply templates when services are activated
  - Manual "Apply Maintenance Templates" button for existing services
  - Templates menu under Maintenance > Templates for managers

- **NEW: Activity Integration**
  - Maintenance schedules automatically create Odoo activities
  - Activities appear in the activity inbox (clock icon)
  - Formatted activity notes with service details, client, type, frequency, and instructions
  - Activities auto-recreate with next due date when tasks are marked done

- **NEW: Dashboard Maintenance Section**
  - New "Maintenance Tasks" row on dashboard
  - Overdue (red), Due This Week (orange), Due This Month (blue) cards
  - Clickable cards open filtered maintenance schedule lists

- **Maintenance Schedule Enhancements**
  - Added weekly and biweekly frequencies
  - Added maintenance types: backup_setup, app_update, admin_check, security_audit
  - Added `template_line_id` field to track template source

### Version 18.0.2.5.0
- Added Server model for infrastructure tracking
- Extended software catalog with additional entries
- Server assignment for services

### Version 18.0.2.4.0
- Added Preventive Maintenance Schedules feature
- New `hosting.maintenance.schedule` model for tracking recurring maintenance tasks
- Support for multiple maintenance types
- Configurable frequencies: monthly, quarterly, biannually, yearly
- Automatic next due date calculation
- Visual overdue indicators
- Calendar view for maintenance planning
- Service form integration
- Digest email integration

### Version 18.0.2.3.0
- Updated email templates with Symbifox branding

### Version 18.0.2.2.0
- Added maintenance window feature to suppress alerts during scheduled maintenance
- Added Settings UI page for easier configuration
- Configurable maintenance start/end times with timezone support

### Version 18.0.2.0.0
- Added Docker container version checking via SSH
- Added email alerts for health status changes
- Added response time threshold configuration
- Improved dashboard with color-coded cards

### Version 18.0.1.0.0
- Initial release for Odoo 18
- Core service management
- Version tracking with automatic checks
- Health monitoring
- Storage alerts
- Email digests
- Dashboard KPIs

## Contributing

Contributions are welcome! Please:
1. Fork the repository
2. Create a feature branch
3. Submit a pull request with a clear description


## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `hosting.license.import.wizard`
- `hosting.service.disconnect.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## License

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2029-01-01, this version converts automatically to
  **LGPL-3.0-or-later**.

## Support

For support, please contact Les services de consultation Blue Fox, Inc. or open an issue in the repository.
