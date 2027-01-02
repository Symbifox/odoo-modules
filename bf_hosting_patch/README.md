# Hosting — System updates (`bf_hosting_patch`)

Tracks the update state of every machine in a fleet: pending packages, kernel,
pending reboot, the auto-updater's *mode*, disk headroom and end of support —
then applies updates on command, from a queue the machines poll.

A satellite of `hosting_management`. It lives on `hosting.endpoint`, which
already carries the fleet inventory.

## The rule everything else follows

> **A missing report is an alert, never a silence.**

A machine that stops talking flips to `stale` after 48 hours and surfaces just
like a machine two hundred packages behind. A package count is therefore never
shown without the date of the report that produced it: a "0 packages" from three
weeks ago must not read like a "0 packages" from today.

The rule comes from three mechanisms that all reported "everything is fine"
while measuring nothing: `unattended-upgrades` writing "No packages found that
can be upgraded" with eight packages waiting outside its allowed origins,
`dnf5-automatic` stopping at "Packages downloaded", and a Docker version
collector returning "0 checked" inside a `WARNING` nobody reads.

The same idea runs through the code. When a package manager fails — a broken
repository, a held `dpkg` lock — the agent reports **"count unknown"** rather
than an empty list that would read as zero. A machine must not go green by
failing to measure.

The same holds for the security count. On dnf, the agent reads the security
advisories (`updateinfo list --security`), reduces each package they name to
`name.arch` and matches it exactly against the pending list. If the advisories
cannot be read, or if advisories exist but none of them matches a pending
package (a sign that the output format changed again), the count is reported
as unknown rather than as zero security packages. Agent 1.1.1 fixes a reading
that took the last column of each advisory line: dnf5 ends that line with a
two-word date, so no package ever matched and every Fedora machine reported
zero security updates.

## The shape of the link: the machine talks, the centre listens

Odoo has **no** path to the machines, and wants none. A `symbifox-hostd` agent
reports locally and POSTs with a revocable bearer token.

What that solves: NAT (a containerised Odoo often cannot even reach its own host
by its public name), the roaming laptop that is only reachable while it is
awake, and the attack surface — a compromised Odoo does not hold an SSH key to
the whole fleet.

The token authenticates **a machine**, never a person. It can only file a report
against the record it names: **the agent cannot create a fleet record**, only
fill one a human created.

## Machine, or installation?

A dual-boot laptop has **one** `/etc/machine-id` per operating system, so the
machine-id identifies the *installation*, not the machine. The model splits in
two:

- `hosting.endpoint` describes the **machine** — serial, warranty, purchase,
  licence seats, and the DMI board UUID read once at enrolment (it is root-only,
  and it never changes).
- `bf.patch.system` describes an **installation** — its machine-id, kernel,
  package manager, pending packages, end of support, agent and token.

A machine's state is the **worst** of its systems. One whose Linux side is up to
date and whose Windows side is silent is not "up to date": it is silent. That is
the only aggregate that hides nothing.

## The seven readings that pay off daily

| Field | Why this one |
|---|---|
| `machine_id` | `/etc/machine-id`. The hostname lies, this does not. A uniqueness constraint stops duplicates re-forming and makes enrolment idempotent. |
| `auto_update_mode` | The **mode**, never the presence. A machine can have an auto-updater configured and still apply nothing; a boolean would answer "yes" and be misleading. |
| `reboot_pending_since` | A boolean sorts nothing, a date does. Read, never inferred: `/var/run/reboot-required` on Debian and Ubuntu, `dnf needs-restarting -r` on Fedora, a kernel comparison on Arch. |
| `kernel_running` / `kernel_installed` | Two distinct fields. The gap between them is what reveals a reboot owed for days. |
| `disk_root_pct` / `disk_boot_pct` | A `/` at 92 % is the most ordinary way to fail an update halfway. The percentage follows `df`'s convention, so it matches what a human sees in a terminal. |
| `os_support_end` | **Read from the machine**, never guessed: `SUPPORT_END` in `os-release` on Fedora, `distro-info` on Ubuntu. A rolling release has no date, and that absence is the information. |
| `hosted_service_count` | The blast radius. Rebooting a machine carrying seventy services and one carrying two are not the same gesture. |

