# Mobile mail API — contract

Consumed by the **Odoo Inbox** Android app (the mail half of the two-tab
app; the client is not part of this repository).

Base URL: `<instance>/bf_email_management/mobile/v1`
All bodies JSON. Auth: `Authorization: Bearer <token>` on every call except
`/ping`, `/auth/start` and `/auth/exchange`.
Any auth failure → HTTP 401 `{"error":"unauthorized"}`.
Any malformed parameter → HTTP 400 `{"error":"<message>"}` — never a 500.

Sibling API: `bf_sms_archive` serves the SMS tab at
`<instance>/bf_sms_archive/mobile/v1`. The two are independent — separate
tokens, separate push registrations, separate installs.

---

## Thunderbird extension (11.71+)

### `GET /extension/open?header=<Message-ID>` (auth)
One round trip, three blocks:
```json
{"email": Message, "context": Context, "config": PanelConfig}
```
`header` is the RFC `Message-ID`, with or without angle brackets: Thunderbird
renders it bare, Odoo stores it wrapped, and both forms are searched. Never the
IMAP UID, which archiving leaves stale.

404 `{"error":"not_found"}` when no row of **the caller's own** mailbox carries
that header; 400 `{"error":"missing_header"}` when the parameter is empty.

`Context` = `{partner, linked, tasks[], invoices[], hour_bank, restricted[]}`.
A block the caller may not read is named in `restricted` and left empty: an
empty list and a forbidden list must not look alike.

`PanelConfig` = `{user_name, snooze_presets, routable_models, spawn_kinds,
target_search, target_models, dav}`, recomputed on every call. `dav` (11.97+)
is true when `bf_dav_server` is installed: the client may then offer calendars
and contacts through `/extension/dav`. `target_search`
(11.91+) is true when `bf_chatter_target` is installed: the client then files
through `/extension/targets` into any chatter model, and `target_models`
(`[{model, label}]`, the picker's priority models the caller can read) feeds its
filter menu. Older servers omit both keys: fall back to `routable_models` and
`/records`. `snooze_presets` carry ABSOLUTE `until_ms`: a client caching them
would offer "in 1 hour" for an hour already past.

### `GET /extension/identities` (auth)
The caller's sending identities, with the signature to apply to each:
```json
{"identities": [{"id": 4, "email": "…", "email_normalized": "…",
                 "name": "…", "signature_html": "<p>…</p>", "is_default": true}]}
```
Symbifox is the authority, the desktop follows: the extension matches on
`email_normalized` and copies `signature_html` into the Thunderbird identity
carrying that address.

Only **verified** and active identities are returned (`_usable_for`): an
unverified one would place, on the desktop, a signature for an address the
server refuses to send from. `signature_html` comes from `_signature_for`, so it
falls back to `res.users.signature` when the identity has none.

Since 11.85 each identity also carries `organization` and `reply_to` (empty
string when unset). Absent (older server) or empty: the workstation leaves its
own value alone; empty never means "erase". Only the identity's owner (or a
system administrator) can set them.

Separate from `/extension/open` on purpose: that one is called for every
displayed message, this one once at client startup. Merging them would ship an
8 KB signature on every panel opening, for data that does not change all day.

Nothing secret is returned: the model also carries `mail_server_id`, and an
outgoing server drags credentials along.

### `GET /extension/icon` (auth), 11.91+
The instance's square icon for the client's toolbar: `{"png": "<base64>",
"source": "favicon"|"logo"}`, a 128×128 PNG with transparent bands. The first
website of the caller's company gives its favicon, unless it is Odoo's stock
favicon; else the company logo, unless it is Odoo's stock logo. 404
`{"error":"no_icon"}` when the instance has nothing of its own: the client keeps
its default icon. Clients cache it (the extension: one day per origin).

### `GET /extension/targets?q=<text>[&model=<model>]` (auth), 11.91+
Where to file an email, the same search as the web reroute wizard
(`bf.chatter.target.search_targets`): every model with a chatter the caller can
write to. `q` also takes shortcuts (`task:22299`), `model,id` and a pasted Odoo
URL, resolved first under the group label "Exact reference".
```json
[{"model": "project.task", "model_label": "Task", "icon": "fa fa-tasks",
  "results": [{"id": 42, "name": "…", "detail": "…", "closed": false}]}]
```
`model` narrows to one model (exact reference, then `name_search`); 400
`{"error":"model_not_allowed"}` for a model without a chatter. 404 when
`bf_chatter_target` is not installed.

Everything else the extension does goes through the routes below (`/handle`,
`/snooze`, `/spawn`, `/route`, `/report`, `/records`, `/logout`), and "send to
Gen" through `bf_claude_chat`'s own `/mobile/v1/ask`, which already accepts this
module's device token.

### `GET` / `POST /extension/settings` (auth), 11.85+
The extension's own settings, per person, so a second workstation starts from
the first one's. `GET` → `{"settings": {…} | null, "updated_at": "…" | null}`.
`POST {"settings": {…}}` replaces them and returns the same shape: a flat object
of scalars (64 keys, `[a-z][a-z0-9_]{0,63}`, strings up to 500 characters), 8 KB at
most once serialised. A key that looks like a secret (token, password, API key)
is refused: 400 with a short code (`secret_key`, `too_large`, `bad_key`, …).

