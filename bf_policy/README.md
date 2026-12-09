# Symbifox — Blue Fox OS Policy (`bf_policy`)

Manage a fleet of **Blue Fox OS** workstations from Odoo 18. This module is the
group-policy plane of Blue Fox OS, an immutable Fedora Kinoite desktop image:
one Odoo record per company describes how its machines are installed, who may
install them, how people sign in, and what their session looks like. Machines
fetch that policy as JSON at install time, then keep following it on their own.

Think of it as a GPO for Linux desktops, where the console is the Odoo your
organisation already runs.

## Why

Installing a workstation by hand means retyping the same answers every time:
keyboard, language, timezone, disk encryption, directory login, the apps and
bookmarks people expect. It also means that once a machine is installed, a
change of policy only reaches it if someone re-does the work. Here the answers
live in Odoo, next to the people and companies they apply to, and a machine
asks for them itself.

## What a policy covers

- **Who may provision a machine**: any authenticated user, members of chosen
  groups, or an explicit list of users (menu-driven, nothing hard-coded).
- **Install**: locale, console keymap and desktop (XKB) layout, variant and
  options, timezone (the person's own Odoo timezone wins over the company
  default), hostname pattern (`bf-{username}`), root locked or enabled.
- **Sign-in**: local accounts, or the Linux seat bound to your identity provider
  through an Authentik LDAP outpost (sssd), with offline login and its expiry,
  MFA requirement, auto-lock delay, and an optional local break-glass account.
- **Disk**: btrfs on LUKS, optional TPM2 auto-unlock (the passphrase is always
  kept as a recovery method), and optional **passphrase escrow** (see below).
- **Session**: accent colour, wallpaper, Nextcloud/WebDAV mounts, pinned web
  apps, 12 h / 24 h clock with a second clock when the person works in another
  timezone than the company, and the person's photo on the login screen.
- **Applications**: Flatpak apps to add to, or remove from, the base image,
  picked from a Flathub catalogue that the module can synchronise on demand
  (about 3,300 desktop apps, filtered by default to a short recommended list).
- **Browser**: extensions forced into Brave, per company and per person — from
  the Chrome Web Store, or Symbifox's own extensions served by this module.
- **Services**: the Nextcloud instance and OIDC client used to mint a Nextcloud
  app password during installation, so the first boot does not ask the person
  to sign in a second time.

Per-person overrides sit on top of the company defaults; a removal always wins
over an addition.

## How machines talk to it

| Route | Auth | Purpose |
|---|---|---|
| `GET /api/v1/policy/me` | OIDC bearer (Authentik userinfo) | Merged policy for the person installing |
| `POST /api/v1/policy/enroll` | Same bearer, during installation | Gives the machine an identity of its own and, if enabled, escrows the disk passphrase |
| `GET /api/v1/policy/machine` | Per-machine secret | Lets an installed machine re-fetch its policy on a timer, with nobody present; while a departure order waits, returns that order instead |
| `POST /api/v1/policy/departure-done` | Per-machine secret | The machine reports on a departure order: `done`, `failed` or `refused` |
| `GET /bf_policy/extensions/update.xml` | Public | Chromium update manifest for the extensions this module serves |

The payload schema is in `static/schema/policy.v2.json`; a departure order
travels in a payload of its own, `static/schema/order.v1.json`. Several tenants can
share one database: a request is routed to the company whose domain matches the
host it arrives on, and an unknown host is refused rather than served another
tenant's policy.

### Machine identity

At install time, while the operator's bearer token is still valid, the
installer enrols the machine and receives a secret that Odoo returns exactly
once and stores only as a SHA-256 digest. That secret can read that machine's
policy and nothing else — it opens no Odoo session. Revoking a machine (Policy ›
Machines) cuts it off at its next sync and blocks re-enrolment under the same
identity; authorisation is re-checked on every sync, so removing someone from
the authorised group also stops their machines from updating.

### Disk passphrase escrow

When enabled, the installer draws the LUKS passphrase itself and deposits it
during enrolment, instead of a person typing one nobody records.

- It is encrypted with a Fernet key read from the environment
  (`BF_POLICY_ESCROW_KEY`) or `odoo.conf` (`bf_policy_escrow_key`), **never from
  the database**: a stolen dump opens no disk. Losing that key loses the escrow.