Plus `pending_delta`: "3 more than yesterday" reads better than "153".

## Applying updates on command

Odoo pushes nothing. It drops an order into `bf.patch.job`, and the agent picks
it up on its next poll — so a machine that is switched off does not miss the
order, it takes it on waking.

**Three consents, and all three are required:**

1. An identified human creates the order in Odoo (`requested_by`).
2. The server refuses to hand it over unless the machine's last report says
   `apply_allowed`.
3. The agent refuses to run it unless the consent file exists on the machine
   (`/etc/symbifox/apply-allowed` on Linux, `C:\ProgramData\Symbifox\apply-allowed`
   on Windows), whatever the server answered.

Only the third really matters: it is **local**, placed by hand, and revoked
without going through Odoo. A compromised Odoo cannot brick a laptop. The first
two exist so an operational mistake is caught before it reaches a machine.

An order carries a scope (`security`, `all`, `named`, `reboot`), an optional
package list, a reboot policy (`never`, `if_required`, `always`) and an optional
start window.
The server stops offering an unclaimed order after 7 days; the agent refuses to
run one older than 24 hours — a machine woken after three weeks must not apply a
decision taken in another world.

**Refusals are explicit rather than reinterpreted.** On Arch, a `security` scope
is refused because the repositories carry no security channel: quietly applying
"everything" instead would be doing something other than what was asked. A
`named` scope is refused there too, since partial upgrades break dependencies.
Doing nothing and saying so beats doing something else in silence.

**Package names are checked on both sides (v18.0.4.7.1).** A name ends up as an
argument to apt-get, dnf, pacman or winget. One that starts with a dash, or
carries a space or a quote, would become an *option* of the package manager:
`-oDPkg::Pre-Invoke::=…` makes apt-get run a command as root, and
`a" "--override" "…` lets winget pick the installer's arguments, run as SYSTEM.
A name must be a KB number or start with a letter or a digit followed only by
letters, digits and `. _ + : @ ~ -`, and must not end with a dash (`package-`
makes apt-get *remove* the package, even under `--only-upgrade`). The server refuses anything else when the
order is created, and each agent refuses it again on its own side (exit code 76),
since a compromised server never goes through the model's constraint. An order
that names no target machine is refused too (exit code 78).

### Rebooting on its own

The `reboot` scope touches no package at all. It exists because asking for a
reboot by grafting it onto an update you did not want would be doing two things
to obtain one.

A reboot-only order **must** say when to reboot: `always`, or `if_required`.
`never` is refused at validation, because it is the right default for an update
and the worst one here — the order would go out, the machine would take it,
report `done`, and nothing would happen. A success that did nothing is worse
than a refusal.

With `if_required`, a machine that is not asking for a reboot reports back
straight away, says so in as many words, and stays up.

### The report says when consent existed

Each reading now records whether `/etc/symbifox/apply-allowed` was present on
the machine at that moment. The consent itself was already enforced; what the
history adds is the ability to say **when** it was given, and when it was
withdrawn.

And a refusal counts as a withdrawal, immediately. When an agent turns an order
down because the file is gone, the record stops saying "remote application
allowed" there and then, instead of waiting for the next daily report — up to
24 hours of a green light that was no longer true. The first report that finds
the file back sets it again.

### Counters are never quietly rejuvenated

An applied order does not refresh the package counts: the agent reports the
*outcome of the order*, not a reading. The module refuses to subtract a guess
from the last count — that is the very lie it exists to prevent — so it says so
instead: a record whose last successful order is newer than its last reading
carries the date of that order, and the form warns that the figures below it are
older. A recent agent files a fresh reading right after applying, which closes
the gap in seconds; an older agent leaves it open until the next daily run, and
the warning is what tells you which situation you are in.

## Installing the agent on a machine

1. Create (or open) the machine's record in **Hosting → Fleet**.
2. **Updates** tab → *Generate an enrolment code*. It is good for 30 minutes and
   for **one** system — a dual-boot laptop needs two, one per side.
3. On the machine, as root:

```sh
./agent/install.sh https://odoo.example.com THE-CODE
```