### `POST /extension/web_session` (auth), 11.85+
`{"ticket": "…", "path": "/bf_email_management/web_session", "expires_in": 60}`.
The workstation posts `ticket` (and an optional `next`, an `/odoo/…` path) as a
form to `path` from an extension page; the server burns the ticket in one SQL
statement and opens a web session for the device's user. 403 `{"error":
"disabled"}` when the instance setting is off (the default): open the ordinary
login page instead. Refused, always ending on the login page: an `Origin` that
is not an extension page (`moz-extension://` or `chrome-extension://`), an
expired or already used ticket, a revoked device. A browser where someone else
is already signed in keeps that session and simply opens `next`; the ticket is
burnt. The session ends with its device.

### `GET /extension/dav` (auth), 11.97+
What the device can offer for calendars and contacts, computed as the person
(never as the token's public user), with the same functions the DAV server uses:
```json
{"server": "https://odoo.example.com", "login": "jane@example.com",
 "caldav": "https://odoo.example.com/dav/calendars/7/",
 "carddav": "https://odoo.example.com/dav/addressbooks/7/",
 "calendars": ["Jane Doe"], "addressbooks": ["Contacts"],
 "key": {"exists": false, "created": false}}
```
Never returns the key itself. 404 `{"error":"dav_absent"}` without
`bf_dav_server`. Like the first PROPFIND, it creates the person's own calendar
and address book when they do not exist yet.

### `POST /extension/dav/key` (auth), 11.97+ `{"replace": false}`
Issues this device's API key of scope `dav` and returns it **once**, in clear,
with the same addresses plus `key` and `name`; the response carries
`Cache-Control: no-store`. 409 `{"error":"key_exists"}` when the device already
has one, unless `"replace": true`, which revokes the old key (the Thunderbird
using it stops syncing, so the extension asks first). 404 `dav_absent` without
`bf_dav_server`; a portal or inactive user is refused. One key per device at
most, and it is revoked with the device (sign-out, revocation, expiry,
deletion, the 90-day idle sweep).

### `POST /extension/resolve` (auth), 11.74+
Body: `{"headers": ["<id1@host>", "id2@host", …]}`, up to 200 Message-IDs,
the rest silently ignored. A read: nothing is marked read, nothing changes. POST
because it takes a list, which URL parameters would truncate silently.
```jsonc
{"emails": [{"header": "<id1@host>", "id": 12, "subject": "…", "status": "…",
             "direction": "in", "is_handled": false, "partner_name": "…",
             "overdue_invoices": 2, "overdue_tasks": null, "partial": true}],
 "snooze_presets": [...]}
```
Overdue items are counted once per customer. A count the caller may not read is
`null` with `partial: true`, never `0`. Only the caller's own mailbox is matched.
400 `{"error":"missing_headers"}` when `headers` is not a list.

### Pairing without a deep link: `GET /auth/start?mode=code&…`
`mode=code` drops the `redirect` requirement: the consent page's « Allow »
renders the pairing code for the person to copy instead of bouncing to a scheme.
For a desktop client there is nothing to bounce to (a Gecko extension's origin
is random per profile), and whitelisting `moz-extension://` wholesale would hand
a live code to any extension in that profile. PKCE and the CSRF token stay
mandatory; `redirect` is ignored when `mode=code` is present. Since 11.77.2
the code-mode consent page and the page showing the code warn to only copy
the code into an application one has just opened oneself, never at
someone's request.

---

## Browser extension

Badge and system notifications for Brave/Chrome and Firefox. Same device token and
pairing as the Thunderbird extension (`/auth/start?mode=code`). Counts on these routes
are **flat** (`grouped=false`): every gesture targets one message.

### `GET /extension/arrivals?since=<floor>&top=<highest cursor seen>&open=<id,id,…>&ext=<origin>` (auth)
```json
{"cursor": 5120, "reset": false, "items": [[5120, null], [4880, "2026-12-02 15:00:00"]],
 "total": 2, "truncated": false, "gone": [5101], "dnd": false, "odoo_popup": true,
 "frame": true, "counts": {…}}
```
Everything the **Odoo popup** would surface, within a **window of 2 days**, newest first:

* **new**: id above `since`, inserted in the window, incoming, unread, not handled,
  not muted, live account;
* **woken**: snooze expired in the window (`snooze_woken_at`, set by the snooze wake-up
  cron), incoming, not handled, not muted, live account, read or not — the Odoo popup
  calls these back too. The second element of the item is the wake-up time.

In **any folder**, not only the INBOX (a rule that files mail into a
`popup_sticky_folders` folder is the very case the popup is for), and only when
`bf.email.popup._mode_for(rec) != "none"` (account `popup_mode`, `popup_skip_bulk`, the
row's `bf_no_popup`).

* Why a window and not "after the highest id seen": ids are assigned at insert and
  become visible at commit; the IMAP cron syncs every account in one transaction, so a
  row can surface after rows with higher ids. Clients remember what they decided
  **longer than the window** (3 days) and de-duplicate on `id` (or `id@woken`).
* No `since`, or `since` or `top` above the mailbox's highest id (another or restored
  database): `reset: true`. The client keeps `cursor` as its floor: a freshly paired
  client never announces the whole inbox. `items` then holds what is already in the
  window above that floor (snoozes woken before pairing): learnt, not announced.
* Two caps of 500, one per kind (new, woken): a woken row keeps its old id and would
  otherwise be pushed out by newer ones. What the Odoo popup silences (`bf_no_popup`,
  account `popup_mode`, bulk on a `popup_skip_bulk` account) is filtered in SQL before
  the caps.
* Items come even during DND (`dnd: true`); clients hold them and summarise on exit.
* `truncated`: a 500-candidate cap was hit; `total` is then a lower bound.
* `odoo_popup`: the instance switch `bf_email.popup_enabled`. It does not filter
  anything here; clients use it to decide whether an Odoo tab already shows the popup.
* `gone`: among `open` (≤ 100 ids), those that no longer deserve a notification:
  handled, snoozed, muted, not the caller's, or read — except a row woken from its
  snooze within the window, which keeps its notification while read until handled.
* `ext` (optional): the extension's own origin, `chrome-extension://<32 letters a-p>` or
  `moz-extension://<uuid>`, matched in full. Kept on the device; that origin is then allowed in
  `frame-ancestors` (side panel showing the full inbox): on the web client for its
  owner's open session, and on the login page when it is loaded as a frame
  (`Sec-Fetch-Dest: iframe`). `frame:
  true` means the origin is in the list the caller's pages will carry; `false` otherwise
  (any other value, more than 20 newer origins, switch
  `bf_email_management.extension_frame` set to `0`). Only active devices of active
  internal users, seen within 90 days, count.

### `GET /extension/rows?ids=<id,id,…>&detail=discret|expediteur|extrait` (auth)
`{"rows": [Message + {"sticky": false, "color": "blue", "account_label": "…"}]}` for at
most 50 of the caller's rows that still surface; others are silently left out. `detail`
follows the client's display setting: `extrait` returns everything, `expediteur`
(default) drops `preview`, `discret` returns `{id, sticky}` only.

### `POST /extension/seen` (auth) `{"email_ids": [12]}`
The popup's « Vu »: `popup_mark_seen`. Writes nothing on the row; Odoo tabs drop their
toast. Not a list of integers, or another user's row → 400.

### `POST /extension/snooze` (auth) `{"email_id": 12}`
The popup's « Reporter »: `popup_snooze` with the account's `popup_snooze_minutes`.
Returns `{"email_id", "minutes", "until", "counts"}`. Already handled → 400 (snoozing it
would bring it back to the inbox when the snooze expires).

---

## Discovery

### `GET /ping` (public)
```json
{"ok": true, "module": "bf_email_management", "api": 1, "version": "18.0.6.8.0"}
```
The app probes both module APIs at instance-setup time to decide which tabs to
show. A connection error or non-200 means "this half isn't installed" — hide
the tab, don't fail the login.

---

## Auth — web-login capture

The app collects **no password**. It opens the Odoo web login in a Chrome
Custom Tab and captures a one-time code, then trades it for the durable token.
This inherits everything `/web/login` offers: password, SSO (Authentik,
SAML, OAuth…), MFA.

There is no `/login` route. Deliberately — see `models/bf_email_mobile_device.py`.

### Two-tab login: chain the legs in one browser session

1. App generates a random `state`, opens a Custom Tab to
   `<instance>/bf_sms_archive/mobile/v1/auth/start?redirect=<scheme>://auth&state=<state>`.
2. Deep link comes back with `code` (or `error`). App exchanges it.
3. App **immediately** opens the second leg in the same Custom Tab:
   `<instance>/bf_email_management/mobile/v1/auth/start?redirect=<scheme>://auth&state=<state2>`.
   The Odoo session cookie is already set, so `auth="user"` does **not** prompt
   again — the user sees one login, the app ends up with two tokens.
4. Store both tokens (EncryptedSharedPreferences), keyed by service.

A leg that comes back with `error=` disables that tab; it must not abort the
other leg.

### `GET /auth/start?redirect=&state=&device_name=` (auth=user)
Redirects (302) to `<redirect>?code=<one-time>&state=<state>`, or
`<redirect>?error=<reason>&state=<state>`.

| `error` | meaning |
|---|---|
| `no_access` | not an internal user |
| `no_mailbox` | no active `bf.email.account` — nothing to show |

A `redirect` not matching `bf_email_management.mobile_redirect_schemes` gets a
plain **400**, not a bounce: refusing to redirect is the whole point.

Codes are single-use with a 3-minute TTL.

> Werkzeug normalizes the Location header, so `redirect=odooinbox://auth` comes
> back as `odooinbox://auth/?code=…` — with a trailing slash on the path. The
> intent-filter must therefore declare `scheme` + `host` and **no** `android:path`,
> which matches any path. (This is what `bf_sms_archive`'s app already does; a
> `path="/auth"` constraint added later would silently stop matching.)

### `POST /auth/exchange`
Body: `{"code": "..."}`
```json
{"token": "...", "user_id": 2, "config": Config}
```
401 `{"error":"invalid_or_expired_code"}`.

## Auth — approved from another device (11.92+)

The new device has no session to offer. It asks for a short code, shows it, and polls; the person
types the code on a device already paired to this instance, or on `/bf_email_management/pair` in a
signed-in browser. Off unless the setting `bf_email.pairing_approval` is `1`; `GET /ping` says
`pairing_approval: true|false`.

### `POST /auth/device/start` (public) `{"device_name": "Thunderbird (linux)", "platform": "linux"}`

→ `{"user_code": "BCDF-GHJK", "device_code": "<43 chars>", "expires_in": 600, "interval": 5}`.
`user_code` uses twenty consonants (no vowel, no 0/O, no 1/I) and is typed in any case, with or
without the dash. Only a hash of `device_code` is stored. `403 disabled`; `429 too_many_requests`
past three live requests per IP address or thirty for the instance.

### `POST /auth/device/poll` (public) `{"device_code": "…"}`

Always 200 (except `403 disabled`) with `status`:
`pending`, `slow_down` (polled faster than `interval`), `expired`, `refused`, `invalid`
(unknown or already used), or `approved` with `token`, `user_id`, `config` exactly as
`/auth/exchange`. The token is handed out once; the next poll says `invalid`.

### `POST /auth/device/cancel` (public) `{"device_code": "…"}`

Always `{"ok": true}`. A pending request carrying this secret is deleted at once, so it no longer
counts against its IP address. Called by the new device on « Cancel », a new request, or leaving.

### `POST /auth/device/lookup` (auth) `{"user_code": "BCDF-GHJK"}`

→ `{"user_code", "device_name", "platform", "ip", "requested_at", "expires_in"}`, shown to the
person before they decide. `404 not_found` counts as a miss: five misses within ten minutes and this
device gets `429 too_many_attempts`, even for the right code.

### `POST /auth/device/approve` (auth) `{"user_code": "…", "decision": "allow"|"deny"}`

→ `{"ok": true, "decision", "device_name"}`. Same misses as `lookup`; `403 no_mailbox` when the
approving account has no active mailbox. The new device is created for the APPROVER's user and
records `approved_by_device_id`, `approved_via` (`device`|`web`) and `approval_ip`; the person is
notified (bell, and an email when they read notifications in Odoo). `400 bad_request` when
`decision` is missing or misspelled. `403 chain_refused`: a device that was itself paired this way
cannot approve. `403 approval_limit`: two approvals per approver per 24 h. In both cases the request
stays pending. Revoking a device (from the device list, through `/logout`, or by deletion) also
revokes the devices it approved and refuses its approvals not yet claimed; idle expiry does not. A
revoked device cannot be re-activated outside `sudo`. A web session opened by a device's token gets
`error=reauth_required` from `/auth/start` and `/auth/consent`: it cannot pair a new device that way.

### `GET|POST /bf_email_management/pair` (auth=user, CSRF)

The same for a signed-in browser: a form where the code is **typed** (a link carrying it would
make « click and approve » a one-gesture phishing), the request's details with a warning, then
Approve or Refuse. Misses are counted in the session, five per ten minutes. Portal users are
turned away before any lookup. A session opened by a device's token approves on behalf of that
device (recorded as such, same chain and per-day limits).

### `POST /logout` (auth)
Deactivates the device and clears its push endpoint. → `{"ok": true}`

---

## Bootstrap

### `GET /config` (auth) → `Config`
```jsonc
{
  "user_name": "Jane Doe",
  "tz": "America/Montreal",
  "signature": "",          // follows the server setting — see below
  "accounts": [{"id": 1, "name": "Work", "login": "jane@example.com",
                "aliases": "", "state": "connected",
                "color": "#29ABE2"}],   // company colour, else the notice colour; "" when none
  "counts": {"inbox": 12, "unread": 3, "snoozed": 2, "unrouted": 5,
             "by_account": {"1": {"inbox": 9, "unread": 2, "inbox_unread": 2,
                                  "snoozed": 2, "unrouted": 4}}},  // 18.0.11.36.1
  "snooze_presets": [{"key": "tonight", "label": "Ce soir (18 h)",
                      "until_ms": 1786831200000}],
  "routable_models": [{"model": "project.task", "label": "Tâche"}],
  "spawn_kinds": ["task", "ticket", "lead", "bill", "invoice", "expense"],
  "compose_api": 2,         // 11.37+; absent or 1 on older servers
  "identities": [...],      // 11.37+; verified sending addresses
  "recipient_groups": [...], // 11.37+
  "copies": true,           // 11.78+; absent on older servers
  "report_api": 1,          // 11.66+; absent on older servers
  "trash_api": 1,           // 11.82+; absent on older servers
  "noise_api": 1,           // 11.82+; absent on older servers
  "flag_api": 1             // 11.94+; absent on older servers
}
```
`counts.by_account` repeats the totals per mailbox (key: account id as text), for
the sections above a list filtered with `account_id`; the tab badge keeps the
overall totals, which are NOT the sum of the mailboxes (a thread that reached two
mailboxes counts once in each, once overall). Every response that carries
`counts` carries it.
`accounts` carries addressing only — never host/login/password. `color` is the
colour the desk inbox paints the mailbox with, as `#RRGGBB`: the company's
(`_brand_colour()`, 18.0.11.53.0), else the desk notification colour
(`popup_color`); empty when neither is set, and the app picks one.
`routable_models` and `spawn_kinds` are filtered to what this instance actually
has installed and the user may read, so the app can build its menus from the
response instead of hardcoding Odoo apps.
`snooze_presets` are already resolved in the user's timezone.
`copies` (18.0.11.78.0) says Cc and Bcc are installed; they come from the module
`bf_email_management_cc_bcc`. When it is `false`, the app hides both fields: a
send that carries one is **refused** (400), never sent without its copy, and
`GET /reply/prepare` puts the Cc of a reply-all in `to`. Absent on an older
instance: true.
`report_api` says the instance can report spam from the phone (**1**: file,
block the sender, file a complaint, and the spam/phishing choice). Absent on an
older instance: the app does not offer the gesture. What is offered for GIVEN
emails is asked from `POST /report/options`, since the Junk folder and the
authorities depend on the email's account and company, not on the instance.
`trash_api` (11.82) says the instance serves `POST /trash` and `can_trash` on
every `/threads` row. Absent: the app does not offer « Supprimer ».
`noise_api` (11.82) says the instance serves `POST /noise`. Absent: the app does
not offer « Bruit ».
`flag_api` (11.94) says the instance serves `POST /flag`. Absent: the app shows
the star without offering to touch it.

---

## Reading

### `GET /threads?filter=&search=&account_id=&offset=&limit=` (auth)
`filter` ∈ `inbox` (default) · `unread` · `snoozed` · `handled` · `sent` ·
`unrouted` · `all`. Unknown filter → 400.
Since 11.93, `unread` is the web inbox's « Non lus »: unread **incoming mail
still in the inbox** (same rows as `counts.inbox_unread`). It used to also count
muted threads and mail filed outside the server INBOX.
`limit` defaults to 25, clamped to 100.

```json
{"threads": [Thread], "has_more": true}
```
Newest activity first. One entry per conversation.

### `GET /conversation?thread_key=&load_images=` (auth)
Every message of a thread, oldest → newest. Threads longer than 60 messages are
truncated from the **old** end (`"truncated": true`).

The **last** message comes back `full` (body, headers, attachments) — opening a
thread to read what just arrived is the common case and shouldn't cost a second
round-trip. The others are previews; fetch `/message` when the user expands one.

```json
{"thread_key": "<root@x>", "subject": "…", "messages": [Message], "truncated": false}
```

### `GET /message?id=&load_images=` (auth) → `Message` (full)
Marks the message read as a side effect; the returned `status` already
reflects that.

### `POST /attachment/upload` (auth, multipart)
Stage one outbound file. Field name `file`; 25 MB per file, 25 MB total per send.
```json
{"ok": true, "attachment_id": 509, "name": "devis.pdf", "size": 84213, "mimetype": "application/pdf"}
```
400 `missing_file` / `empty_file`, 413 `too_large`.

Pass the ids to `/reply` or `/compose` as `attachment_ids`. They are **single-use
and device-scoped**: an id is only accepted from the device and user that
staged it, and only once — sending consumes it. Anything else, including a
valid `ir.attachment` id the user never uploaded, comes back
`Pièce jointe inconnue ou déjà envoyée.` That check is what stops `/reply`
from being a one-request export of every document in the database.

Unclaimed uploads are swept after 24 h.

### `GET /attachment?email_id=&idx=` (auth)
Streams the bytes. `idx` is the position in that message's own `attachments`
array — **not** an `ir.attachment` id. 404 when out of range, 413 past 25 MB.
`Cache-Control: private, no-store`.

---

## Counts

### `GET /counts?grouped=` (auth)
```json
{"counts": {"inbox": 5, "unread": 2, "snoozed": 1, "unrouted": 0}}
```
The badge numbers on their own, without a page of mail — cheap enough to re-read
on every pull-to-refresh, which is what the app does.

⚠️ **Counts follow `grouped`, because they count what the list *shows*.** With
folding on (the default) a conversation is one row and therefore counts once;
`grouped=0` counts messages, matching the flat view it serves. Sending the flag
on `/threads` but not here is what produced "Inbox · 6" over five rows.

The same flag is accepted on the three triage routes below and on
`POST /report`, so the numbers they return match the view the app is currently
in.

---

## Triage

All three return `{"ok": true, "counts": {…}}` with counts **already reflecting
the write** (the server flushes before recounting), so the app can set its
badges from the response instead of refetching `/config`.

| route | body |
|---|---|
| `POST /mark_read` | `{"email_ids": [12, 13], "grouped": true}`; with `grouped`, the thread's older unread incoming messages are marked read too (18.0.11.60.0) |
| `POST /handle` | `{"email_ids": [12], "handled": true, "grouped": true}` |
| `POST /snooze` | `{"email_ids": [12], "until_ms": 1786831200000, "grouped": true}` |
| `POST /trash` | `{"email_ids": [12], "grouped": true}` (11.82+) |
| `POST /noise` | `{"email_ids": [12], "grouped": true, "noise": true}` (11.82+) |

`grouped` is optional and defaults to `true`, so a client written before this
route existed keeps the behaviour it was built against.

**A grouped row stands for its thread (11.82+).** The app sends only the last
message of the row. With `grouped: true`, `/handle` (archive), `/snooze`,
`/trash` and `/noise` also take the thread's unhandled messages of the same
owner that are **in the inbox** (`_inbox_domain`) and **no newer** than the row
sent, bounded thread by thread: ingested before it (id), or older by date
except an unread incoming one. A message that arrived later, never seen, stays
and brings the thread back. `/handle` with `handled: false` (« Annuler »)
brings back what the gesture filed with the row: same thread, same filing
second (`handled_at`), same snooze, same state. What was filed earlier, at
another moment, stays filed. `grouped: false` touches only the messages sent.

`/trash` (« Supprimer ») is the desk « Corbeille »: the message goes to `Trash`
on the IMAP server and leaves every list; « Annuler » (`/handle` false, same
ids) brings it back to the INBOX. Nothing is deleted for good. **400** as soon
as a targeted message is filed on a record and, with `grouped: true`, as soon
as **one** message of the thread is (filed away or not): the message belongs
to the record. Each `/threads` row carries `can_trash`, the same judgement,
false on a handled row. Only what is in the inbox moves; nothing in the inbox
→ 400. Response: `{"ok": true, "counts": {…}, "trashed_ids": [12, 11]}`.

`/noise` is the web inbox's « Bruit » button: the mail joins the noise list,
reviewed on Monday at the desk, and leaves the inbox as through `/handle`. The
thread is widened like `/handle`; its received messages are marked and
everything leaves in one filing, so `/handle` with `handled: false` on the same
row undoes both the filing AND the mark. `noise: false` takes mail off the list
without putting it back. A batch with no received message → 400.
`counts.noise` counts the list (flat), and the `noise` filter of `/threads`
lists it.

`handled: true` runs the real archive path: the message moves to
`Archives/{YYYY}` **on the IMAP server** (per `bf.email.account.writeback_archive`)
and the row's open reminder activities are closed. `handled: false` restores it.
A snooze in the past → 400.

An IMAP write-back that fails (server unreachable) is logged and does **not**
fail the request — the Odoo-side state still moved.

### `POST /flag` (auth), 11.94+

`{"email_ids": [12], "flagged": true}` sets (or, with `false`, clears) the
`\Flagged` star on **the messages sent, never on their thread**: the app touches
the star of one message in the conversation. It is the desk gesture
(`_bf_poser_suivi`): the row changes at once, and its IMAP write-back follows
within seconds. A handed-over row (its account is not a mailbox of its owner)
keeps its star in Odoo only.

`flagged` is **required**: a JSON boolean, or one of the strings `"true"`,
`"1"`, `"yes"` / `"false"`, `"0"`, `"no"` (form encoding only knows strings;
accepted in JSON too). Missing, `null` or anything else → **400**, nothing moves
(a client that forgets it must not clear the star). Somebody else's message →
400. An id deleted in the meantime is skipped without error, as on the other
triage routes: it is then missing from `flagged`, and the app reloads the
thread. Response: `{"ok": true, "flagged": {"12": true}}`, the star of each
message after the gesture.

---

## Spam reports (11.66+)

### `POST /report/options` (auth)

Body: `{"email_ids": [12]}`. Changes nothing; POST because it takes a list.

```jsonc
{
  "ok": true,
  "count": 1,
  "senders": ["promo@spam.test"],  // ALL distinct addresses of the batch
  "junk_folder": "Junk",        // "": no known folder, nothing will move
  "phish_available": true,      // bf_security_awareness is installed
  "block_offered": true,        // an "always to Junk" rule is possible
                                //  (spam ONLY)
  "complaints_enabled": true,   // company allowed, complaints project set,
                                //  right (ACL) to create a task, AND a single email
  "authorities": {
    "spam":  [{"id": 1, "name": "Spam Reporting Centre",
               "channel": "email", "url": ""}],
    "phish": [{"id": 3, "name": "APWG", "channel": "email", "url": ""}]
  }
}
```

`senders` carries **every** distinct address of the batch, untruncated:
`POST /report` creates one rule **per address**, and the sheet must announce
everything it will sign for. They are the REAL addresses (parsed `From`), not
the display name's: `"service@paypal.com" <x@phish.example>` returns
`x@phish.example`, the address the rule will target. The list is bounded by the
number of emails (100 at most).

`junk_folder` is the Junk folder's name **per account**, joined by commas when
the batch spans accounts (`"Junk, Spam"` is possible). A batch mixing an account
with a folder and one without therefore returns a non-empty value although one
email will not move on the server: the app should say "filed" without promising
a specific folder for a batch.

`block_offered` only applies to **spam**. On phishing the server never creates a
rule (security removes the copies, and blocking would send the next exercises to
Junk): `block_sender` is then ignored, and the `POST /report` summary SAYS so.

⚠️ `complaints_enabled` true does not guarantee the complaint: a record rule on
`project.task` can still refuse the task to someone who is not a member of the
complaints project, and that refusal cancels the whole gesture (it can only be
measured after the write). The app shows the summary, or the 400.

Refusal: `{"ok": false, "blocked": "…"}` for an email filed on a record, a sent
email, or an email **already reported** ("Undo" puts it back in the inbox
before trying again). The same guards as the desk wizard (`_report_refus`), so
the sheet does not open on a gesture that would fail.

### `POST /report` (auth)

```jsonc
{"email_ids": [12], "kind": "spam",        // or "phish"
 "block_sender": true,                      // ignored on "phish"
 "authority_ids": [1],                      // ignored when complaints_enabled is false,
                                            //  like those of the other kind and
                                            //  those that do not exist
 "grouped": false}                          // optional, default `true`: see `counts`
```

```jsonc
{
  "ok": true,
  "message": "1 email(s) filed in Junk. 1 rule(s) created. 1 draft complaint(s): …",
  "ids": [12],
  "forms": [{"name": "FTC", "url": "https://reportfraud.ftc.gov/",
             "text": "…"}],                 // form-based authorities: text to paste
  "counts": {…}
}
```

The email goes to the **server's** Junk folder (no folder is ever created), the
rule is personal, and the complaint is a DRAFT on a task of the configured
project: nothing reaches an authority without "Send now". Undo: `POST /handle`
with `handled: false` on the same `ids`, that is `action_unhandle`, which
reverts the folder, the report and the visibility.

⚠️ "Undo" reverts ONLY that. The mailbox rule (`bf.email.rule`) created by
`block_sender` stays active, and the prepared complaint stays a draft on its
task (`mail.scheduled.message`); a phishing report handed to security stays
filed too. The rule is removed from the mailbox rules, the draft is discarded
from its task.

`counts` follows `grouped`, like `GET /counts` and the triage routes: badges
count what the view **shows**, one conversation per line when folding is on.

`message` is the summary to display **as is**: only it knows whether the folder
moved, the rule was born, the complaint is drafted, and, on phishing where
`block_sender` was asked, it says that no rule was created.

**400** refusals (`{"error": "…"}`, readable): the `/report/options` guards, an
unknown kind, and `kind: "phish"` when `phish_available` is false: phishing
reports need `bf_security_awareness`, without which the gesture would file a
phishing email as spam while answering `ok: true`.

## Sending

### `POST /reply` (auth)
```jsonc
{"email_id": 12, "mode": "reply",       // reply | reply_all | forward
 "body": "texte brut, \n\n = paragraphe",
 "to": ["a@b.c"],            // optional; REQUIRED for forward
 "cc": ["d@e.f"],            // optional
 "attachment_ids": [509],    // optional; from /attachment/upload
 "client_token": "uuid",     // optional; see "Sending twice" below
 // 18.0.11.37.0, all optional:
 "bcc": ["g@h.i"],
 "subject": "Reworded subject",    // empty ⇒ "Re: …" / "Fwd: …"
 "identity_id": 5,                 // absent ⇒ the mailbox that received it
 "scheduled_ms": 1789646400000}    // schedule instead of sending
```
→ `{"ok": true, "email_id": 12, "thread_key": "…"}`, plus
`"scheduled": true, "scheduled_id": 88, "scheduled_ms": …` when the send is
scheduled.

**Sending address (11.37+).** `identity_id` must be a verified, active identity
of the caller, otherwise 400. Without it, a reply now leaves from the mailbox
that received the message, as the desk does; up to 18.0.11.36.x the phone always
replied from the main address, even to mail received on another mailbox.

**Scheduling (11.37+).** `scheduled_ms` goes through the same
`action_schedule_message` as the desk. Refused under a minute and beyond a year.
A scheduled reply does not flag the email as `replied`: nothing has left yet.
🔴 The "typed recipients only" scope and the Cc / Bcc travel in
`notification_parameters` and are read back when the message is posted: the
core dropped them, and the cron posted to the record's followers without the
carbon copy.

**Ceiling.** To + Cc + Bcc ≤ 50, counted before a single contact record is
created.

### `GET /reply/prepare?email_id=&mode=` (auth), 11.37+
What a reply would send, to show BEFORE writing:
```jsonc
{"mode": "reply_all",
 "to": [{"name": "Jane Doe", "email": "jane@example.com"}],
 "cc": [{"name": "", "email": "accounting@example.com"}],
 "subject": "Re: Question",
 "identity_id": 5,                 // the mailbox that received it; false otherwise
 "record": {"model": "project.task", "id": 42, "name": "…"}}   // or false
```
Same computation as the send (`_build_reply_recipients`, reply-all exclusions),
**without creating a contact record**: opening a composer is not sending. The
app then sends the edited list back in `to` / `cc`.
⚠️ Names travel as-is, never RFC 2047 encoded: the app returns them as
`"Name" <address>`, read back by `parseaddr`: an encoded name would create a
contact called `=?utf-8?b?…?=`.

### Scheduled sends, 11.37+
`GET /scheduled?offset=&limit=` lists what is queued for the caller, newest
first; `POST /scheduled/unschedule` with `{"scheduled_id": 88}` puts one back
into desk drafts without losing anything: body, recipients, attachments and
sending address are all preserved.

### Cc and Bcc on send, 11.37+
`/reply` and `/compose` both accept `bcc`. The hidden address rides on the
single copy addressed to it and on no other, and the `To:` / `Cc:` headers are
written with normalised addresses so a refused copy cannot shift its
neighbours.

**Recipients (18.0.11.77.4).** `to`, `cc` and `bcc` (here, in `/compose` and in
`/draft/save`) are lists, one item per address (`"Name" <address>` accepted). A
string is accepted too and read as a `To:` header: `"a@b.c, \"Exemple, Noémie\"
<n@x.ca>"` gives two recipients. Any entry that is not a valid email address
refuses the whole message (400, the received entry quoted in `error`), and
nothing is created. "Valid" means: the parsed address appears verbatim in the
entry (the parsers glue spaces together), it is already in normal form apart
from case (`lise exemple@x.ca` is refused, not repaired into `exemple@x.ca`),
and it carries no invisible character. Bounds: 25,600 characters and 200 parsed
entries for a string, 200 items and 512 characters per item for a list; a
repeated address counts once. `/contacts` and `/draft` return the address in
normal form (never `"Name" <address>`), to be wrapped as is. Up to 18.0.11.77.3,
a string was walked one character at a time.

Recipients default to what the desktop buttons compute: reply → original
sender; reply_all → sender in To, other thread participants in Cc minus your
own addresses and the tenant's catchall/bounce aliases. Forward has no default
recipient by design, so `to` is mandatory there. When `/config` says
`"copies": false` (18.0.11.78.0), reply_all puts those participants in To
instead of Cc, as the desktop does.

The quoted original is appended server-side — send only what the user typed.
A genuine reply to an inbound message flips its status to `replied`, same as
the desktop composer.

⚠️ **Insert the signature only when the server hands you one.** `/config`
answers for the instance setting `bf_email.signature_placement` (11.13+), and
the app must not decide on its own:

- **`envoi` (send)** — `signature` is `""`. The signature is added once, when
  the outgoing mail is rendered, and is deliberately absent from every stored
  body. A composer that pre-filled one would make the recipient receive two.
  This was the only behaviour between 18.0.11.9.0 and 18.0.11.13.0.
- **`brouillon` (draft), the default** — `signature` carries the marked block
  to pre-fill, exactly as the desktop composer does. The marker is what stops
  the render adding a second one.

In both cases the rule is the same from the app's side: pre-fill what `/config`
returns, and nothing else.

### `POST /compose` (auth)
```jsonc
{"to": ["a@b.c"], "cc": [], "subject": "…", "body": "…",
 "res_model": "project.task", "res_id": 42,   // both optional
 "attachment_ids": [509],                     // optional
 "client_token": "uuid"}                      // optional
```
→ `{"ok": true}`

With `res_model`/`res_id`, the message is posted on that record's chatter
(allowlisted models only). Without, it lands on the **first recipient's**
contact card.

---

### Sending twice — `client_token`

A client that composes offline and replays on reconnect cannot distinguish
"the send failed" from "the send succeeded and the response was lost". Retrying
the second case puts a duplicate in the correspondent's inbox.

So generate a token **before the first attempt**, reuse it on every replay, and
the server turns the repeat into a no-op:

```json
{"ok": true, "duplicate": true}
```

Enforced by a unique index, not a read-then-write. Tokens are remembered 30
days. Omit the field and no deduplication happens — it is opt-in.

## Odoo-side actions

### `GET /records?model=&q=&limit=` (auth)
Routing targets. `model` must be in the allowlist (`routable_models` from
`/config`); `q` needs ≥ 2 characters.
→ `{"records": [{"id": 42, "name": "…"}]}`

### `POST /route` (auth)
`{"email_id": 12, "res_model": "project.task", "res_id": 42}`
Imports the email into that record's chatter (the desktop "reroute" verb).
→ `{"ok": true, "record": {"model": "…", "id": 42, "name": "…"}}`

`res_model`: one of `routable_models`, or, since 11.91, any model
`bf_chatter_target` offers (a chatter, not abstract, not transient). Write
access to the record is checked in both cases: 403 otherwise.

### `POST /spawn` (auth)
`{"email_id": 12, "kind": "task"}` — `kind` ∈ `spawn_kinds` from `/config`.
Creates the record, imports the email into its chatter, and marks the email
handled. → `{"ok": true, "record": {…}}`

Some kinds open a pre-filled form on the desktop rather than committing a
record; those come back as a 400 telling the user to finish in Odoo, instead of
reporting a success they won't find anywhere.

---

## Push — UnifiedPush / ntfy (no Google)

The app registers **one** UnifiedPush endpoint with the phone's ntfy app, then
POSTs it to **both** module APIs. Both publish to it independently; payloads are
told apart by `type`.

### `POST /register_push` (auth)
`{"endpoint": "https://ntfy.example.com/upXXXX", "app_version": "2.0.0"}`
Endpoints resolving to a private/loopback/link-local address are refused (400
`invalid_endpoint`) — the server POSTs to this URL from a cron, so it would
otherwise be a blind-SSRF sink. Re-checked at send time too.

Payloads:
```jsonc
{"type": "mail", "title": "Acme inc.", "body": "Objet du courriel",
 "preview": "…", "email_id": 12, "thread_key": "<root@x>", "account_id": 1}
{"type": "mail_clear", "email_id": 12}   // read/handled elsewhere → drop the notif (11.84+: desk, rule, IMAP sync, other phone)
{"type": "mail_clear_all"}
```
Past 5 new messages in one sync, a single summary push is sent with
`email_id: false` — tapping it should open the inbox, not a message.

Server-side config (Odoo ▸ Technical ▸ System Parameters):
`bf_email_management.ntfy_publish_token`, `bf_email_management.mobile_redirect_schemes`.
Empty token = push disabled; the app still works by pull.

---

## Types

```jsonc
Thread = Message + {
  "thread_key": "<root@x>" | "id:42",
  "last_id": 12, "message_count": 4, "unread_count": 1,
  "last_date_ms": 1786831200000,
  "thread_flagged": false   // 11.93.2+: a message of the thread is starred, filter or not
}

Message = {
  "id": 12, "thread_key": "…", "direction": "in" | "out",
  "subject": "…", "from": "Nom <a@b.c>", "from_label": "Acme inc.",
  "date_ms": 1786831200000, "preview": "160 chars",
  "status": "new" | "read" | "replied", "is_handled": false,
  "snoozed_until_ms": false, "category": "…", "priority": "0",
  "has_attachments": false, "attachment_count": 0,
  "partner_id": 7, "partner_name": "Acme inc.", "account_id": 1,
  "record": {"model": "project.task", "id": 42, "name": "…"} | false,
  "is_question": false, "is_action_request": false,
  "is_flagged": false,   // 11.93.2+: the star (\Flagged) of THIS message

  // full payloads only (last message of a conversation, or /message)
  "to": "…", "cc": "…",
  "body_html": "sanitized, remote <img> parked in data-blocked-src",
  "blocked_images": 2,
  "attachments": [{"idx": 0, "name": "rapport.csv", "mimetype": "text/csv",
                   "size": 24, "attachment_id": false}],
  "message_id_header": "<msg@x>"
}
```

`body_html` is meant for a WebView. Remote images are blocked until the reader
asks (`load_images=1`), and `blocked_images` is how many were parked — show the
"load images" bar only when it's non-zero.

Since 18.0.11.60.5 full payloads also carry why images were let through, for the
reader (not the mailbox owner):

```json
{
  "images_reason": "sender",      // "" parked, "once", "user", "instance", "sender", "domain"
  "images_sender": "alerts@example.com",
  "images_domain": "example.com",
  "images_domain_allowed": true,  // false for public webmail and public suffixes
  "images_refused": "",           // a listed sender that did NOT count: "dmarc" (our
                                  // receiving server saw dmarc=fail) or "headers"
                                  // (the message lacks its original headers)
  "remote_images": 3              // remote images in the body, parked or not
}
```

A non-empty `images_reason` means the server restored the original sources: the
WebView may let those requests through. An empty one means it must not.

### `POST /images/allow` (auth) `{"email_id": 42, "kind": "sender"|"domain"}` → `Message` (full)
Always show remote images from this message's sender (or its domain) for the
caller. 400 `missing_parameters`; the message must be the caller's.

### `POST /images/forget` (auth) `{"email_id": 42}` → `Message` (full)
Remove the sender and every domain that covers it from the caller's list.
In full payloads `attachment_count` is the number actually downloadable now,
which can be lower than the ingest-time count if the raw message left the
filestore.