- Reading a passphrase back requires a dedicated group, *Blue Fox OS — Peut
  révéler les phrases de passe de disque*, which system administrators do **not**
  get implicitly. Every reveal is counted, timestamped and attributed on the
  machine record.
- It fails closed: with no key configured, the deposit is refused and the
  installer falls back to a typed passphrase. A disk is never sealed with a
  passphrase nobody holds.

The LDAP service-account password uses the same key and is write-only in the
form.

### Second factor at enrolment, and the tenant's services

With *MFA required to enrol a machine* on, `/me` and `/enroll` refuse (403
"second factor required") a token whose `amr` claim lacks `mfa`, before any
machine record or escrow is written; the installer then installs a standalone,
unmanaged machine. Re-syncs are not concerned: nobody is present. Each machine
records the `amr` it was enrolled with.

The policy also serves `services.{nextcloud, vaultwarden, authentik, odoo}.url`
(https only, `""` otherwise) and `org.name`, so a machine reaches its own
organisation's services rather than those baked into the image. The vault
address lives on the org (`vault_url`). Auto-lock is bounded to 0–1440 minutes,
0 meaning not enforced.

### Departure of the person: lock or wipe

Revoking a machine never touched its disk, and its cached password stayed valid
offline for `offline_max_days`. A machine record can now carry an **order**:

- **Lock**: purge the credential cache, which closes the offline window at once
  and leaves the disk untouched. On a shared machine the order can target only
  the person leaving (it then invalidates their cache instead of closing the
  window for everyone).
- **Wipe**: destroy the LUKS keyslots and reboot. Once rebooted, the volume no
  longer opens with any known passphrase; no sector is rewritten.

How it travels. While an order waits, `/api/v1/policy/machine` answers with a
payload of its own (`bf-policy/order-v1`) carrying only the order, whether the
person is still authorised or not; the regular `bf-policy/v2` policy never
carries it, because it would land in a world-readable file on the machine. An
agent that does not know that schema writes nothing and says so, instead of
ignoring the order with a green unit. The machine answers on
`/api/v1/policy/departure-done` with `done`, `failed` (it will retry) or
`refused` (its own guard refused, most often because the order does not name
this machine).

What it takes to post one.

- A dedicated group, *Blue Fox OS — Peut ordonner le depart d'un poste*, which
  system administration does **not** imply. Outside the confirmation screen,
  `write` refuses every order field.
- The screen asks for the hostname to be retyped and shows the machine UUID and
  the organisation next to it. Author, time and reason stay on the record; the
  reason is never served to the machine.
- The machine announces what its agent can do at every sync
  (`X-BFOS-Capabilities`); the screen **refuses** to post an order on a machine
  whose last sync did not announce `departure`, unless one deliberately ticks
  *Poser quand meme, j'assume*.
- The order travels before the revocation, never after: *Revoke* refuses a
  machine carrying an undelivered order, and only a confirmed wipe archives the
  record.