The installer drops `symbifox-hostd`, its unit and timer, exchanges the code for
a token, and files a first report. Remote application stays closed until
`/etc/symbifox/apply-allowed` exists; create it by hand, then enable
`symbifox-hostd-poll.timer`.

Requirements: `python3` and nothing else. The agent uses only the standard
library, listens on no port, and does not run continuously.

### On Windows (v18.0.4.7.0)

Same steps 1 and 2, then, in a PowerShell window opened **as administrator**,
from the `agent` folder copied to the machine:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Url https://odoo.example.com -Code THE-CODE
```

The agent is `symbifox-hostd.ps1` (PowerShell 5.1, shipped with Windows, no
dependency). The installer puts it in `C:\ProgramData\Symbifox` and **locks that
folder** to SYSTEM and Administrators: by default ProgramData lets an ordinary
account create files there, which would let it replace an agent that runs as
SYSTEM, or drop the consent file in the administrator's place. It registers two
scheduled tasks running as SYSTEM: `\Symbifox\Relevé` (daily at noon and at
startup) and `\Symbifox\Interrogation` (every 5 minutes, enabled only if consent
already exists). The installer files the first report through the scheduled
task, not through a bare command, so a report that only fails as SYSTEM shows up
at install time.

What differs from Linux:

- **Two sources.** Windows Update for the system, winget for applications. The
  security count comes **only** from Windows Update: winget knows nothing about
  security. If either source does not answer, the count is unknown, never zero.
- **End of support is always "Unknown".** Windows does not publish it on the
  machine, and the module hard-codes no date.
- **A "Security only" job touches no application.** To update applications, ask
  for all updates. In the "Named packages" scope, a KB number targets Windows
  Update and a winget identifier targets an application.
- **Consent** is `C:\ProgramData\Symbifox\apply-allowed`, and it is refused if
  the folder lets an ordinary account write to it, is not owned by SYSTEM or
  Administrators, or is a link. Since v18.0.4.7.1 the installer creates the
  folder with its permissions in a single call, so it is never open, even for an
  instant. It refuses a folder that already exists and is a junction, is owned
  by another account (which would stay in control of its files), or lets
  ordinary accounts write to it: nothing in such a folder can be trusted, so it
  asks for the folder to be deleted rather than repairing it. The scheduled
  tasks call `cmd.exe` and PowerShell by their absolute paths, with no working
  directory.
- **Reboot** comes with two minutes' notice (`shutdown /r /t 120`): a
  workstation has someone sitting in front of it.
- **Applications seen as SYSTEM.** Running as SYSTEM, winget sees the
  applications installed for the whole machine, not those a user installed for
  themselves alone. The report says so in its auto-update detail rather than
  passing off a zero as "up to date".

On upgrade to 18.0.4.7.0, the French help texts that named only the Linux
consent path are replaced, unless they were edited by hand.

## What the report does not do

Reporting is **strictly read-only**: `apt list --upgradable`, `dnf check-update`,
`checkupdates`, `uname -r`, a `df`, reading `/etc/os-release`. None of these
change the machine, and none needs privileges.

⚠️ The reporting unit is sandboxed (`ProtectSystem=full`), the applying unit is
**not** — installing packages writes to `/usr` and `/var`, and a stricter
sandbox would make `dpkg` fail in a way that looks like an unreachable
repository. What holds the line there is the consent file, not the sandbox.

## The home-page tile

A fleet card (*Parc informatique*) joins the "Modules" row of the `bf_home`
home page, right after the Hosting card. Four numbers, not
a chart: systems silent for 48 hours, systems whose package count is unknown,
systems with security fixes pending, systems waiting for a reboot. The first two come first, because they are
the ones saying that nobody is measuring.

The footer always carries the time of the latest report, in the viewer's time
zone, and says so plainly when there is none: a zero without a date reads like a
zero from today. Each line opens the systems filtered on its state, and its
number counts exactly that list; the card itself opens the systems that need a
look.

Someone without hosting access does not see the card at all. A collector that
fails keeps the card in place and says its data is unavailable, following the
`bf_home` contract, instead of letting it vanish.

From `bf_home` 18.0.3.0.0 on, each reader can move or hide the card from the home screen's **Customize**: its block carries the key `tile_hosting_patch`.

## Machine schedules in the hosting readers

A maintenance schedule that targets a machine has no hosting service, and the
base module's readers (dashboard counters, weekly digest, due and overdue
lists, mobile alerts) used to keep only schedules whose service is active: a
week-old security patch on a machine never showed up in them. Since 18.0.4.5.0
the module extends the base module's `_target_active_domain()` hook, so a
schedule counts when its service is active **or** its machine is neither
archived nor retired, and `_target_display()` names the machine where the digest
used to leave the service cell empty. Requires `hosting_management` 18.0.2.57.0
or later, which introduced both hooks.

## Cadence

| Gesture | Cadence |
|---|---|
| Report | daily, plus on boot, spread over 15 minutes |
| Poll for orders | every minute (only where consent exists) |
| Flip to `stale` | 48 h without a report (cron every 4 h) |
| Purge reports | 90 days |
| Expire unclaimed orders | 7 days |

## API

```
POST /symbifox/patch/v1/enrol    {code, machine_id}    -> {token}
POST /symbifox/patch/v1/report   Bearer <token>        -> files a report
GET  /symbifox/patch/v1/ping     Bearer <token>        -> the link is alive
POST /symbifox/patch/v1/poll     Bearer <token>        -> "anything for me?"
POST /symbifox/patch/v1/result   Bearer <token>        -> outcome of an order
```

Any value outside the controller's field table is ignored silently: the agent may
run ahead of the server without breaking it. An unknown selection value falls
back to "unknown", which is the truth, rather than raising. An order's result can
only be filed by the system that owns it, and a terminal state is never reopened.

## Tests

```sh
odoo -d <db> -u bf_hosting_patch --test-enable --test-tags=/bf_hosting_patch \
     --stop-after-init --db-filter='^<db>$' --http-port=8169
```

117 tests, weighted towards the unhappy paths: missing token, revoked token,
unreadable body, oversized body, invented selection value, duplicate machine-id,
a hardware UUID already carried by another record (archived ones included), the
flip to `stale` as time passes with nothing written, an order handed to the
wrong machine, an order without local consent, a refusal that must withdraw the
consent, counters left behind by an applied order, a terminal state an agent
tries to rewrite, a package name that would smuggle in an option or end with a
dash, and the Linux agent refusing such a name, or an order with no target, without running anything. On the Windows side: a winget report accepted end to end, a
silent source that leaves the machine blind, the two sides of a dual boot kept on
one record, the same hardware refused on another record, and the translation
migration that replaces shipped French but never a hand edit. The Windows agent has
its own tests in `agent/essais/`: the winget parser, run against raw captured
output, and the refusals (an option disguised as a package name, a quote handed
to winget, an order with no target or meant for another machine).
On the tile side: the template anchor replayed against `bf_home`'s own template,
the user without access who must neither see the card nor read a failure,
per-client isolation of the counters, and each number matching the list its
click opens.
On the readers' side: every reader of the base module, called directly, must
count a machine schedule and leave out an archived or retired machine and a
service that is not active.

## Languages (v18.0.4.6.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The notes the module writes with nobody behind them are written for their readers: the enrolment note left by the agent, the note on a system gone silent and the expiry of a job no agent ran use the language of the company (the hosting team), else English; they used to take the language of OdooBot or of the agent's public request. The maintenance activity note is written in the language of the person it is assigned to; its type and frequency come from `hosting_management` and follow that module's own source. A job's stored name carries its scope in the language of whoever creates it. The agent's protocol messages (the JSON errors read by `symbifox-hostd`) are unchanged. On upgrade, the three scheduled actions are renamed unless their names were edited by hand.

## Changelog

- **18.0.4.7.3**: a report sent by an agent survives Odoo's retry. After a concurrency conflict
  Odoo replays the request, and a body read without cache came back empty on the replay: the
  agent got a 400 and the reading was lost. The body is now read with cache, and a test replays
  a report after a simulated serialization failure.

## Licence

LGPL-3.0-or-later. See `LICENSE`.