What it does not promise. A machine that never comes back online is never
wiped, nor is one whose agent cannot read an order. A confirmed wipe is the
machine's word: the escrowed passphrase is only flagged for removal, and a
person drops it (*Constater le disque et retirer le sequestre*) after looking
at the disk. A `done` whose detail starts with
`INCOMPLET` (an encrypted volume of the machine's own was left intact) is shown
as such; the record is archived like any wiped machine, and a new order can
be posted once it is reactivated. Deleting a `res.users` or a
`bf.policy.org` row removes its machine records in cascade, order included:
archive a person who leaves, do not delete them. At-rest encryption remains the
real answer; the wipe is one belt more.

## Authorization model / Security

- **Who may provision.** Each org chooses a mode (*any internal user*, *listed
  groups*, …). Whatever the mode, portal users, archived users and users outside
  the org's company are refused. New orgs default to *groups*, which authorises
  nobody until groups are chosen; existing orgs keep the mode they had. The same
  check is replayed at every machine sync.
- **Identity mapping.** A bearer token is mapped to an Odoo user through **one**
  configurable userinfo claim (*Identity claim*: `email`, `preferred_username`
  or `sub`), matched exactly (case-insensitively) against the user's login and
  nothing else. No match, or more than one, is a refusal. An Odoo browser
  session does not open `/me` or `/enroll`. Optionally, *Require install client
  in token* also checks that the access token was issued to the installer's
  OIDC client (needs JWT access tokens).
- **Enrolment.** A machine already enrolled for another user or another org
  cannot be re-enrolled (HTTP 409): knowing a machine's UUID is not enough to
  take it over, rotate its secret or replace its escrowed passphrase. An
  escrowed passphrase is never overwritten, not even by its owner.
- **Counted reveal.** A disk passphrase can only be read through the *Reveal*
  button on the machine record, which counts, timestamps and attributes the
  read. The reveal screen is visible only to the person who opened it, for five
  minutes; after that, pressing the button again is required (and counted).
- **No RPC on service methods.** Service methods such as the authorisation
  check and the policy builder are private: they cannot be called through
  `/web/dataset/call_kw`.
- **Conformance reports have no writers.** Nobody holds `create` or `write` on
  `bf.policy.browser.profile` or `bf.policy.extension.state`: an internal user
  may read their own rows and delete their own profile, nothing else. The two
  report methods are the only writers, they write in `sudo` and they take the
  owner from the session, never from the payload — so a forged RPC call cannot
  file a profile under a colleague's name. Odoo checks a write rule against the
  state BEFORE the write and never re-checks it after, so a write right here
  would have let an employee move their own row onto someone else; removing the
  right is what closes it.
- **Departure orders need the guardian right.** The order fields are behind a
  `groups=` like the escrowed passphrase, and `write` refuses them outside the
  confirmation screen. A `groups=` hides reading and writing a column, not
  `search` or `read_group`: a system administrator without the right can still
  find which machines carry an order. The guardian right is granted on top of
  system administration, never instead of it.
- **LDAP bind password** is only served to orgs whose sign-in mode is sssd/LDAP,
  and then to every authorised installer and enrolled machine of that org (the
  machine needs it for `sssd.conf`): give that directory service account
  read-only rights.

## Requirements

- Odoo 18.0 (Community or Enterprise); depends on `base`, `web` and `mail`
  (a refused departure report is kept as a note on the machine record).
- Python `cryptography` for the escrow and the LDAP bind password (Odoo already
  ships it).
- An OIDC identity provider exposing a userinfo endpoint and the device
  authorisation grant (built and tested against Authentik), and an LDAP outpost
  if you use directory sign-in.
- Workstations running Blue Fox OS. The OS image and its installer are
  maintained separately and are not part of this repository; this module is the
  server side they talk to.
- Companion module: [`bf_zerotouch_install`](../bf_zerotouch_install) serves the
  kickstart that starts the whole flow from the installer's boot menu.

## Configuration

1. Install the module; the **Policy** menu appears for system administrators.
2. Create one **Org Defaults** record per company: domain, identity-provider
   endpoints, sign-in mode, disk and session defaults.
3. To use passphrase escrow, set `BF_POLICY_ESCROW_KEY` (generate it with
   `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`),
   restart Odoo, tick *Escrow disk passphrase*, and grant the reveal group to
   the few people who should hold it. Back the key up outside the database.
4. Optionally add **User Overrides** for people who need something different.

## Browser extensions shipped with the module

`static/extensions/` carries two signed CRX3 packages, *Symbifox Signets*
(company, team and personal bookmarks) and *Symbifox Tokens* (one-time codes,
companion of `bf_otp`). They are Symbifox's own extensions, built from sources
kept outside this repository. Brave only accepts forced off-store extensions on
Linux, which is why this catalogue targets Blue Fox OS machines.

`static/extensions/index.json` names the version of each package, and
`/bf_policy/extensions/update.xml` is what a machine polls. A version served
there must always go UP: Brave replaces an installed extension only when the
catalogue announces a higher one, so republishing changed bytes under the same
version reaches no machine at all. The catalogue currently serves *Symbifox
Signets* 0.5.5 and *Symbifox Tokens* 1.3.0.

*Symbifox Signets* 0.5.5 reports extension conformance, and it speaks to
`bf_bookmarks` 18.0.1.7.0 or later (browser tree and confirmed changes): update
`bf_bookmarks` before machines poll this catalogue, or their bookmark
synchronisation stops.

## Extension conformance

The policy installs what an organisation enforces; conformance is the other
half, which says whether a workstation really carries it. It is **reporting
only, and nothing is ever blocked**:

- The server names the identifiers to check (`conformite_a_verifier`), so the
  browser is never asked for the list of everything installed — that list is
  very telling (passwords, VPN, health, politics) and on a client workstation
  collecting it would be personal data, with notice and register.
- The browser answers with one of four words per identifier: present and
  enabled, present but disabled, absent, or not reported. "Not reported" is not
  "absent": a truncated report, a catalogue that grew between question and
  answer, or a browser that could not answer says nothing about an extension,
  and it is counted on its own.
- On the way back (`conformite_rapporter`) the server DROPS any identifier that
  is not in the catalogue enforced for that person, so neither a modified
  extension nor a forged call can file anything else.
- Nothing is blocked, for anyone. The policy served to a machine carries
  `ExtensionInstallForcelist` only — no blocklist, no allowlist — and an
  administrator, like anybody else, installs whatever they want. A test holds
  that property.
- Reporting is opt-in: it is turned on by a gesture in the companion extension,
  which is also where the browser permission is requested. Turning it off
  deletes the profile and everything it carried, because a privacy feature that
  stops reporting while leaving its last snapshot in the database for ever is
  not off.

*Policy → Extension Conformance* lists the reported profiles, with a facet for
the ones to look at, one for the conformant ones and one for what was never
reported.

## Changelog

- **18.0.2.15.1** — Second factor at enrolment (`mfa` in the token's `amr`) and
  the tenant's own services served to machines (`services`, `org.name`,
  `vault_url`). Departure of the person: a lock or wipe order per machine, in a
  payload of its own (`order.v1.json`), posted through a confirmation screen by a
  dedicated guardian right, reported back on `/api/v1/policy/departure-done`,
  and refused on a machine whose agent has not announced it can read one.
  `bf.policy.machine` now inherits `mail.thread` (new dependency on `mail`). The
  catalogue serves *Symbifox Signets* 0.5.5, which reports conformance and needs
  `bf_bookmarks` 18.0.1.7.0 or later.
- **18.0.2.14.0** — Extension conformance: a browser profile can report the
  state of the extensions the policy enforces, and only those. Reporting is
  opt-in and nothing is ever blocked. Two new models, read-only for their owner,
  written only by the two report methods. New screen *Policy → Extension
  Conformance*. The three report methods work in `sudo`, so they refuse any
  external (portal) account at the door; the per-user override is resolved on the
  organisation's company, like the policy served to machines. The shipped
  *Symbifox Signets* package is unchanged: the build that reports needs a newer
  `bf_bookmarks` and goes out with it.
- **18.0.2.13.0** — Interface languages: the French labels of the machine
  record, the escrow screens and the org settings are now properly accented
  ("Révoquer", "Machines enrôlées", "Séquestre du disque"…), and the module
  ships an `en_CA` catalogue, so an English-speaking user sees the whole
  interface in English instead of the French source. The catalogue template
  (`bf_policy.pot`) is shipped too. No change to models, data or behaviour.
- **18.0.2.12.0** — Shared seats: a machine belongs to a person or to a seat
  profile (lab or loan), enforced in the database. The profile names the
  directory groups allowed to log in; a lent machine also opens to its
  borrowers, and a seat nobody may use is denied. The installer is kept as
  "enrolled by", not as the owner. The seat payload carries nobody's personal
  settings; the directory bind password follows the rules of `/me` and
  `/machine`.
- **18.0.2.11.2** — The org is chosen from the host Odoo itself kept: under
  `proxy_mode` the one ProxyFix folded in (the last X-Forwarded-Host hop), and
  without it the header's last hop, never the first one a client can write.
  `/machine` no longer returns the directory bind password: the periodic sync
  only rewrites the staged policy, which must stay without it.
- **18.0.2.11.1** — `/me` returns the directory bind password only to a token issued
  to the install client (`aud`/`azp` = the configured client id), even while the
  audience check is off; new organisations have the audience check on by default.
- **18.0.2.11.0** — Access hardening: portal, archived and out-of-company users
  refused in every provisioning mode and at every machine sync; new orgs default
  to group-based authorisation; bearer mapped to a user by one exact-match
  identity claim (ambiguity = refusal), optional token-audience check; no
  re-enrolment of a machine held by another user or org, and an escrowed
  passphrase is never overwritten; passphrase readable only through the counted
  Reveal button, by its opener, for five minutes; service methods private to
  RPC; LDAP bind password served in sssd mode only.

## Licence

Business Source License 1.1 — see [LICENSE](LICENSE). Each version converts to
LGPL-3.0-or-later on its Change Date (2030-12-09 for this version), or on the
fourth anniversary of its first public distribution, whichever comes first.
