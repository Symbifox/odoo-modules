# Changelog

All notable changes to `bf_email_management` are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This module follows Odoo's `MAJOR.MINOR.PATCH` convention prefixed with the Odoo series (`18.0.X.Y.Z`).

## [18.0.11.98.0] - 2027-01-01

### Fixed

Mail sent from a Gmail account now comes in with the five-minute fetch. The fetch read only
the folder named "Sent", and Gmail calls its sent folder something else
(`[Gmail]/Sent Mail`, `[Gmail]/Messages envoyés` in French): those sends only arrived through
the reconciliation, every six hours, and the log reported "folder 'Sent' not selectable" on
every pass.

- **Fetch**: reads the folder the server flags as the sent folder (RFC 6154 `\Sent`), whatever
  its name. A folder named "Sent" is still read as before, and wins when several folders
  carry the flag.
- **Watermark**: the sent folder keeps its UID watermark in `last_uid_sent`, whatever its
  name (the name-derived field did not exist, so it read 0 and was never written). A
  watermark at 0 is seeded seven days back instead of replaying the whole sending history;
  a refused `SEARCH` skips the pass rather than guessing.
- **Migration**: the sent watermark is reset to 0 on accounts whose sent folder is not named
  "Sent", since no fetch could advance it after the account was connected. The next fetch
  seeds it seven days back; the reconciliation covers older mail, as before.
- **Direction and calendar**: a message filed in the sent folder is outgoing, and our own
  sends are no longer read as received invitations.
- **Unchanged, on purpose**: a copy from Gmail's sent folder is born "Handled", like an
  archive. A Gmail send never leaves that folder, so nothing could handle it later. The
  inbox still takes only the copies of a folder named exactly "Sent".
- The watermark helpers (`_watermark_field`, `_get_watermark`, `_set_watermark`) are now
  private: `call_kw` no longer offers them to every internal user's browser.

## [18.0.11.97.0] - 2027-01-01

### Added

The Thunderbird extension offers, for each paired instance, the calendars and address books
the DAV server (`bf_dav_server`) serves to that person. Thunderbird does not let an extension
create a remote calendar or address book: the person pastes the address, login and key into
Thunderbird's own two wizards.

- **One key per device, no password**: `POST extension/dav/key` issues, for the paired device,
  an API key of scope `dav` (calendars and contacts only, not the API). It is returned once
  (`Cache-Control: no-store`); a second request returns 409 unless `replace: true`, which
  revokes the old one. Issuing a key clears the DAV sign-in lockout the old key, still pasted
  in Thunderbird, may have triggered.
- **`GET extension/dav`**: addresses, visible calendars and address books, and whether this
  device already has its key. Never returns the key. 404 without `bf_dav_server`; the panel
  configuration announces `dav` only when the DAV server is installed.
- **The key goes with the device**: sign-out, "My devices", the cascade of approved devices,
  token expiry, deletion, and a sweep at the fetch cron of devices unused for 90 days. Only
  the same person's `dav` key is ever revoked.
- Field `dav_key_id` on `bf.email.mobile.device`, protected like the token.
- Known limit: a revoked key is still accepted for up to 60 s by a worker that has already
  seen it (`bf_dav_server`'s authentication cache).

## [18.0.11.96.1] - 2027-01-01

### Fixed

"Assign to" (a rule or the out-of-office pass) hands a row to a colleague and leaves it on
the account of the person who received it. Several paths still acted as if the row had
stayed with that account holder. A row handed over is now handled in Odoo, by the
colleague, all the way:

- **INBOX mirror**: when the account holder archives or stars their own copy (webmail,
  phone), the handed-over row no longer leaves the colleague's inbox, no longer turns
  "Handled" and no longer takes the star. Same rule for the per-folder pass of the
  reconciliation.
- **No duplicate for the account holder**: the reconciliation (every 6 h, 30 days back)
  and the ingestion took the handed-over message for unknown and captured it again as a
  new row of the account holder, undoing the out-of-office pass.
- **Unsubscribe**: on a handed-over row, "Unsubscribe" raised an access error; it now
  leaves from the account holder's address, to whom the message was sent. It requires the
  right to write the row: the email administrator, who reads every row, no longer
  unsubscribes anyone in their place.
- **Original headers and raw copy** (`raw_headers`, `raw_rfc822`) are written by the mail
  fetch only. A user call could set a `mailto:` of its choice there, then send
  unsubscribe emails from the account holder's address.
- **Calendar replies (iMIP)**: the notice on a handed-over row is no longer filed by the
  account holder's calendar, neither at fetch time nor by the catch-up pass, and the
  reply replay no longer uses it.
- **Spam report, pop-ups, browser extension**: they no longer read the account holder's
  account on the colleague's behalf, nor file the handed-over row in that mailbox.

Each refusal has its control test: the same row handed back to the account holder gets
the previous behaviour.

## [18.0.11.96.0] - 2027-01-01

### Changed

- **The mirror no longer rereads the whole mailbox on every pass.** It used to ask
  the server for the header of every INBOX message that no row tracks. A mailbox of
  tens of thousands of messages that nobody archives cost over three minutes per pass,
  every five minutes, on the cron thread that also sends the mail. A registry (`bf.email.imap.index`) keeps
  the Message-ID of each UID once read; only new UIDs are read from the server
  (measured on a simulated 60,000-message mailbox: about 1 s per pass once filled).
  - A row created after its UID was read is still anchored: the registry keeps the
    Message-ID, not a mere "already seen".
  - A mailbox never read before fills in by chunks of at most 5,000 UIDs per pass,
    newest first (`bf_email.mirror_max_new_uids`, 0 = no cap). Until it is filled,
    the mirror concludes no exit from the inbox.
  - A new UIDVALIDITY rereads everything; an entry under a stale UIDVALIDITY is
    never used, even when pruning failed.
  - A failed write to the registry does not fail the pass: the headers are reread.
  - One pass per mailbox at a time (advisory lock) between the cron and
    "Synchronise now".
  - Privacy: no group reads the registry through the ORM; it is emptied when the
    account is deactivated, points to another mailbox or is deleted, and a UID that
    left the INBOX leaves it on the next pass.

### Fixed

- **A SEARCH refused by the server no longer marks the whole INBOX "Handled".** The
  failed answer read as an empty mailbox, and every row still in the inbox was
  concluded gone.

## [18.0.11.95.1] - 2026-12-30

### Changed

- **The email form takes the inbox ribbon.** The form view (opened from the list,
  the kanban, "Open the full form" or the admin area) had its own Odoo-style
  buttons: ten in the header, two more added by other modules, a New / Read /
  Replied status bar, smart buttons that repeated Reply and Forward, and a
  "Handled" ribbon. Eleven inbox gestures were missing (star, Trash, Spam, Noise,
  Rule…, Mute, No follow-up, Send to Gen, Summarise, Suggest, Copy link). The
  preview's action ribbon now lives in a shared template (`EmailRibbon` and
  `EmailGenPanel`, `static/src/xml/bf_email_ribbon.xml`), rendered by the inbox,
  the systray panel that mounts it, and the form. In the form, the
  `bf_email_ribbon` field widget (`BfEmailFormRibbon`) holds the same gesture
  names for one row, goes through the same `inbox_run_action`, then reloads the
  record. Same keys (R, Shift+R, F, E, Y, H, T, M, B, L, O, `!`), same collapse
  preference. Only "Open the full form" is left out.
- **Less "stock Odoo".** The Odoo header is no longer rendered; it stays, empty
  and invisible, because `bf_mail_vigie` and older `bf_contact_enrichment`
  versions still add buttons to it. No status bar, no "Handled" ribbon: the
  state is a badge next to the star. No smart buttons: Reply, Forward, Record and
  Thread are on the ribbon. The sender, recipient and enrichment groups move to
  the Technical tab; a compact header, as in the preview, shows From, To, Cc,
  Date, Record, Contact and the attachments as badges. The message leaves its tab
  and takes the full width. "Mark replied" stays, next to the status in the
  Workflow group, with the response time.
- **Admin area**: the form of someone else's email shows no ribbon
  (`can_act` is false), and its header still reads.

### Added

- `form_ribbon_data(email_id)`: the `_inbox_row` line without the body, read
  with the caller's rights, and WITHOUT turning "new" into "read".
- An anchor, `div[@name='bf_email_ribbon_extra']`, under the ribbon for buttons
  and notices of other modules (`bf_contact_enrichment` 18.0.2.7.0 puts
  "Create / enrich the contact" there).

### Fixed

- Moving to another email inside the same form ("next", "New") reloads the
  ribbon: Odoo keeps the same widget from one record to the next, and the
  ribbon kept the previous email's header, state and right to act. A late
  answer (a gesture on A, the form already on B) no longer writes A's ribbon on
  B, nor does Gen's answer. The ribbon also reloads when the saved record
  changes (status, contact, record). `!` yields to the systray panel opened
  over the form and ignores key repeat; Spam and Router… save the form first.

## [18.0.11.94.1] - 2026-12-30

### Fixed

- **Odoo's stock company logo is recognised on the official image.** The
  Thunderbird extension's icon leaves out Odoo's stock logo by its hash, but the
  official `odoo:18` image ships a different build of that file. An instance
  with an untouched logo therefore sent Odoo's generic logo instead of letting
  the extension keep its own icon. Both hashes are now known. The pairing-notice
  test sets the company's address, which a fresh database does not have.

## [18.0.11.94.0] - 2026-12-29

### Added

- **Star from the phone.** `POST /flag` with `{"email_ids": [12], "flagged": true}`
  sets or clears `\Flagged` on the messages sent (never on their whole thread),
  through the same path as the desk star, IMAP write-back included. `flagged` is
  required: missing or null gives a 400 and nothing changes. `/config` announces
  `flag_api: 1`. Nothing changes on the web.

## [18.0.11.93.3] - 2026-12-29

### Security

- **The email guards also hold over XML-RPC.** Odoo 18 serves XML-RPC and
  `/jsonrpc` without an HTTP request on the stack, and the guards of `bf.email`
  only judged calls carried by a request. An external script holding a user's
  API key could therefore attach to its own row a message it cannot read and
  read its body back (a private note, for instance), give its row to a colleague,
  or file it on a private record. These guards now judge every call except the
  superuser and scheduled actions, which carry a marker no RPC call can set.
  Mail projection and ingestion are unchanged.
- **A row only carries a mailbox of its owner.** A user could write a
  colleague's IMAP account (`account_id`) on their own row: « Traité » then
  archived, and the star flagged, the email with the same Message-ID in the
  colleague's mailbox, since those writes run as superuser. The account set on
  create or write must belong to the row's owner, including when it comes from a
  default (context or `ir.default`). No exception for the email administrator.
- **No default for a row's account, message, record link or owner.** A personal
  default (`ir.default`, which a user can set for themselves) also applied to
  rows created as superuser on their behalf, a send from the phone for
  instance, and so skipped the guards. These fields now only take the values
  given; a missing owner is the current user.
- **Nothing goes into the mailbox of anyone but the row's owner.** Filing on
  « Traité », rules, spam, restore to inbox, the star and the header reader act
  only when the row's account is a mailbox of its owner. A row handed to a
  colleague (« Confier à ») is handled in Odoo and its copy stays in the
  original mailbox; « Traité », « Remettre en boîte » and « Appliquer les
  règles » on such a row no longer raise an access error. A « Confier à » rule
  that also files therefore leaves the message in the original mailbox (the
  tooltip says so).

## [18.0.11.93.2] - 2026-12-29

### Added

- **The star in the mobile API.** Every message carries `is_flagged`, and every
  `/threads` row carries `thread_flagged`, true as soon as one message of the
  thread is starred, even outside the list shown (a thread starred then
  archived comes back flagged with its reply). Nothing changes on the web.

## [18.0.11.93.1] - 2026-12-28

### Changed

- **The star shows by default.** The « Suivi » column is ticked by default in
  the inbox (except for whoever unticked it), and the classic list view
  (Emails > Emails) shows the star at the head of the row, read-only: it is set
  from the inbox.

## [18.0.11.93.0] - 2026-12-28

### Added

- **The server's star, both ways.** A « Suivi » column in the inbox and in the
  IMAP browser, hidden by default and offered in the column selector. It is the
  server's `\Flagged` mark: Gmail's star, Thunderbird's "Starred". In the inbox,
  a click on the star (column or preview header) sets or clears it at once, and
  the server follows within seconds. Search: `est:suivi`.
- **Server to Odoo**: the INBOX is read again every five minutes by the mirror,
  other folders every six hours by the reconcile pass, whole history. A star set
  elsewhere (phone, webmail) therefore shows in the inbox.
- **A click is never undone** by a server read taken before its write.
- **IMAP browser**: the « Répondu » icon also reads the server's `\Answered`
  (a reply sent from Thunderbird, the phone or the webmail).

### Changed

- **Phone**: the « Non lus » filter is the web one (unread incoming mail still
  in the inbox). It used to count muted threads and mail filed outside the
  INBOX. The browser extension's notice keeps its own, wider clause (an email a
  rule filed is still announced).
- **Invitation card**: an end that does not come after the start is ignored
  (« 14:00 – 13:00 »).
- **Bookings made online**: the invitee's « Accepted » files itself, like that
  of a calendar meeting. A decline, a « maybe » and an answer from another
  address stay in the inbox.

## [18.0.11.92.0] - 2026-12-26

### Added

- **Pair a new device from an already paired one, without a password.** The
  new device asks for a short code (`POST /auth/device/start`) and shows it. The
  person types it on a device already paired to this instance
  (`POST /auth/device/lookup`, then `/auth/device/approve`) or on the
  `/bf_email_management/pair` page of a signed-in web session. The new device,
  polling with its secret (`POST /auth/device/poll`), receives its token on
  behalf of whoever approved.
- **Bounds**: a setting « Pair a new device from an already paired one », off by
  default; a request lives ten minutes, is single-use, its secret kept hashed;
  three live requests per IP address, thirty for the instance; five missed
  codes per ten minutes, per device or per web session. The approval page shows
  the device, its IP address, and warns.
- **Traces**: the paired device records who approved it
  (`approved_by_device_id`, `approved_via`, `approval_ip`), and the person is
  notified, by email too when they read their notifications in Odoo.
- **A stolen token does not multiply**: a device born from an approval cannot
  approve another; at most two approvals per approver per 24 h; revoking a
  device (from the device list, through `/logout`, or by deletion) also revokes the devices it
  approved, and refuses its approvals not yet claimed. Idle expiry does not
  cascade. The notice tells the person.
- **A revocation is final**: outside `sudo`, a revoked device can no longer be
  re-activated (pair it again). A web session opened by a device's token no
  longer pairs a new device through the consent page (`reauth_required`): that
  path went around the bounds above.
- `POST /auth/device/cancel`: a new device that gives up frees its slot at
  once. Caps are counted after rewriting the same row, so parallel requests
  serialize and Odoo replays the second on a fresh snapshot (an advisory lock
  is not enough under repeatable read).
- `GET /ping` announces `pairing_approval`.

## [18.0.11.91.0] - 2026-12-26

### Added

- **Instance icon for the Thunderbird extension**: `GET /extension/icon` returns
  a 128 px square PNG: the favicon of the company's website when it is its own,
  else its logo centred, never Odoo's stock images. The extension puts it in
  the spaces toolbar instead of its default icon.
- **File into any record**: `GET /extension/targets` uses the web reroute
  wizard's search (`bf_chatter_target`): every model with a chatter, shortcuts
  (`task:22299`), `model,id` and pasted Odoo URLs. `/route` accepts those models,
  write access checked as before. The configuration announces `target_search`
  and `target_models`; an older client sees no change.
- With `bf_chatter_target` 18.0.1.2.0: a pasted `/odoo/<model>/<id>` URL names
  that model (it used to fall back to the task with the same number), abstract
  mixins (`mail.thread`…) are no longer targets, and a `name_search` that
  breaks on a filtered model no longer returns a 500.

### Fixed

- **The inbox opens from the extension.** The « Inbox » action carries the path
  `bf-email`. The Thunderbird extension has opened `/odoo/bf-email` since its
  0.7.0, and Odoo answered « Missing action »: session opened by the ticket,
  but no inbox.

## [18.0.11.90.0] - 2026-12-23

### Changed

- **The English interface is really English.** The module's source language
  moves from French to English, and the French lives in `i18n/fr_CA.po`.
  Odoo never translates *to* `en_US`, its source language: while the source was
  French, a user set to English read the inbox, the dashboard, the rules and the
  wizards in French. A French-speaking user sees no difference: the catalogue
  gives back the previous French word for word.
  - Visible text written outside `_()` now goes through the catalogue: the
    invitation card, quote and forward headers, dashboard tiles and titles, the
    backfill and import wizards, the automatic log reasons, and text written in
    OWL template expressions (the empty subject, the dashboard tooltips, a
    guest's local time).
  - The list's dates (« today », « yesterday », days and months) were written in
    French; they follow the user's language through `Intl.DateTimeFormat`.
  - Text written without a language in the context is rendered in the
    language of whoever reads it: automatic log reasons and automatic
    forwarding (note, forwarded-message header, subject prefix) in the rule
    owner's; IMAP deposit and push notices in the mailbox owner's; the weekly
    noise review activity in the assignee's; the default name of an absence
    taken from the calendar in its user's. Tasks found again by their name
    (complaint, noise to rework) are named in the company's language, so one
    task serves whoever reports, and a task opened before this version, named
    in French, is still found.
  - The mobile API renders its text in the user's language (the app sends no
    language, and the public route fell back to the source).
  - Rule recipes (« Add common rules » and the first-account seed): names,
    descriptions and folders in the language of the person who receives the
    rule. A rule already created keeps its name.
  - `fr.po` carries the French of `fr_CA.po`, so fr_FR or fr_BE users read
    French too. Some forty strings that were already English in the French
    source are now translated.
  - Gen: the summary follows the mailbox owner's language (English, or French
    for any other language), the proposed reply the language of the last
    received message.
  - One French per use: where the original said « Archivées » on a filter and
    « Archivé » on a field, the catalogue carries one `msgctxt` entry per
    original French form (21 entries).
  - Short JS strings that another module translates differently (web's
    « forward », mail's « Open ») have their own English in this module; a test
    checks it against every installed module.
- **Migration.** Delivered `noupdate` data (19 scheduled actions and the server
  actions that carry their names, onboarding, category, group) moves to the English source only where
  it still carries the delivered text; a value someone edited is left alone.
  The module catalogue is reloaded with overwrite.
- **Kept in French on purpose:** the marker of events born from an invitation
  (used to recognise them), detection patterns (regular expressions, word
  lists, search operators typed by the user), technical logs, and
  untranslatable organisation data (default rules, complaint authorities,
  access-rule names).

### Fixed

- An IMAP refusal read « server no server »; refusals filed by the scheduled
  fetch are written in the account holder's language; the reason lines of a
  held draft follow the language's typography (« » in French).

## [18.0.11.89.0] - 2026-12-21

### Changed

- **A reply stays in the thread of the email it answers.** Odoo 18 never sets
  `In-Reply-To`, and builds `References` from the last messages of the record
  it posts on. A reply posted on a contact's record therefore cited other
  exchanges of that record, and Gmail filed it as a new conversation.
  - « Répondre » and « Répondre à tous » (inbox and phone) remember the email
    they answer (`mail.compose.message.bf_reponse_a_id`); the chatter's own
    reply buttons remember the message (`bf_reponse_a_message_id`, set by
    `bf_email_management_cc_bcc` 18.0.1.1.0; an internal message is never
    cited). A draft created through the API remembers its email too
    (`mail.scheduled.message.bf_reponse_a_id`), read as its author AND as the
    person who sends it.
  - Ancestors are read from the RECEIVED headers (`References`,
    `In-Reply-To`), not from the fields of a row born in the chatter, which
    follow the record's flattened thread. The header stays under 998
    characters (Odoo does not fold it): 20 Message-IDs and 850 characters at
    most, the root and the answered email always kept.
  - At send time the chain is stored on the message
    (`mail.message.bf_references_reponse`, not the context: `mail_post_defer`
    replays without it) and becomes the `In-Reply-To` and `References` of the
    email, immediate, scheduled or draft, and of its Sent copy.
  - The outgoing `bf.email` answers the cited email under its root: the
    original turns « répondu », the response time is computed, the
    conversation stays grouped.
  - Scheduled sends and drafts of one cron pass go out one at a time, each with
    its own chain: a failure no longer makes the next ones lose theirs.
  - A note answers nothing. A RECEIVED email filed as a note stays citable; an
    internally written message never is. A cited email without Message-ID,
    deleted, or unreadable by the author does not hold the send back: it goes
    out as before. A forward is not a reply and opens a new conversation.

## [18.0.11.88.1] - 2026-12-21

### Changed

- **« À répondre »: only MY reply closes my wait.** A newer message in the
  thread closes it if it is mine, if it comes from the same sender (their
  follow-up takes the place of the older message, the thread counts once), or
  if it comes from outside. A colleague's reply on a thread where I am in copy
  no longer closes it. A send by a colleague through an alias I share is still
  « mine »: nobody can tell who wrote it.

## [18.0.11.88.0] - 2026-12-21

### Added

- **Invitation card in the preview.** An invitation, a cancellation, a guest's
  reply or a counter-proposal opens on a read-only card: title, date and time
  **in the reader's timezone**, place, conference link (known providers only,
  `http`/`https`), organizer, the answer the calendar already holds, and up to
  three of my meetings that overlap (declined ones left out). « Voir à
  l'agenda » opens the meeting the fetch already created. No Accept / Decline
  buttons: nothing sends an iMIP reply to an outside organizer yet, so such a
  button would notify nobody. A card that cannot be computed leaves the
  preview as it was.
- **« Surveillance » category** (`monitoring`) for monitoring alerts and
  reports (uptime probes, status pages, backups, hosting, CI). Never counted
  in « À répondre », counted as noise on the dashboard; search operator
  `cat:surveillance`. The « Alertes de supervision » rule recipe now files into
  it; rules already created from it do not change. A send filed as monitoring
  is not a follow-up.

### Security

- **Bounds on calendar parts read from received mail.** vobject expands
  VTIMEZONE rules as it parses: a forged timezone with a daily rule since 1601
  held a worker for seconds, out of reach of any `try`. The fetch, the upgrade
  catch-ups and the card now share the same bounds: 1 MB and 500 VEVENT per
  calendar part, 2 MB per message, and a VTIMEZONE is kept only when its rules
  are yearly with one month and one day, which is what Outlook, Google and
  Apple produce.
- The card applies the fetch's guards: an invitation or cancellation whose
  sender is not the organizer, a reply that does not come from a guest, or a
  message failing DMARC shows « Non vérifié », without a link to the calendar
  meeting, a cancellation style or « my answer ». No `sudo` on chatter
  attachments.

## [18.0.11.87.0] - 2026-12-21

Version 18.0.11.86.0 was reserved for an early build of this release and never
shipped.

### Changed

- **A dashboard that says what to do.**
  - « À répondre » finally counts what awaits a reply: a mail from someone I
    have already written to, addressed to me (not in copy), that is the last
    message of its thread and still in the inbox. Notifications, marketing,
    bulk sends, invitations and anything carrying `Auto-Submitted: auto-…`
    are out. A client's reply that arrives through the alias of a record I
    follow, to a message I sent there, counts too. On a real mailbox the old
    tile counted no client at all, and most of its lines had already left the
    inbox.
  - « Non lus » counts only received mail still in the inbox.
  - « VIP en attente » gives way to **Clients en attente**: mail awaiting a
    reply from a client with an active project or an open opportunity (on the
    company or one of its contacts).
  - The top cards (Boîte, À répondre with the age of the oldest, Clients en
    attente, Relances, Invitations, Sans dossier) ignore the period. A click
    opens the inbox on the matching folder, and each card counts exactly what
    that folder lists.
  - For the period: **median** response time (a few threads picked up days
    later dragged the mean to about ten times the median), 90th percentile
    and the median towards clients; change from the previous period (hidden
    under 10 mails); noise share and how much of it was filed by hand;
    noisiest senders; clients silent for 30 days; share of mail filed.
  - Company filter, separate from Odoo's company switcher, « Toutes » by
    default.
  - Follow-ups: a send addressed only to our own addresses (accounts,
    aliases, identities, colleagues, companies), a record notification or an
    invitation is no longer a follow-up to make. Exact addresses, not
    domains: a fetched Gmail account must not make every send to Gmail
    internal. The upgrade recomputes follow-ups at once.
  - A click on a noisy sender or a contact lists MY mailbox only (the email
    administrator saw colleagues' mail) and matches the exact address the
    card counts.

### Added

- **Copy link** (preview button, `L` key): the address opens the inbox on that
  email (`?email_id=`). The browser's address follows the open email without
  adding history entries.
- **Drafts badge** on the rail and in the folder list: it counts true drafts;
  the tooltip splits drafts and scheduled sends.
- **Company chips** above the list (one click: that company only; again: all)
  and the `societe:` search operator (`societe:#1,#5` or a name).
- A guest's answer notice (« Accepté : … ») is born handled when the calendar
  already carries the answer, whether it came from this email or elsewhere (a
  CalDAV client, a second mailbox). It stays in the inbox when the guest wrote
  a word: the calendar's `COMMENT`, or text typed in the body of an Outlook
  reply. The upgrade files the notices already in the inbox that meet these
  conditions.

### Performance

- The « À répondre » count is kept one minute per database and user: the home
  screen and the folder list no longer rerun the query on every render. What
  leaves the inbox leaves it at once.

## [18.0.11.85.0] - 2026-12-20

### Added

- **For the Thunderbird extension 0.7.**
  - Identities: « Organisation » and « Répondre à », under « Pour
    Thunderbird ». The extension copies them with the name and the signature.
    Sends made from Odoo ignore them: a reply to an email sent from a record
    comes back to the record.
  - Per-person extension settings (`GET`/`POST /extension/settings`): a second
    workstation picks up the first one's. Flat object of 8 KB at most; a key
    that looks like a secret (token, password) is refused.
  - Open Symbifox from Thunderbird without signing in again:
    `POST /extension/web_session` returns a one-minute, single-use ticket,
    hashed in the database, that the workstation posts to
    `/bf_email_management/web_session`. Instance setting, **off by default**
    (Settings → Email), which applies to every device token, phones included.

### Security

- Only an extension page (`Origin: moz-extension://…` or `chrome-extension://…`) may post the ticket: a
  third-party site signs nobody in (Chrome does not send the session cookie on
  a cross-site POST, which made the next guard blind).
- The ticket is burnt by a single SQL statement before anything touches the
  session: two simultaneous POSTs do not open two sessions.
- A session already open for someone else is never replaced: the browser
  opens the requested page under the session already there. Every other
  refusal leads to the ordinary login page.
- The session carries its device: revoking it (« Mes appareils », unpairing,
  90 days without a call) closes it on the next request. Counter and date of
  the last opening are stored on the device record.
- An identity's organisation and reply-to address are set only by its owner
  (or a system administrator): the email administrator, who does not read
  other people's mailboxes, cannot redirect their replies.

## [18.0.11.84.1] - 2026-12-20

### Changed

- Internal alignment on the owner rule of `bf.email.imip.counter`, already
  published in 18.0.11.81.3. Two tests skip when `mail_post_defer` is absent.

## [18.0.11.84.0] - 2026-12-18

### Changed

- **Read or filed ELSEWHERE, cleared from the phone too.** An email read or
  filed at the desk, by a rule, by the IMAP sync (read in another client) or
  from a second phone now clears its phone notification as well
  (`mail_clear`), after the commit and in one send per transaction; a mailbox
  left without unread mail gets `mail_clear_all`, which also drops the « N new
  emails » summary. Before, only a gesture made on the phone cleared it. No
  effect while email push is off (`bf_email.push_enabled = 0`).

## [18.0.11.83.0] - 2026-12-18

### Fixed

- **The « nothing goes to the guests of a received invitation » guard
  (`calendar.attendee._send_mail_to_attendees`) also reads
  `x_imip_organizer`.** An invitation accepted in a calendar client through
  `bf_dav_server` carries only that field, not `x_imip_uid`: its guests
  received the email reminder and the « Envoyer aux participants » email.
- `x_imip_organizer` is copied onto every occurrence of a series
  (`calendar.recurrence._apply_recurrence`): the field is `copy=False`, and an
  accepted series carried it on its first occurrence only. A hand-made
  duplicate stays unmarked.

## [18.0.11.82.0] - 2026-12-06

### Added

- **The « Bruit » button and its Monday review.** On a real mailbox nearly half
  of a week's received mail is handled without ever being opened, and
  « Traité » keeps no trace of it.
  - « Bruit » (`B` key, preview ribbon, `POST /noise` on the phone) marks a
    received email (`noise_marked_at`) and takes it out of the inbox like
    « Traité ». « Remettre en boîte » undoes the mark; « Pas du bruit »
    removes it without putting the email back.
  - A « Bruit » folder under « Sourdine », and a review by sender in the
    inbox: marked count, received in 30 days, three openable examples, and
    Garder, Règle…, À retravailler (a task linking the examples, in the project
    named by `bf_email.noise_rework_project_id`, offered to Project users only)
    and « Revue faite », which empties the list without deleting anything
    (`noise_reviewed_at`).
  - A « Revoir le bruit » activity on Mondays from 6 a.m. in each user's local
    time, only when their list is not empty (hourly cron, model
    `bf.email.noise.review`, no assignment email). The review is personal,
    like mute.

### Fixed

- **On the phone, an archived thread no longer comes back.** In conversation
  view the app sends only the last message of the row; archiving it alone left
  the others unhandled and the thread came back a minute later with the
  previous message. `/handle` and `/snooze` with `grouped` (the default) now
  take the thread's unhandled messages of the same owner that are IN THE INBOX,
  no newer than the row sent, bounded thread by thread. « Annuler » brings back
  what the gesture filed with the row: same thread, same filing second, same
  snooze, same state.
- « Corbeille » (`action_trash`, desk included) moves a batch with one IMAP
  connection per account instead of one per message.

### Added (mobile API)

- `POST /trash`: the desk trash on the phone, widened to the thread the same
  way. Refused (400) as soon as one message of the thread is filed on a record.
  `/threads` carries `can_trash` per row, `/config` carries `trash_api: 1`.
  Nothing is deleted for good: « Annuler » brings the message back to the
  INBOX.
- ⚠️ An app older than 3.34.0 sends `grouped` true from a message opened alone
  in message view, and its offline queue replays without the fallback:
  archiving or snoozing there also takes older messages of the same thread
  (« Annuler » brings them back).

## [18.0.11.81.3] - 2026-12-05

### Changed

- **An email written in the chatter leaves as an ordinary email.** A message a
  person types (Discussions subtype, no layout imposed by a module or a
  template) goes to EXTERNAL recipients with its body and signature only,
  through the `mail_layout_redige` layout, without the company wrapper (banner,
  logo, tagline, footer). Internal recipients and automatic notices keep the
  wrapper; when the Cc/Bcc composer merges everyone into one email, a colleague
  in copy does not change what the client receives. Switch: system parameter
  `bf_email.courriel_redige_sans_habillage` set to `0` puts the wrapper back.

### Security

- **The « Propose another time » wizard is owner-only too.**
  `bf.email.imip.counter` carries the same global `ir.rule`
  `[('create_uid', '=', user.id)]` as the fourteen other wizards, and the test
  that compares the module's transient models with its list of covered wizards
  now counts fifteen.

## [18.0.11.81.2] - 2026-12-05

### Changed

- The time proposal sent to an organiser is rendered by `bf_calendar_hold`
  (18.0.1.1.3) on the outgoing held slot, in the brand layout and signed, and
  the slot is set BEFORE the send. Without that module the plain email is still
  sent. Its time is written in the language's short format (« 8 h 00 », not
  « 08:00 »).

## [18.0.11.81.1] - 2026-12-04

### Fixed

- The COUNTER sent to an organiser carries a `Reply-To` set to the invited
  address: without it, a written answer from the organiser went to the
  company's catch-all.

## [18.0.11.81.0] - 2026-12-04

### Added

- **« New time proposed » (iMIP COUNTER and DECLINECOUNTER, RFC 5546).** A
  COUNTER received (Google's « Propose a new time ») is no longer dropped: it
  goes through the same guards as a REPLY, its answer applies, and the proposed
  time becomes a held slot of `bf_calendar_hold` (soft link; a chatter note
  otherwise). A DECLINECOUNTER received releases the slot of the time the user
  proposed.
- **« Propose another time »** on a received invitation sends the organiser a
  COUNTER built from the invitation's own `.ics` (UID, `RECURRENCE-ID`,
  `SEQUENCE`), with Yes / Maybe / No and an optional note.

## [18.0.11.80.0] - 2026-12-03

### Added

- **The full inbox in the browser extension's side panel.** An extension
  cannot lift Odoo's refusal to be framed on its own, so the module allows it
  for the **extension origins declared by a paired device** only.
  `GET /extension/arrivals` accepts `ext`, the extension's origin
  (`chrome-extension://` + 32 letters a-p, or `moz-extension://` + a UUID,
  matched in full), kept on the device; the answer carries `frame: true` when
  that origin is in the caller's allowed list. The login page receives
  `frame-ancestors 'self' <origins>` only when loaded as a frame
  (`Sec-Fetch-Dest: iframe`); the web client, session open, receives
  `frame-ancestors <the person's origins>`. `X-Frame-Options` stays, other pages
  are untouched, and without a declared origin nothing changes. Only active
  devices of active internal users seen within 90 days count, at most 20
  origins. Switch: `bf_email_management.extension_frame` set to `0`.

## [18.0.11.79.0] - 2026-12-02

### Added

- **Four routes for the browser extension** (Brave/Chrome and Firefox):
  `GET /extension/arrivals`, `GET /extension/rows`, `POST /extension/seen` and
  `POST /extension/snooze`, under the same device token and pairing as the
  Thunderbird extension. Notifications obey the same settings as the Odoo
  popup; a freshly paired extension never announces the whole inbox. See
  MOBILE_API.md.
- A snooze that expires sets `snooze_woken_at` on the email, so a client that
  reads what changed since its last poll sees a message back in the inbox under
  its old id.

## [18.0.11.78.0] - 2026-12-02

### Changed

- **Cc, Bcc and the quoted reply move to a separate module.** This module no
  longer depends on the two OCA modules `mail_composer_cc_bcc` and
  `mail_quoted_reply` (AGPL-3), which it used to extend. The new module
  `bf_email_management_cc_bcc` (AGPL-3) plugs them back in: Cc and Bcc on the
  desktop, on the phone and in scheduled sends, recipient groups placed in
  copy, « Reply all » in the chatter, the quoted reply, and one copy per
  recipient on send. The core reaches them through hooks
  (`_bf_champs_destinataires`, `_bf_contexte_copies`, `_bf_contexte_citation`,
  `_bf_contexte_d_envoi`) and no longer names their fields.
- **The bridge installs itself, upgrades included.** `auto_install` does not
  fire on a database where all three modules are already installed, so the
  18.0.11.78.0 migration marks the bridge for installation in the same run when
  both OCA modules are present. If the bridge cannot be installed (directory
  missing, module not installable), the upgrade fails and nothing changes.

### Without the bridge

- There is no Cc and no Bcc. A copy requested from the phone or through a
  recipient group is **refused**, never silently dropped; a scheduled send that
  carries one is held. The inbox « Reply all » puts the Cc recipients in « To »,
  where the composer shows them before sending, and a reply or a forward
  carries the quoted message in its body.
- With `mail_composer_cc_bcc` installed but the bridge missing, every send
  from the composer is refused: its composer view would offer copies whose
  sending fixes live in the bridge.
- `/config` of the mobile API announces `copies`.

## [18.0.11.77.5] - 2026-12-01

### Fixed

- **An email with many attachments shows its body again.** The attachment
  badges sat in the preview header, above the action ribbon and the body,
  with no height limit: forty attached `.eml` files filled the whole pane,
  pushed the ribbon off screen and left none of the email visible. Beyond
  three attachments the preview now shows a single "📎 N attachments" line,
  folded every time a message is opened; one click unfolds the list, which
  then keeps about three rows and scrolls. A long file name is cut with an
  ellipsis, the full name stays in the tooltip. Three attachments or fewer
  display as before. The fix covers the three places the list was drawn:
  received messages and scheduled drafts in the inbox, and the reading pane
  of the list view, which now share one template
  (`bf_email_management.AttachmentChips`).

## [18.0.11.77.4] - 2026-11-28

### Fixed

- **A recipient sent as a string is no longer read one character at a time.**
  The mobile API expects lists of addresses in `to`, `cc` and `bcc`. A client
  that sent a string (`"to": "a@b.c"`), or a form-encoded body, had the string
  walked letter by letter: one contact per character, an email to addresses
  that do not exist, and `{"ok": true}` all the same. The Symbifox Mobile app
  always sends a list and was not affected. A string is now read as a `To:`
  header (split on commas, quotes respected) on `/compose`, `/reply` and
  `/draft/save`. Any entry that is not a valid email address refuses the whole
  message with a 400 that quotes the entry as received, before a single
  contact is created: a send silently missing a recipient would be worse than
  a refusal.
- **Stricter reading of addresses, for lists and strings alike**, because
  Python's address parsers repair what they read without saying so:
  - `lise exemple@client.ca` normalised to `exemple@client.ca`, somebody
    else; `jean@client.c a` read as `jean@client.ca`. The address kept must
    now appear verbatim in what was received, and stay the same once
    normalised (case aside).
  - An unreadable entry (`a@b.c; d@e.f` in a single item) used to drop that
    recipient without a word. It is refused.
  - Control and invisible characters are refused.
  - The contact lookup escapes `_` and `%`: `lise_exemple@…` used to match
    the contact of `lise.exemple@…`.
  - A string over 25,600 characters or that reads as more than 200 entries, a
    list over 200 items, or an item over 512 characters is refused. A repeated
    address is resolved once.
- **Contacts and drafts served to the phone carry the normalised address.** A
  contact whose email field held `"Name" <address>` became, on the phone, a
  `"Name" <"Name" <address>>` chip that nothing could read: that recipient was
  silently skipped on send.

## [18.0.11.77.3] - 2026-11-27

### Fixed

- **A request no longer conflicts with its own heartbeat.** The
  device's "last seen" heartbeat was committed on a separate cursor BEFORE the
  route ran. The device row therefore changed under the request's snapshot,
  and any route that then rewrote that row (the send quota, `/logout`,
  `/register_push`) failed at flush time with a serialization conflict
  (40001). Odoo then replayed the whole request after a random wait of up to
  two seconds: this happened on every first send after a minute of silence.
  No email was ever sent twice, since SMTP only runs after the commit. The
  heartbeat now comes after the route, once its writes are flushed; a route
  that wrote the row holds it locked, and the heartbeat (`SKIP LOCKED`) skips
  its turn until the next call. A failure of the heartbeat itself (an
  exhausted connection pool, for instance) is logged and no longer turns a
  successful route into a 500. The send quota is flushed as soon as it is
  consumed, so a conflict on the row surfaces before the email is composed.
  Two calls from the same phone that overlap can still conflict; Odoo replays
  the later one, as before.

## [18.0.11.77.2] - 2026-11-26

### Security

- **The extension's batch lookup only returns the caller's own emails.**
  `extension_resolve` searched by Message-ID without restricting the search to
  the caller. The same email received by two people exists twice, and the
  read-all rule of the "Administrator, all emails" group then served an
  administrator their colleague's copy. The search now carries the same
  `user_id` filter as opening an email: your own copy only, and nothing when
  only a colleague has the message. **Upgrade recommended.**
- **An invitation failing DMARC no longer touches the calendar.** A reply
  (`METHOD:REPLY`) whose `dmarc=fail` was noted by the receiving server was
  already ignored. Invitations (`REQUEST`) and cancellations (`CANCEL`) now
  follow the same rule: such a message does not change an existing meeting (no
  video link, no time, no cancellation) and does not create a new one. Every
  guard on this path relies on the sender, and a DMARC failure says precisely
  that this `From:` is not proven; a new meeting would carry the same "Join"
  button and the same link pushed to the phone. Only the first
  `Authentication-Results` header counts. The email stays in the inbox, from
  where the meeting can be added by hand. **Upgrade recommended.**
- **Code mode warns against copying the code on request.** In code mode,
  anyone can build the pairing link with their own PKCE challenge and then ask
  someone to copy back the displayed code. The code-mode consent page, and the
  page that shows the code, now warn to only copy it into an application one
  has just opened oneself to connect it, never at someone's request. The
  phone app's page, PKCE and the CSRF token are unchanged.

### Fixed

- **The notice drop queue no longer clogs.** The drop cron took the first 200
  pending rows in id order, with no attempt cap. A mailbox that became
  unreachable (password changed, token expired) kept its rows queued forever;
  once it had 200, every pass only saw them, nobody received a copy any more,
  and the table grew without end. Rows never tried now go first, then the
  least tried. Each row counts its own attempts, and after 12 passes that find
  the mailbox unreachable (about two hours at the cron's pace) it moves to
  "Failed" and leaves the queue, keeping the reason of the last failure. The
  cron also deletes finished rows (dropped, skipped, failed) older than 30
  days, at most 1,000 per pass, without relying on Odoo's general clean-up,
  which is not active everywhere. A row still pending never leaves that way.

### Changed

- The quoted-thread refusal says what to do in the interface: reply from the
  received email ("Reply" or "Reply all" in the chatter's "…" menu), or untick
  "Quoted thread expected" on the draft.
- The admin zone's menu and action are named "Tous les courriels (admin)".
- No function rebinds `_` (the translation function) as a local variable any
  more: a `for _ in range(...)` shadowed it in the whole manual sync method,
  and three `_, x = ...` unpackings did the same elsewhere.
- The transient-wizard tests no longer assume `bf_securetransfer` or
  `bf_dav_server` is installed: their clean-up touched those modules' tables
  unconditionally, which broke on an install without them.

## [18.0.11.77.1] - 2026-11-22

### Fixed

- Kanban view of emails: a long sender ("Managers' club
  <letter@managers.example>") overflowed its card and left the direction
  arrow alone on its line. `text-truncate` sat on the field, which Odoo 18
  renders as an inline `<span>` on a card, where it truncates nothing. It now
  sits on the top block of the card: the arrow and the sender share one line,
  cut with "…" at the edge. View only, no data touched.

## [18.0.11.77.0] - 2026-11-18

### Security

- **Invitation guests no longer become attendees**, even when they match an
  existing contact: `_imip_partner_ids` returns the owner alone. The portal
  rule grants read access through the attendee field, and the outgoing paths
  started from that same field (the "Email attendees" button, reminders of
  type email, the composer's pre-selection). The guest list lives in the
  description and in the attached `.ics`, which the portal refuses.
- The description **names guests without writing their address** ("Jane Doe:
  accepted", or "a guest at example.test" when the invitation carries no
  `CN`): calendar share links at the "details" level already serve that field.
  The organiser keeps name and address.
- `_conference_url` compares the URL's **real host** on all three of its
  branches. The host list used to be matched as a substring, so
  `https://phishing.test/go?r=https://meet.google.com/x` earned a "Join"
  button, and `X-GOOGLE-CONFERENCE` and `URL` passed without any check.

### Fixed

- Our own descriptions are recognised by their core text: an older wording
  and the new one differ by one letter, and the whole-string comparison never
  matched, so a re-sent invitation never refreshed them.
- New texts go through `_()` at run time (English source, `i18n/fr.po`), except
  the marker, which must not move. `videocall_location` is cleared when an
  update no longer carries a link, and the `.ics` kept as an attachment is the
  one carrying the parsed UID, under a size and count cap.

## [18.0.11.76.0] - 2026-11-18

### Changed

- **A received invitation arrives under its own title.** The "[Tentative]"
  prefix this module put in front of the title lived in the one field
  everyone reads, and removing it meant editing the title by hand: most
  events created from an invitation still carried it. Tentative is now said
  by `bf_event_status` (soft link to `bf_calendar_invite`), flipped with one
  click in the event bubble, and carried in the `.ics`. The key is passed at
  creation: without it, `bf_calendar_invite` stamps "confirmed", and many
  events said "confirmed" in the field and "[Tentative]" in the title.

### Added

- What the `.ics` said and was thrown away: the named organiser, guests with
  their answer, the video link in `videocall_location`, the received file as
  an attachment (one per `DTSTAMP`), and a real HTML description. Plain text
  used to be wrapped in a single `<p>`, so every line break fell at render
  time.

## [18.0.11.75.0] - 2026-11-17

### Fixed

- **On a phone, an opened email can be read.** Below 767.98 px, opening an
  email showed its subject and its action ribbon, and not one line of the
  message: at 390 × 844 the ribbon took fourteen rows and the message frame
  started below the bottom of the screen, with no ancestor able to scroll it
  back. Below that width there is now **one panel at a time**: once an email
  is selected, the list, the splitter and the folder rail give way, the form
  takes the full width, and a **"‹ List"** button brings the list back with
  its folders and selection intact. The ribbon lays out on one scrolling row
  whatever the stored preference, and the preference is not touched.

  | At 390 × 844, an email open, "preview below" | 11.74.0 | **11.75.0** |
  |---|---|---|
  | Visible message height | 0 px | **522 px** |
  | Ribbon rows | 14 (822 px) | **1** (37 px) |
  | Ribbon commands reachable by touch | 3 / 15 | **7 / 15** |
  | Message body width | 130 px | **390 px** |
  | Folder rail | 260 px | **hidden, restored on return** |

- With nothing selected, the empty form no longer eats the list (394 → 798 px
  high at 390 px), and the thirteen-key shortcut cheat sheet is no longer
  rendered on a device without a keyboard. In "preview on the right" at
  390 px, the form no longer runs 196 px off screen.
- Selected rows keep their **count visible** in the return bar: the hidden
  list takes its "N selected" banner with it, and a bulk action would still
  target them.
- Closing the form while a preview is **in flight** no longer repaints
  anything: `_fetchPreview` carries a sequence token, like the list load
  always has, and closing invalidates it.
- **Above 767.98 px nothing changes**, measured against the previous release
  at 768, 1,024 and 1,440 px: same visible message height to the pixel, same
  ribbon rows. The back button is rendered and hidden (`d-md-none`, Odoo's own
  convention).

### Not touched

- The **systray panel** keeps its exact behaviour; its 0 px message body on a
  narrow screen is a separate, pre-existing defect, now diagnosed.
- The **IMAP Folder Browser** does not take the rule (it goes through
  `.o_bf_email_duo`, which the browser template does not carry), nor the
  folder rail's automatic collapse.

## [18.0.11.74.0] - 2026-11-14

### Added

- `POST /bf_email_management/mobile/v1/extension/resolve` takes up to 200
  Message-IDs and returns, for each, the gist of the email (subject, state,
  direction, handled) and the number of **overdue items of its customer**.
  About two hundred bytes per email, one round trip. A separate route from
  `/extension/open` on purpose: the full context of a large customer weighs
  kilobytes, and the desktop mail client needs this twice where it wants none
  of that: the button's badge, painted for every displayed email, and
  gestures on a selection of messages.
- Overdue items are counted **once per customer**. A count refused by access
  rights returns `null` and raises `partial`, never zero: the badge is a
  warning, and showing "0" for "I could not look" would be worse here than
  elsewhere.
- Snooze deadlines travel with the answer, recomputed on every call: they are
  absolute, and a cached list would offer "in 1 hour" for an hour already
  past.
- Read-only: it marks nothing as read and changes nothing. The `bf.email`
  ownership guard applies in bulk too: a colleague's email is never matched.
  Capped at 200 headers, the rest silently ignored.

## [18.0.11.73.0] - 2026-11-14

### Fixed

- **The count of invoices and tasks no longer lies.** The Thunderbird
  extension's panel showed "5" as a customer's number of unpaid invoices when
  there were many more: the count was the length of the list truncated by
  `limit=5`, and the ascending due-date sort finished the illusion (the five
  oldest filled the list, all "in payment"). A wrong number is worse than a
  missing one, because it is believed.
- Three separate caps where there was one: `LIGNES_ENVOYEES` (20) for what
  travels, `LIGNES_MAX` (5) for what the panel shows before expanding, and
  **totals counted in the database** that depend on no cap.
- New key `context.totals` in `/extension/open`, with `count`,
  `overdue_count`, `in_payment_count` and one entry **per currency** for
  invoices. Amounts are never summed across currencies.
- Each line carries `overdue` and `in_payment`: "in payment" is paid but not
  reconciled, and chasing it is the worst email this panel could prompt.
- The overdue threshold is **midnight today in the caller's time zone**, the
  same for a line's flag and for the count. `date_deadline` is a timestamp:
  comparing it with "now" would turn a task due today red early in the
  morning.
- `totals` is a new key **beside** the lists, never in their place, so an
  older extension ignores what it does not know.

## [18.0.11.72.0] - 2026-11-13

### Added

- `GET /bf_email_management/mobile/v1/extension/identities` returns the
  caller's usable identities with, for each, the signature to apply
  (`_signature_for`, so with its fallback to `res.users.signature`). The
  server is authoritative and the desktop client follows: the Thunderbird
  extension matches on the normalised address and copies the signature into
  the matching identity.
- A separate route from `/extension/open` on purpose: that one is called for
  every displayed email, this one once at client start-up.
- Only **verified**, active identities are returned (`_usable_for`), and no
  secret is in the payload: the model also carries `mail_server_id`, and only
  keys shown in an email go out.

## [18.0.11.71.0] - 2026-11-13

### Added

- **The Thunderbird extension talks to the API that already serves the
  phone.** `GET /bf_email_management/mobile/v1/extension/open?header=<Message-ID>`
  returns in **one round trip** the email, its customer context (contact,
  record it is filed on, open tasks, unpaid invoices, hour bank) and the
  current settings.
- Matching is by the **Message-ID** header in both spellings (Thunderbird
  returns it without angle brackets, Odoo stores it with them), never by the
  IMAP UID, which archiving leaves stale.
- A context block refused by the caller's rights is **named** in `restricted`:
  "no open task" and "I may not look" are not the same answer.
- Device pairing **without a redirect** (`?mode=code`): the consent page shows
  the code and the client copies it. A Gecko extension's origin is random per
  profile, so it cannot be registered, and allowing any `moz-extension://`
  would reopen a hole closed earlier. PKCE and the CSRF token are still
  required, and nothing redirects.
- Nothing new for "Send to Gen": `bf_claude_chat` already accepts the
  mailbox's device token, and the extension calls its `/mobile/v1/ask` with
  the email's record.

## [18.0.11.70.0] - 2026-11-13

### Added

- Autodiscover: `controllers/autoconfig.py` serves
  `/.well-known/autoconfig/mail/config-v1.1.xml`, so a mail client set up
  with an address finds its IMAP and SMTP servers, for the domains the
  instance lists.

## [18.0.11.68.3] - 2026-11-13

### Security

- **The fourteen transient wizards of the module had no owner rule.** One
  **global** `ir.rule` per transient model, fourteen in all,
  `[('create_uid', '=', user.id)]` on all four permissions. None had one, and
  their ACL opens them to every employee: a colleague could read another's
  form with a plain `web_search_read`. Odoo 18 no longer applies any implicit
  creator restriction to a transient model. What it exposed: the IMAP
  password in clear and the address (`bf.email.account.setup`), the full body
  of an email previewed in the diagnostic window (`bf.email.browser`), the
  sender and subject of every message of a page (`bf.email.browser.line`),
  which emails go to which record, which are reported and to whom, which
  threads are muted, the chosen out-of-office text, the proposed mailbox
  rules. **Upgrade recommended.**
- The rules are **global, without a group**: they combine by AND with
  everything else, so the email administrator sees someone else's form no
  more than their IMAP account or mobile tokens. They are **outside
  `noupdate`**, like the module's other rules.
- Same shape as core on its own transients (`mail.compose.message`,
  `change.password.user`, `res.users.identitycheck`), with one deliberate
  difference: ours cover all four permissions, because an employee creates
  and deletes these rows, and a rule that leaves `unlink` open lets someone
  delete a colleague's draft.
- **The transient clean-up does not run everywhere, and the module no longer
  relies on it.** In Odoo 18 the only caller of `_transient_vacuum` is the
  `base.autovacuum_job` cron; with that cron off, wizard rows stayed for
  weeks. Opening the add-mailbox wizard now deletes stale rows itself,
  **its author's only**: Odoo's own clean-up takes everyone's rows older than
  a quarter of an hour, and this wizard sends people off to create an app
  password at their provider, which often takes longer.
- **A pre-migration empties the fourteen wizard tables on upgrade.** The rules
  close reading; they do not erase what already sits there. These are drafts
  by definition, and an upgrade restarts Odoo anyway.
- **The password leaves the row on every path that raises, through the right
  cursor.** A path that continues erases it in the transaction; a path that is
  about to raise erases it through a separate cursor (`_oublier`, three-second
  `lock_timeout`), the only one that survives the rollback. A failure that
  `retrying` will replay (serialisation, deadlock) does not erase it, or the
  replay would die without the secret. Remaining case, named: a
  non-retryable error raised when the *last* write is flushed escapes both
  paths, and the committed row keeps the password until the same user's next
  action or the next upgrade.
- Tests: `tests/test_transitoires_proprietaire.py`, fifteen tests: the
  fourteen models one by one, the `web_search_read` case, the administrator
  excluded too, the list of fourteen compared with `ir.model` (it will catch a
  fifteenth wizard added without a rule), the password paths, and a clean-up
  that spares a colleague's row.

## [18.0.11.68.2] - 2026-11-13

### Added

- The "Quoted thread expected" box on the phone. The previous release refused
  to **save** a phone edit that would have erased the quoted thread, but the
  box that unblocks it only existed in the desktop form. It now travels in the
  draft payload, and `mobile_draft_save` can toggle it. The guard judges on
  the **new** value, otherwise unticking and saving in one call would unblock
  nothing. The HTTP route `/draft/save` lists its parameters explicitly, and
  the value is coerced at the edge (`bool("false")` is true in Python). The
  capability is announced by `draft_citation_api`.

## [18.0.11.68.0] - 2026-11-12

### Added

- **The quoted-thread gate.** A reply to a received email must carry the
  quoted message below the signature, as "Reply all" does. The rule used to
  live only in instructions that one client read, so other writers posted
  replies without it. The field `bf_citation_attendue`, set by the
  integration that recognises the email a draft answers, is checked at
  **send** time: every path (button, phone, forced send, cron) goes through
  `_post_message`.
- The quote is applied after the draft exists, so refusing at creation would
  refuse everything. The invariant is "at least one quote marker, the first
  below the signature": the quoted email carries one too. The signature is
  read as a tree (lxml), not as characters, because incoming emails can
  already carry our signature class quoted from our own reply.
- A batch of sends is validated **whole** before the first send: core commits
  each posted message but only deletes the drafts at the end, so a refusal in
  the middle left drafts both posted and sendable again, that is a duplicate
  at the customer's. The cron never raises: it drops the row from the batch,
  and only counts what is allowed to leave before re-triggering itself. An
  internal note does not go through the gate.

## [18.0.11.67.2] - 2026-11-05

### Fixed

- The drop-queue cron runs under the system account. Odoo checks that a
  cron's user may write on `bf.email.depot` before running its code; only the
  email administrator may, and a cron user without that group failed every
  pass before reaching its `sudo()`. Migration included (the block is
  `noupdate`).

## [18.0.11.67.1] - 2026-11-04

### Security

- The drop queue gets its record rules. Without them every internal user
  could read it whole, and a row says **who** receives **which** notice. Same
  pattern as the rest of the module: your own rows for everyone, everything
  read-only for the email administrator.

## [18.0.11.67.0] - 2026-11-04

### Added

- **The email you no longer receive, filed in your mailbox anyway.** Someone
  who reads their notices in Odoo stops getting them by email, and then
  cannot search them in their mail client. A toggle in the user menu, and a
  copy written directly by IMAP `APPEND` into a folder ("Odoo" by default),
  already read: no SMTP, no external hop, no bounce possible. The hook is the
  definition itself: `_notify_thread_by_inbox` receives exactly those who
  would have had an email if their preference were "by email". Never in the
  writer's transaction: an `APPEND` is a network round trip, so it goes
  through the `bf.email.depot` queue and a cron.

## [18.0.11.66.0] - 2026-11-03

### Added

- **Report spam from Symbifox Mobile.** Two mobile API routes: `POST
  /report/options` says what the gesture can offer on given emails (the
  account's Junk folder, blocking, complaints and authorities by kind,
  phishing available or not), and `POST /report` performs it. `GET /config`
  carries `report_api: 1`, so an app served by an older instance does not
  offer the gesture.
- The phone goes through the desktop wizard (`bf.email.report.wizard`),
  created and confirmed: same order of evidence (complaint and `.eml` read
  before filing), same refusal of an authority outside the list, same absence
  of blocking on phishing. The guards moved to `bf.email._report_refus()`,
  shared by the wizard and the app. Form-based authorities return their text,
  so the phone offers it to copy.

### Fixed

- The guards are replayed at the **point of action** (`action_confirm`), not
  only when the wizard opens: a desktop wizard left open while the phone
  reported the same email used to file it again. An email in the trash can no
  longer be reported, on both sides. The "always file" box no longer stays
  ticked, invisibly, when switching to phishing. The blocking offer checks
  that there is an address to block. A boolean is no longer taken for an id
  (`isinstance(True, int)` is true in Python), and the authority list is
  capped like `email_ids`.

## [18.0.11.65.1] - 2026-11-01

### Fixed

- The sender lookup of a spam report escapes `_` and `%` before its `=ilike`:
  they are wildcards, and "jean_paul@example.test" also matched
  "jeanXpaul@example.test".

## [18.0.11.65.0] - 2026-10-25

### Added

- Phone reminders: two hooks, `calendar.attendee._bf_reminder_candidate_events(now)`
  and `_bf_reminder_triggers(event)`, the meetings and times that ring
  Symbifox Mobile (or ntfy). By default nothing changes: the meeting's
  "notification" alarms. With `bf_dav_server` installed, they read
  `bf.dav.user.data` (through the model, not by inheritance) to ring the
  reminders a guest sets in Thunderbird or Apple Calendar.

## [18.0.11.64.2] - 2026-10-25

### Fixed

- A mail stamped `X-BF-Sans-Suivi` (the internal header that `bf_mailing_signup`
  and `bf_perso_signup` put on what must leave no trace of the person) no
  longer leaves a notice in a contact's history. A welcome sequence is sent
  from a scheduled job, that is a system account, not a visitor: each mail left
  one row (address, subject, date) with the fallback account, kept without limit
  and out of reach of the person's unsubscribing. Nothing else is affected.

## [18.0.11.64.1] - 2026-10-19

### Added

- *Synchroniser maintenant* also runs the IMAP mirror after ingestion. A
  message archived in Thunderbird or the webmail used to stay "to do" in Odoo
  until the next mirror pass, five minutes later; the click now marks it
  handled, and the notification says how many messages were marked handled
  that way.
- Same guard as the manual ingestion: only the accounts of the user who
  clicks are opened. Waking snoozed messages that are due stays with the cron.

### Changed

- The per-account body of the mirror cron moved to `_imap_mirror_account`,
  with no change in behaviour; the cron still walks every active account.
- One savepoint per account, for the button AND the cron: a broken mailbox, or
  both passes writing the same rows at the same moment (serialization error),
  now only rolls back that account. Before, an error in one account rolled
  back the whole cron pass, earlier accounts and snooze wake-ups included.
- The version number jumps to match the deployed source, whose intermediate
  numbers this public copy published as 18.0.11.60.2 to 18.0.11.60.6.

## [18.0.11.60.6] - 2026-10-17

### Changed

- No functional change. The deployed source now carries the same comments as
  this public copy, so both share one version number.

## [18.0.11.60.5] - 2026-10-17

### Added

- **Remote images per person.** Preferences › *Courriels* now offers *Selon le
  réglage de l'entreprise* (the default), *Toujours afficher* and *Toujours
  bloquer*. The company setting (*Bloquer les images distantes à la lecture*)
  stays the default for anyone who has not chosen.
- **Allowed senders and domains.** The "remote images blocked" banner offers
  *Toujours pour cet expéditeur* and *Toujours pour ce domaine*. The list
  (`bf.email.image.sender`) belongs to the reader, is protected by a record rule
  and an owner guard, and is reviewed under Courriels › Configuration ›
  *Images autorisées*. A domain covers its subdomains. Public webmail domains
  (gmail.com, outlook.com…) and public suffixes (co.nz, com.au, qc.ca…) cannot be
  allowed as a whole, only an address.
- **When the list does not count.** A listed sender is ignored, and the banner
  says why, when our receiving server recorded `dmarc=fail` in the topmost
  `Authentication-Results` header, when the message carries no original headers
  (a gateway row without its original, an old import), or when `From` is
  ambiguous (several addresses, more than one `@`, or Odoo's and Python's
  address parsers disagree).
- A discreet banner names the sender or domain whose images are shown, with
  *Ne plus afficher automatiquement*, which removes the address and every domain
  that covers it.
- Same rules in the form, the OWL inbox, the IMAP browser and the phone:
  `POST /images/allow`, `POST /images/forget`, and `images_*` keys on full
  message payloads (see MOBILE_API.md).

### Fixed

- **Remote images that loaded under a "blocked" banner.** Parking used a regular
  expression on `<img src="http…">`. CSS backgrounds (`url(…)` in a `style`
  attribute), `background=`, `srcset`, `poster`, audio and video sources,
  scheme-less (`//host`) and backslash (`https:\\host`) URLs, CSS escapes
  (`u\72l(`, `\68ttps`), `image-set`, CSS variables and SVG presentation
  attributes (`filter`, `mask`, `cursor`) still loaded and told the sender the
  message was read. Parking now walks the HTML tree
  (`models/bf_email_images.py`): each attribute is normalised the way a browser
  reads it, and only the offending CSS declaration is removed, so nothing can run
  past the attribute it lives in. A body with nothing remote is returned as is.
- **The IMAP browser served the raw message body**, remote images included. It
  is now sanitized, then parked, with the same *Afficher les images* button.
- *Afficher les images* in the form applied to the next message of the pager as
  well; it now applies to that message only.

## [18.0.11.60.4] - 2026-10-17

### Fixed

- **Raw headers for gateway and chatter rows.** `raw_headers` was only ever
  written by the IMAP ingestion path. Rows projected from `mail.message` (mail
  gateway, chatter) never had any, and neither did the three IMAP mirror paths
  that find an existing row: the ingestion backfill, the row created from a
  message Odoo already holds, and the INBOX UID adoption (which only fetched four
  fields). All of them now write the headers when the row has none.
- **Gateway rows read the original Odoo keeps.** When every active incoming mail
  server has *Keep Original* set, the gateway attaches the received message as
  `original_email.eml`. Odoo adds it **first**, before the message's own
  attachments, and stamps its `description`. Only that very first attachment is
  read, and only if its Message-ID is the message's: a sender who attaches their
  own `original_email.eml` (or a row filed with *Classer*, whose attachments are
  created without a description) cannot feed forged SPF/DKIM results to the spam
  report or a forged one-click unsubscribe URL.
- **Headers are unfolded, and 8-bit headers keep their letters.** One
  `Name: value` line per header. Raw UTF-8 and raw Latin-1 headers are decoded
  byte by byte (UTF-8, falling back to cp1252), including the
  `=?unknown-8bit?…?=` words Odoo writes into the original. Surrogates, NULs and
  Unicode line separators never reach the database or split a line.
- **Subjects and senders from the gateway are unfolded** (one space per fold,
  tabs included) and a subject that lost letters (U+FFFD) is read again from the
  original headers; UTF-8 read as Latin-1 (`DerniÃ¨re`) is repaired. Unfolding the
  sender keeps the row's `category`.
- **Headers re-read from the IMAP server must belong to the row**: same
  Message-ID and a plausible sender (same address, same domain, or a domain Odoo
  sends from). A row that already has headers is never rewritten. This guards
  against a collision such as a list copy, not against a forger.
- **Backfill of existing rows**: `_bf_rattraper_entetes` (local copy, then the
  stored UID checked by Message-ID, then, on demand, a Message-ID sweep of the
  folders the reconciliation reads) and `_bf_reparer_objets`. Read-only on the
  server (`EXAMINE`, `BODY.PEEK`); a row's folder and UID are never touched.
  A nightly cron, *Courriels : rattrapage des en-têtes*, catches the week's rows
  still without headers (by UID, 500 at most).

### Unchanged on purpose

- **Rules do not change.** A header condition still ignores chatter and gateway
  rows, even now that they carry headers: otherwise a rule such as
  "List-Unsubscribe → Marketing + Handled" would file away gateway mail attached
  to a record. Signals (bulk, unsubscribe, sender's time zone), the auto-forward
  guards and the out-of-office responder do read them.

## [18.0.11.60.3] - 2026-10-16

### Fixed

- **A merged notice no longer snoozes a mail handled elsewhere.** *Reporter* and
  *Traité* on a merged notice now act only on the mails still to handle. A mail
  filed elsewhere while the notice was on screen (phone, another tab, a rule)
  used to be snoozed with the others and came back to the inbox when the snooze
  ran out.
- The notice housekeeping drops mails handled elsewhere from a merged notice: a
  later arrival of the same thread no longer counts them.
- The group speaks with the last mail to **arrive**, even when the read of the
  previous burst comes back after the read of the next one.
- A burst keeps the longest of its durations.
- JavaScript only.

## [18.0.11.60.2] - 2026-10-16

### Fixed

- **One calendar reminder per meeting.** Reminders were keyed on the event AND
  the alarm, so a meeting with two notification alarms stacked two identical
  toasts (same title, same `display_time` text), the first one sticky and still
  waiting when the second arrived. They are now keyed on the event: the next
  alarm of the same meeting replaces the toast on screen, a poll that still
  returns the earlier alarm does not bring it back, and the cross-window close
  finds it by event id.
- **One arrival notice per conversation, not per burst.** Grouping on
  `thread_root_id` only applied inside a single 250 ms burst, so two mails of the
  same thread arriving a few seconds apart made two identical notices, and so did
  two mails from the same sender with the same subject in different threads.
  Grouping now also matches sender plus subject (ignoring `Re:`/`Fw:`/`Fwd:`/`TR:`
  prefixes). A new arrival now merges into the notice already on screen
  ("N dans ce fil", "N au même objet"): the most recent mail speaks for the
  group and the countdown starts over. *Traité* and *Reporter* act on every
  mail of the merged notice.
- JavaScript only; nothing changes on the server.

## [18.0.11.60.1] - 2026-10-11

### Changed

- **The sync watermark no longer flushes every worker's cache.**
  `bf_email.last_sync_date` was written with `ir.config_parameter.set_param`,
  which invalidates the ORM cache of every Odoo process through the database.
  The incremental sync did it each time a new email arrived, and the next page
  served by each worker paid for it (about 1.7 s on a database with a few
  hundred modules). The watermark is now read and written with plain SQL.
  "Sync now" and the initial import wizard read the same fresh value, so the
  button still loops until the backlog is drained.

## [18.0.11.60.0] - 2026-10-09

### Fixed

- **"Mark as read" on the phone now reads the whole conversation.** In
  conversation view, a row of the mobile app is a thread, but the app only sends
  the id of the thread's latest message. An older unread message in the same
  thread turned the row bold again at the next refresh. The server now extends
  the gesture to the thread's unread incoming messages, for the same owner and
  no newer than the message the list was showing, as opening the thread already
  did. Notifications of those messages are cleared after the commit, a handful
  at most. No app update needed.

## [18.0.11.59.1] - 2026-10-09

### Fixed

- A notice no longer keeps the rendered mail of an empty-body notification
  that Odoo deletes. A tracking-only notification sent to the customer of a
  portal record left only the rendered mail in the notice, whose buttons carry
  an access link. Odoo deletes that mail: the notice now keeps its envelope
  only, like any mail Odoo deletes.

## [18.0.11.59.0] - 2026-10-09

### Added

- **Automatic sends in a contact's history.** What Odoo sends on its own (a
  secure-transfer link, a booking poll, a signature request, a calendar
  invitation, a report) is captured as it leaves, just before Odoo deletes the
  mail and its recipients with it, as one "notice" row per message and per
  owner (direction `notice`). It shows in "All emails", under the contact
  filter, in the categories and through `est:avis`; never in the inbox, Sent,
  Handled, Unread, To reply, follow-ups, or in the phone's lists and threads. Rules do not run on
  it, and it cannot be reported as spam.
- **Owner**: the internal user who triggered it; sent by a service account, a
  visitor or a cron running as the superuser, the responsible user of the source
  record; otherwise the
  account in `bf_email.avis_repli_user_id`, a system administrator, by default
  the main administrator. Service accounts: `bf_email.route_exclude_user_ids`,
  `bf_email.avis_exclude_user_ids` and the Gen user.
- **Never a notice**: a discussion (even posted as `notification`), an account
  email (password or portal sign-up link), a record-less send triggered by a
  visitor, a mass mailing, a send that only reaches colleagues.
- **A notice never keeps a body Odoo does not keep**: a mail Odoo deletes with
  its message after sending (signature invitations, surveys, bare module
  sends) leaves only its envelope, so the link it carried is not kept; so does
  a visitor-triggered notice that lands on the fallback account.
- **Never twice**: no notice if a copy of the message already exists for the
  user, and a copy that arrives later replaces it. A notice does not reserve
  the Message-ID, so the real IMAP copy of the same mail always gets in. A
  notification Odoo splits into several mails makes a single notice.
- The upgrade back-fills the past only where a recipient is still on record.

### Fixed

- "To decide" shows the configured age threshold
  (`bf_email.ingest_max_age_days`) instead of a hard-coded 30 days.
- `contact:#` is capped at nine digits (no more server error on a stray
  number); the contact form's email count is computed for internal users only.

## [18.0.11.58.0] - 2026-10-08

### Fixed

- **Filed emails keep their blue or green chat bubble.** Filing an email into
  a record posts it as an internal note (it notifies no follower and stays off
  the portal), and Odoo only draws a bubble for messages that are not notes:
  filed emails looked like hand-typed notes. A display-only patch of
  `Message.bubbleColor` gives an email-type note its bubble back (blue from
  someone else, green from oneself; a mention's orange still wins). The
  subtype stays "Note"; no data is rewritten.

## [18.0.11.57.0] - 2026-10-08

### Added

- **A contact's email history, from the contact form.** The "Emails" button
  (« Courriels ») opens the inbox panel over the form, filtered on that
  contact across every folder (received, sent, handled). The filter shows as
  a chip that one click removes; the panel title names the contact. Without
  `bf_email_systray`, or in "page" mode, the full-page inbox opens instead,
  filtered the same way. The button now sits at the head of the row: added
  last, it fell into Odoo 18's "More" menu.
- **Wider matching.** An email belongs to a contact when the contact is its
  `partner_id`, **or** when the contact's exact address appears in From, To
  or Cc. A contact only in Cc, or behind another recipient, now shows up, and
  so does a contact no email carried as `partner_id`. A company also shows the
  emails of the people filed under it, except those that reach it only
  through the user's own contact or addresses.
- **Search operator `contact:`** in the inbox: `contact:#42` targets one
  contact, `contact:Name` or `contact:address` resolves up to 20 contacts.
- **`bf.email.participant`**: one row per address and role, normalised and
  indexed, kept up to date on create and on any write of the addresses,
  back-filled on upgrade. It follows its email: each user reads only the
  addresses of their own mailbox.

### Fixed

- **"Mark all as read" follows the list.** The typed search and the contact
  filter now bound it; before, it marked the whole folder read, search or not.
- A refresh or an infinite-scroll page still in flight when the search or the
  filter changes is dropped instead of overwriting the list and the cache.

## [18.0.11.56.0] - 2026-10-08

### Changed

- **The web inbox opens and sorts without waiting.** Measured on a copy of a
  real database, before and after: the inbox shows its list in about a third
  of the time (1.5 s to 0.5 s), reopening it (the systray panel, coming back
  from another app) is immediate (about 60 ms), and the folder counters cost
  a third of what they did. The folder list and the first page now load in
  parallel, the Gen buttons no longer hold up the first paint, each gesture
  refreshes the folders once instead of twice, and the category counters are
  two grouped queries instead of two counts per category.
- **"Handled" (`e`) no longer waits for the mail server.** The line leaves the
  list at once and the next key works right away; the move to the server's
  archive folder follows within seconds (`ir_cron_bf_email_writeback_pending`).
  If the account cannot be reached at that moment, the message comes back to
  the inbox with a notice. Only lines the move would actually touch are
  deferred; an inactive account keeps the previous behaviour.
- **What the tab has already seen is shown first.** The last folder tree and
  the last page of each folder are kept in the tab's memory, per user, shown
  at once and then refreshed through the ORM. Nothing is written to disk,
  nothing is kept for a search, and message bodies are never cached (opening
  one marks it read).

### Fixed

- Undoing (`z`) while "Handled" was still in flight no longer undoes the
  previous gesture, and an undo that lands while the server is moving the
  message brings it back instead of being silently lost (the deferred move
  locks its lines before touching the server).

## [18.0.11.55.0] - 2026-10-08

### Added

- **Collapse the folder pane.** The chevron in the "Folders" header, or the
  `[` key, folds the pane into a 48 px rail: one icon per top-level folder,
  with its unread pill, still a drop target (in the IMAP browser, the rail
  keeps only the toggle and the open folder). Each screen remembers its own
  choice (full page, systray panel, IMAP browser), and the systray panel
  starts folded when it is narrower than 900 px.
- **Old mail that appears is held, not ingested.** On the automatic paths
  only (live sync and the reconciliation cron), a Message-ID never seen
  whose `Date` is older than `bf_email.ingest_max_age_days` (30 by default)
  is held instead of entering the inbox: a grouped notice per batch and a
  "To decide" folder offer *Add to the inbox* (classified by the rules, with
  no notice, no forward, no reply and no move on the server) or *Ignore*
  (remembered). A catch-up you start yourself is not held. Nothing is
  touched on the server.
- **"Spam" button** (ribbon, selection bar, list action, `!` key). The
  message goes to the server's own junk folder, the one flagged `\Junk`
  (RFC 6154), falling back to a known name; a folder is never created. It
  can be undone with `z`. The same window can block the sender (a personal
  rule using the new `{JUNK}` folder token, resolved per account), report a
  phishing attempt to `bf_security_awareness` when it is installed, and
  prepare complaints.
- **Spam complaints**, per company (Settings, email management, inbox block):
  one complaint per message (on a batch, the window files and blocks only),
  against a list of authorities,
  shipped with Canada's Spam Reporting Centre (email, CASL complaint), the US
  FTC (web form: the window gives the link and the text to paste) and the
  APWG (email, phishing). An email complaint waits as a **draft** on a task of
  the chosen project, with the original message attached (`.eml`); nothing is
  sent before "Send now". The section 6(2) grounds are established from the
  message: no contact-information ground when a phone number or postal address
  appears, no unsubscribe ground when an unsubscribe header or wording is
  present. The consent ground (section 6(1)) is stated in the complainant's
  name; review it in the draft before sending.

### Fixed

- Undoing a trash (`z`) brings the line back: it used to come back unhandled
  but inactive, visible nowhere.

## [18.0.11.54.1] - 2026-10-04

### Fixed

- **Upgrading no longer pours the Sent backlog into the inbox.** Coming from a
  version before 18.0.11.54.0, every Sent copy never handled since the account
  was connected entered the inbox at once (on a real base, dozens of copies,
  the oldest ten months old). They are marked handled at the upgrade, so the
  inbox stays as it was; Follow-up does not change. A base already on 11.54.0
  is left alone.
- **Back to inbox sticks.** Putting one of our messages back in the inbox
  forgets its stale server location, so the mirror's `Sent` pass no longer
  handles it again within five minutes. A copy the mirror handled keeps its
  UID: dragged back into the server INBOX, it comes back to the inbox.
- **Our own messages never go to the server INBOX.** The restore guard is now
  `_is_our_send()`: the outgoing direction, or a line filed in the account's
  sent folder whatever its name (`[Gmail]/Sent Mail`, `Sent Items`, read from
  the folder cache, where a message sent from an alias carries the incoming
  direction). A message archived from Thunderbird or filed there comes back
  to the inbox without moving on the server. A message you sent to yourself
  is now put back in Odoo's inbox only.
- The mirror's `Sent` pass: one Message-ID the server refuses (BAD or NO) no
  longer stalls the Sent tracking of the whole account, a lost connection stops
  the pass and concludes nothing further, and a transport error no longer rolls
  back the cron run.
- The dashboard's "Active inbox" tile counts what its click lists (the
  owner's `_inbox_domain`).
- The inbox unread pills (the shared inbox and each account's own) no longer
  count our own messages, as on the phone.
- "🪄 Send to Gen" is only offered when the bridge is present, the same test
  as the route.

## [18.0.11.54.0] - 2026-10-03

### Changed

- **A message sent from another mail client enters the inbox like one sent
  from Odoo.** The copy in the IMAP `Sent` folder of a message sent from
  Thunderbird or a phone was captured but never reached the inbox: an IMAP
  line only entered it when the message physically sat in the server INBOX,
  while a message sent from Odoo does. `_inbox_domain` now takes our `Sent`
  copies too (mirrored in the phone's SQL, the systray badge 18.0.2.1.4 and
  the two XML domains), and `_inherit_thread_handled` has them born handled
  when their thread already is.
- **Filing that copy on the server marks it handled.** The IMAP mirror gains
  a third pass over the `Sent` folder, opened only when there are unhandled
  copies to follow. A vanished UID is first looked up by Message-ID (an
  `UIDVALIDITY` change); an unreadable server answer handles nothing.

### Fixed

- "Back to inbox" never copies a `Sent` copy into the server INBOX any more:
  it comes back to the inbox through the rule, without moving.

## [18.0.11.53.1] - 2026-10-03

### Fixed

- **A deactivated account leaves the work lists.** Deactivating an IMAP
  account stopped fetching, but the mail it had already brought stayed in the
  inbox, Unread, To reply, Unfiled, Snoozed, Follow-up, the badge and the
  phone. These lists now leave out the lines of a deactivated account
  (`_inbox_live_account_domain`). The lines are not modified: reactivating the
  account brings them back, and Handled, Sent, All and the categories keep the
  history. Mail born in Odoo, which has no account, is not affected.
- The rule is mirrored in the phone's SQL, the systray badge
  (`bf_email_systray` 18.0.2.1.3), the list view's Inbox filter, the action
  domain and the dashboard counters; `test_compte_desactive` pins each copy.
- `_ouvrir_imap()` refuses a deactivated account. Scheduled jobs already only
  fetched active accounts, but Handled, Back to inbox and the IMAP browser took
  the line's account without checking it: handling a message from a removed
  mailbox still moved it on that server.

## [18.0.11.53.0] - 2026-10-03

### Changed

- The phone paints each mailbox in the colour the desktop inbox gives it: the
  company's (`_brand_colour`). The notification colour is only a fallback. A
  mailbox without a notification colour used to be one colour on the desktop
  and another on the phone.

## [18.0.11.52.1] - 2026-10-03

### Security

- **The mail gateway no longer files a reply into someone else's record.** A
  reply's record is inferred from the Message-IDs it quotes. The record found
  had to be writable, but the check ran as superuser (the gateway reads the
  line with sudo) and always passed: a reply reaching user B that quoted the
  Message-ID of a private note of user A was filed into that note. The check
  now runs as the line's owner, with the model's posting operation
  (`_mail_post_access`).
- The explicit link of a line goes through the same check. Over RPC, a line
  can only be linked to a record where one may post a message, and its owner
  can no longer be changed (B could link B's own line to a private task of A,
  and the gateway then filed the replies there). "Assign to" goes through the
  rules engine, which sets the owner as superuser, last. The automatic linking
  of orphans (cron inactive by default) searches as the line's owner.

### Documentation

- README: `mail_composer_cc_bcc` and `mail_quoted_reply` come from OCA/mail
  and are not in this repository.

## [18.0.11.52.0] - 2026-10-02

### Changed

- **A message sent into an already handled thread is born handled.** An
  outgoing line born from the chatter or the gateway entered the inbox, and a
  thank-you sent into a filed thread brought the thread back with only our
  own message in it. Only when nothing earlier in the thread, for the same
  owner, is still in the inbox (in the inbox's sense: a Sent copy that never
  was in the inbox holds nothing back); a message that opens a thread or joins
  one still in the inbox is unchanged, and a received reply always brings the
  thread back. Also applies to a Sent copy promoted to the chatter or the
  gateway. Nothing is removed from the inbox retroactively.
- **Follow-up has ways out.** The "No follow-up" action (preview ribbon when
  the message carries the flag, selection bar of the folder), Handled and the
  trash set `awaiting_dismissed` on our last message of the thread, whether or
  not it already carries the flag; the cron honours it. "Back to inbox" clears
  it and sets the flag again at once. Under the rights of whoever clicks: the
  mail administrator, who reads every mailbox, does not write into others'.
  The action counts, not the state: a message born handled by the rule above
  can still be followed up. On upgrade, the last message of each thread, when
  it is ours and already handled, gets "No follow-up", then the list is
  recomputed.

### Fixed

- The follow-up cron flushes pending ORM writes before its SQL: within one
  transaction it read a stale state.

## [18.0.11.51.0] - 2026-10-02

### Added

- **🪄 Send to Gen**, in the preview ribbon and the selection bar. Each
  message gets its own Gen conversation, linked to it, and the "Brief me"
  prompt runs as a background turn, like "Send to Gen" on the phone: you stay
  in your inbox, and a notification offers "Open". At most 10 messages per
  action. A message that already has an active conversation does not get a
  second one. The message stays in the inbox. If the Gen bridge is missing, nothing
  is sent and the notification says so. Offered when `bf_claude_chat`
  18.0.1.33.0 or later is installed and open to the user (route
  `/claude-chat/send-to-gen`, probed through `_send_to_gen_max`); it is not the
  `bf_email.gen_enabled` switch of Summarize and Draft, which is unchanged.

### Changed

- **Date:** in the list column, a message from today shows its time only
  ("04:05"). "today 04:05" was cut to "today…" in the 92 px column (compact
  mode, preview on the right) and wrapped onto two lines elsewhere, like
  "yesterday 19:10": the date cell no longer wraps. The preview header keeps
  the long form. The time is the browser's, never the Odoo profile's time
  zone. Also applies to the IMAP browser.

## [18.0.11.50.0] - 2026-09-29

### Added

- **Guests' answers to your invitations.** When a guest clicks Yes / Maybe /
  No in Gmail or Outlook, the answer travels back as an iMIP email
  (`text/calendar; method=REPLY`) to the organizer's address. For a meeting the
  mailbox owner organizes, this module is the only thing that reads that
  mailbox, and it used to drop those emails on purpose. The answer is now
  written on the guest's `calendar.attendee` line, with a log line on the
  meeting.
- A `RECURRENCE-ID` answers for that one occurrence; without it, a series
  answer covers the occurrences not yet over when the guest answered, and only
  when the UID found is the series' base event.
- Google rewrites a foreign UID once it splits a series on its side
  (`_<base32hex(UID)>_R<start>@google.com`); those are decoded.
- `bf.email._imip_replay_replies(since=None)` replays the answers already
  stored, oldest first, idempotent.
- Switch `bf_email.apply_calendar_replies` (default `1`), separate from
  `bf_email.auto_add_calendar_invites`.
- New field `calendar.attendee.bf_imip_reply_stamp`.

### Security

- **No outbound effect.** The trace is `_message_log` (a `notification`), not
  `message_post`: it notifies nobody, accepts an author without an address,
  and earns the guest no `bf_gamification` XP. Core's `do_accept()` /
  `do_decline()` are deliberately not used: they post under the public
  "Invitation" subtype.
- **Bookings are left alone.** `resource.booking.state` is computed from the
  booker's answer, and a tenant may run an automation that emails the client
  when a booking becomes confirmed. Same predicate as `calendar_nextcloud_sync`
  (`_bf_odoo_owns_attendees`).
- Guards, all required: the REPLY's organizer is one of the owner's addresses,
  and so is the meeting's real organizer (`user_id`, or the owner of the
  synced calendar it lives in); the sender **is** the guest whose answer is
  read, and never the owner; the guest already has a line on the meeting (no
  attendee is ever created); the owner is a participant; the receiving server
  did not record `dmarc=fail` in the topmost `Authentication-Results` header.
- The last answer **given** wins: the `DTSTAMP`, capped at the message's own
  date, is kept on the line; only a strictly newer answer replaces it, so the
  same answer read twice never undoes a click made in between. A line
  answered by another path yields only to an emailed answer newer than its
  `write_date`.

## [18.0.11.48.1] - 2026-09-28

### Added

- **Calendar reminders on Symbifox Mobile.** A reminder is pushed to the
  attendee's up-to-date phones first, with its buttons; ntfy is only used for
  someone without the app (or with an old app still in use), so an up-to-date
  phone does not ring twice. Snoozing or dismissing at the desk clears the phone
  notification, and a phone rings again when a snooze ends. New push types
  `rappel` / `rappel_clear`. Only active internal users are pushed to
  Symbifox Mobile, and declined attendees are skipped. The ntfy fallback is
  unchanged: it still covers every attendee who is not reached on Mobile.
- `bf.email.unifiedpush._envoyer_a()` returns the number of devices that
  accepted the push (2xx); a failed send no longer counts as delivered.

### Changed

- Without a ntfy relay configured, the reminder cron no longer stops early:
  a person with Symbifox Mobile still gets the reminder.

## [18.0.11.48.0] - 2026-09-28

### Added

- The mobile configuration endpoint returns `org_tz`, the organisation's time
  zone (`bf_timezone.default_tz`, else the company's), for the app's clock. An
  unknown zone name returns `""` rather than a wrong time.

## [18.0.11.46.1] - 2026-09-28

### Security

- The IMAP probe the account setup assistant uses to discover a mailbox's
  server sets an explicit TLS 1.2 floor instead of depending on the image's
  OpenSSL policy.

## [18.0.11.46.0] - 2026-09-23

### Security

- A sending identity is only seeded **verified** when its address is the
  **login** of its holder and nobody else holds it. The email on the user's
  own profile no longer counts as proof, since every user can edit it. An
  address counts as "held by someone else" when it is another user's login or
  email, the login of another user's IMAP account, or any identity of another
  user, verified or not. Existing identities are not touched; an email
  administrator can still verify an identity by hand.

## [18.0.11.45.0] - 2026-09-23

Includes the 18.0.11.41.5 fix for advanced rule conditions unchanged.

### Security

- Changing the address of a **verified** identity makes it unverified again
  (email administrators excepted): verification belongs to an address, not to
  a record.
- An identity's forced outgoing server (`mail_server_id`) must accept the
  identity's address (its sender filter covers it, or it has none).
- New record rule `bf_email_mobile_send_rule_owner`: mobile send tokens are
  readable by their owner only.
- An out-of-office reply and a rule condition can only be attached to a parent
  record (`absence_id`, `rule_id`, `absence_reply_id`) the user can write
  (`models/owner_guard_parents.py`).

### Fixed

- The owner guard of 18.0.11.43.0 again lets an **email administrator**
  reassign a rule, an absence, a mute, an account or a recipient group; only
  system administrators could in 18.0.11.43.0.

## [18.0.11.44.0] - 2026-09-22

### Security

- 🔴 **A forged Message-ID no longer attaches an IMAP message to someone
  else's record.** `_ingest_rfc822` used to attach an incoming email to the
  `mail.message` carrying the same Message-ID, found as superuser; the row's
  body is computed from that message. The link is now made only when the
  **owner of the mailbox** can read that message, under their own rights;
  otherwise the email is stored as a new message with no thread link, and
  ingestion carries on without an error. Legitimate replies and Odoo's
  standard gateway (`message_route`) are unchanged
  (`tests/test_isolation_messageid.py`).
- Side effect: importing such an email by hand from the IMAP browser no longer
  raises an `AccessError`; the row is created without a link.

## [18.0.11.43.0] - 2026-09-22

### Security

Per-user isolation between internal users of the same database. Odoo checks
record rules on a `write` **before** writing, never after, so a rule alone
does not stop a record from being handed over to another user.

- `models/owner_guard.py` (new): email rules, absences, thread mutes, IMAP
  accounts and recipient groups no longer change owner outside superuser and
  `base.group_system`.
- A `bf.email` row can only be created or modified with a `mail_message_id`
  the caller can read. The guard applies to calls carried by an HTTP request;
  projection crons and the mail gateway are unchanged.
- A sending identity is no longer seeded **verified** when its address is
  already another user's login or another user's verified identity; it starts
  unverified and an email administrator decides.
- New record rule `bf_calendar_reminder_ack_rule_owner`: calendar reminder
  acknowledgements (event name and time, private events included) are readable
  by their owner only. Every module path uses `sudo`, so only direct RPC calls
  are affected.
- Tests: `tests/test_isolation_menage.py`, `tests/test_isolation_adverse.py`.

## [18.0.11.41.5] - 2026-09-23

### Security

- 🔴 **Advanced rule conditions no longer see ORM objects.** The « Champ du
  contact (avancé) » and « Domaine Odoo (avancé) » conditions evaluate a Python
  expression. That expression now receives plain values only
  (`customer_rank`, `supplier_rank`, `uid`), never a recordset or an
  environment, and a result that is not made of plain values is ignored. A
  domain is searched under the rights of the rule's owner.
- Only `base.group_system` can create, modify or copy an advanced condition,
  except the two expressions the module writes itself (the « customer » and
  « supplier » recipes). An advanced condition last written by a
  non-administrator is never evaluated; it counts as false and is logged.
- Upgrading is strongly recommended. No new column, no migration. The two
  built-in recipes behave exactly as before.

## [18.0.11.41.4] - 2026-09-21

### Fixed

- 🔴 L'URL de retour à déclarer restait **vide** dans l'écran des réglages.
  C'était un champ calculé non stocké, et ce formulaire travaille sur un
  enregistrement jamais créé : le client lit `default_get`, qui ne déclenche
  aucun calcul. La valeur se lisait parfaitement en `web_read` et ne
  s'affichait nulle part, donc personne ne pouvait déclarer l'inscription
  d'application sans aller lire le code.

## [18.0.11.41.3] - 2026-09-21

### Fixed

- Le dialogue de l'assistant s'intitulait « Odoo » : une action de fenêtre
  sans `name` fait retomber Odoo sur le nom du produit. Vu sur une capture
  destinée au guide, pas en relisant le code.
- L'écran de détection montrait des serveurs sans jamais redire **de quelle
  adresse** il parlait. Il la nomme désormais, y compris quand aucune
  configuration n'est publiée pour le domaine.
- Le champ de mot de passe porte un repère visible dans le dialogue.

## [18.0.11.41.2] - 2026-09-21

### Security

- 🔴 **Six méthodes publiques de deux modèles ABSTRAITS étaient appelables par
  RPC.** Un `AbstractModel` n'a pas de table : ni règle d'enregistrement ni
  ligne d'`ir.model.access` ne se déclenchent quand `call_kw` l'atteint, donc
  toute méthode sans tiret bas y est appelable par n'importe quel usager
  interne depuis la console de son navigateur. Deux d'entre elles faisaient
  signer une demande de jeton par le secret client de l'instance. Les six
  portent désormais `@api.private`, et un essai vérifie qu'aucune méthode
  publique n'apparaît sur ces modèles sans qu'on l'ait décidée — c'est lui qui
  a trouvé la sixième.

## [18.0.11.41.1] - 2026-09-21

Revue de sécurité de l'assistant, avant de le poser ailleurs. Trois faiblesses,
toutes MESURÉES en production plutôt que supposées.

### Security

- 🔴 **L'assistant et le bouton « Tester la connexion » étaient un scanner du
  réseau interne.** Les deux passaient l'hôte ET le port saisis à
  `open_connection`. Depuis un compte employé ordinaire, un port de base de
  données interne répondait par une erreur TLS et un port fermé par
  « Connection refused » : de quoi distinguer ouvert de fermé, et même nommer
  le service. La garde est posée dans `open_connection` lui-même, seul goulot
  d'étranglement, et couvre donc aussi le bouton du formulaire, qui portait le
  même défaut avant cette version. L'échappatoire
  (`bf_email.autoriser_hotes_internes`) est fermée par défaut.
- 🔴 **Le serveur sortant recopiait le mot de passe du compte dans
  `smtp_pass`**, champ réservé à `base.group_system` : un secret que la règle
  d'enregistrement réserve à son PROPRIÉTAIRE devenait lisible de tout
  administrateur des réglages. Les deux modes d'authentification empruntent
  désormais le secret au compte au moment de l'envoi, et `smtp_pass` reste
  vide.
- 🔴 **La ligne d'assistant gardait le mot de passe en clair pendant une
  heure** après un refus (`transient_age_limit`). Il est effacé à chaque
  sortie, par un curseur SÉPARÉ : un effacement écrit dans la transaction qui
  va être annulée n'efface rien, puisque Odoo annule tout dès qu'une erreur
  remonte à la requête. La ligne elle-même ne survit plus qu'un quart d'heure.
- L'état OAuth porte un horodatage DANS sa signature et n'est plus valable que
  quinze minutes ; sa comparaison est à temps constant.
- La résolution MX et SRV passe par le résolveur du SYSTÈME au lieu d'annoncer
  à un service tiers chaque domaine qu'on branche. DNS-over-HTTPS reste en
  secours et se coupe (`bf_email.doh_secours`).

## [18.0.11.41.0] - 2026-09-20

Un assistant pour brancher une boîte, et l'OAuth par personne qui va avec.

### Added

- **Assistant d'ajout de compte** (`bf.email.account.setup`) : deux champs,
  puis le serveur, le port et le moyen d'entrer se découvrent. Cascade à sept
  voies avec arrêt au premier succès, mesurée sur 53 domaines réels : 49
  résolus, 0,43 s de médiane. La voie qui décide est la moins connue, le MX
  puis la base de Thunderbird interrogée sur le domaine du MX, et elle porte à
  elle seule 42 points de couverture.
- **OAuth 2.0 par PERSONNE** (`bf.email.oauth`, `auth_mode` sur le compte,
  point de retour `/bf_email/oauth/retour`) : les jetons vivent sur le compte,
  sous la même règle d'enregistrement que le mot de passe qu'ils remplacent,
  et non sur le serveur de courriel derrière `base.group_system`. C'est le seul
  moyen d'entrer chez Microsoft, dont le serveur annonce `AUTH=PLAIN` et
  répond pourtant « Basic authentication is disabled » à toute tentative.
- **Serveur sortant emprunteur** : un `ir.mail_server` créé par l'assistant
  avec son filtre d'expéditeur écrit par le code, épinglé à l'adresse du
  compte, et sans copie du secret.
- `AUTHENTICATE XOAUTH2` dans `open_connection`, éprouvé sur le vecteur publié
  par Microsoft.
- Réglages d'inscription d'application, avec l'URL de retour à déclarer.

### Changed

- Les douze appels directs à `open_connection` passent par
  `account._ouvrir_imap()` : le mode d'authentification se décide à un seul
  endroit.
- Un compte créé par l'assistant naît sans réécriture de la boîte
  (`writeback_archive` à faux) et son filigrane est semé à sept jours : un
  `last_uid_inbox` à zéro rejouerait des dizaines de milliers de messages
  avant d'arriver au courrier du jour.
- Le message d'erreur IMAP n'affiche plus une chaîne d'octets Python ni un
  double `@`.

## [18.0.11.40.1] - 2026-09-20

### Fixed

- La garde « rangé = déjà traité » manquait sur l'AUTRE chemin d'ingestion.
  Quand Odoo porte déjà le `mail.message`, sa copie gagne et la rangée naît
  `source='chatter'` sans passer par la préparation IMAP, or la deuxième
  branche du domaine de la boîte y fait entrer TOUTE rangée de chatter, quel
  que soit le dossier serveur. Trouvé en mesurant un rattrapage en production
  plutôt qu'en relisant le code.

## [18.0.11.40.0] - 2026-09-20

### La capture cesse de ne regarder que l'INBOX

Signalé par un usager : « mon IMAP et bf_email ne se synchronisent pas
toujours ». Mesuré en réconciliant les dossiers IMAP vivants contre les
en-têtes `Message-ID` déjà en base, plutôt que déduit.

🔴 L'ingestion vive ET la réconciliation ne lisaient toutes deux que
`INBOX` et `Sent`. Un message sorti de l'INBOX avant qu'une passe le voie,
archivé du téléphone ou déplacé par une règle du serveur, n'était **jamais**
capté, et le rattrapage aux six heures ne pouvait pas le retrouver puisqu'il
ne regardait pas là où il était rendu. Le trou était permanent et rien ne le
signalait ; la boîte mesurée portait deux arbres d'archive, dont un que rien
ne nommait dans Odoo.

### Changed

- La réconciliation relit **tout ce que le serveur liste**, moins le bruit
  (corbeille, brouillons, indésirables, et une liste de motifs configurable).
- 🔴 Gmail ne se lit pas aux noms de dossiers : la liste des dossiers rend
  maintenant les attributs d'usage spécial de `LIST` (RFC 6154), `\All` est
  écarté (il porte tout le compte et remontre chaque message sous chacune de
  ses étiquettes), `\Flagged` et `\Important` aussi, et `\Sent` est ajouté
  quel que soit son nom. Sans ça, le côté envoyé restait muet sur tout
  locataire Gmail.
- Un message capté dans un dossier de classement naît « Traité », donc aucun
  téléphone ne sonne pour du courrier d'il y a deux mois.
- Déduplication par paquet au lieu d'une requête par en-tête.
- Le miroir devient symétrique : désarchiver au webmail remet la ligne dans la
  boîte, là où il ne savait que poser « Traité ».

## [18.0.11.38.0] - 2026-09-18

Les abonnés de la fiche, au poste : classer ne notifie plus, et le composeur
les montre en pastilles retirables.

### Changed

- **Classer un courriel pose une note interne.** `bf.email._import_into_chatter`
  pose `mail.mt_note` par défaut, là où il posait « Discussion ». Les deux
  chemins du poste en héritent, l'assistant « Lier à un dossier » et la
  création d'une fiche depuis un courriel. Classer un courriel reçu n'en fait
  pas un envoi : le geste range une trace, il n'écrit à personne. Le téléphone
  se comporte ainsi depuis la 18.0.11.36.0. Un appelant qui veut vraiment
  prévenir les abonnés passe `mail.mt_comment` en le sachant.
- **Le composeur montre les abonnés de la fiche, et ils sont retirables.** Deux
  champs neufs sur `mail.compose.message` : `bf_abonnes_ids`, des pastilles
  **cochées** à l'ouverture, et `bf_abonnes_initiaux_ids`, la même liste telle
  qu'elle était. C'est leur différence qui fait le retrait. Sans geste, l'envoi
  part exactement comme avant. Le noyau affichait déjà ces abonnés, en gris,
  cinq au maximum, la partie gauche de l'adresse seulement, et rien à retirer.
- Retirer quelqu'un le sort de l'envoi **et** de l'en-tête « À ». L'ajouter en
  fait un destinataire à part entière, dans le « À » du courriel.

### Fixed

- Un message écrit depuis une fiche partait aussi à ses abonnés, portail
  compris, et ce n'est pas seulement une copie de plus : le composeur regroupe
  tout le monde dans un seul courriel, et chaque copie sort avec le même
  « À ». Le fournisseur y lisait l'adresse du client, et l'inverse. Prouvé par
  un envoi SMTP réel au banc, avec le code de la production : une réponse
  adressée à un seul fournisseur, sur une fiche suivie par deux clients, part
  en trois copies dont l'en-tête porte les trois adresses.

### Notes

- 🔴 **Liste noire, pas liste blanche.** On ne coupe que ce qui a été retiré à
  l'écran. Une liste blanche couperait quiconque s'abonne ENTRE l'ouverture du
  composeur et l'envoi, et un destinataire perdu s'écrit exactement comme un
  envoi réussi. Un essai mesure ce cas.
- Un abonné retiré puis saisi dans le « À », le Cc ou le Cci reste
  destinataire : le geste explicite gagne sur le retrait.
- La garde voyage jusqu'au bout : dans les `kwargs` de `_notify_thread`, pour
  survivre au report des notifications, et dans `notification_parameters`, pour
  survivre à un envoi programmé.
- 🔴 Le retrait du poste et la garde du téléphone vivent dans **une seule**
  `_notify_get_recipients` : deux `def` du même nom dans une classe, et Python
  garde la dernière sans un mot.

### Tests

- Seize essais : le pré-remplissage (qui écrit est exclu, un interne qui lit
  ses avis dans Odoo aussi, un abonné sans adresse aussi), la parité quand rien
  n'est retiré, le retrait, le retrait contredit par une saisie explicite, un
  abonné arrivé après l'ouverture qui reçoit quand même, la survie au report et
  au programmé, la portée bornée à la fiche visée, et la non-régression de la
  garde du téléphone.
- Sept mutations, sept attrapées : chaque garde retirée fait tomber son essai.

## [18.0.11.37.1] - 2026-09-18

Rédaction épicène : le point médian disparaît des textes affichés.

### Changed

- Trois aides de champ écrivaient « ce·tte utilisateur·trice » au point médian.
  C'est le seul procédé que l'Office québécois de la langue française
  déconseille explicitement, et le seul qui nuit vraiment à l'accessibilité :
  trois lecteurs d'écran en donnent trois résultats différents. Remplacé par
  « cette personne », sans doublet.

## [18.0.11.37.0] - 2026-09-16

Le composeur du téléphone, deuxième version.

### Added

- `/config` annonce `compose_api: 2`, les adresses d'envoi vérifiées
  (`identities`, avec la signature que l'envoi posera) et `recipient_groups`.
- `GET /reply/prepare` : les destinataires, l'objet et l'adresse d'une réponse,
  calculés comme à l'envoi mais AVANT d'écrire, et sans créer de fiche contact.
  Le téléphone les montre et renvoie la liste retouchée.
- `/reply` et `/compose` acceptent `bcc`, `subject` (en réponse), `identity_id`
  et `scheduled_ms`.
- Envoi programmé depuis le téléphone, par le même `action_schedule_message`
  que le poste ; `GET /scheduled` et `POST /scheduled/unschedule`, qui remet
  l'envoi en brouillon du poste sans rien effacer. Une réponse programmée ne
  marque pas le courriel « répondu ».

### Fixed

- 🔴 **L'adresse en copie cachée partait chez les autres destinataires.**
  `mail_composer_cc_bcc` ajoutait `X-Odoo-Bcc: <adresse cachée>` au
  dictionnaire d'en-têtes que le noyau PARTAGE entre toutes les copies : chaque
  copie, celles des « À » et des « Cc » comprises, sortait avec l'adresse du
  destinataire caché dans sa source. Prouvé par un envoi SMTP réel au banc avec
  le code de la production, quatre copies sur quatre.
- Le même module retirait la DERNIÈRE copie quand un Cc doublait une copie
  personnelle, souvent celle du destinataire caché, et choisissait le
  destinataire SMTP de chaque copie en dépilant une file rangée dans un `set`,
  donc au hasard du germe de hachage.
- 🔴 Une majuscule dans une adresse faisait refuser une copie AVANT qu'elle
  dépile la file, et chaque copie suivante partait chez le destinataire de la
  précédente, copie cachée comprise.
- `models/mail_mail.py` ne se sert plus de la file : il demande au noyau sa
  liste sans la réécriture du module, donne à toutes les copies le même « À »
  et le même « Cc » écrits avec les adresses NORMALISÉES, une copie par
  destinataire, des en-têtes propres à chacune et `X-Odoo-Bcc` à la seule copie
  cachée, puis laisse le noyau choisir le destinataire SMTP de chaque copie.
  Une copie refusée n'a plus d'effet sur ses voisines.
- 🔴 **Un envoi programmé partait sans sa copie conforme, et aux abonnés.**
  `mail.scheduled.message` ne relisait de son composeur que les clés de sa
  liste blanche : ni le Cc, ni le Cci, ni la portée « destinataires saisis
  seulement » du téléphone. Le cron postait donc sans copie, au poste aussi, et
  pour un programmé du téléphone, aux abonnés de la fiche, portail compris.
- Une réponse sans `identity_id` part désormais de la boîte qui a reçu, comme
  au poste : le téléphone répondait toujours depuis l'adresse principale, y
  compris à un courriel reçu sur une autre boîte.
- Un refus de l'API mobile ANNULE la transaction. Rendre un 400 était un retour
  normal pour Odoo, qui validait le jeton anti-doublon réservé avant les
  gardes : le téléphone corrigeait, renvoyait, lisait « doublon » et affichait
  « envoyé » alors que rien n'était parti.
- Le jeton est réservé AVANT l'heure programmée et l'adresse, donc un programmé
  rejoué après son heure ne part pas deux fois.
- L'avis « A scheduled message could not be sent » ne va plus qu'à son auteur :
  il héritait du Cc et du Cci du programmé, corps compris.
- « Envoyer maintenant » un programmé ou un brouillon à copies force l'envoi,
  au lieu d'être reporté puis rejoué sans la copie.
- La citation d'une réponse du téléphone est signée de l'adresse choisie, et
  non de la boîte qui a reçu.
- Les pièces d'un programmé du téléphone attendent sur le programmé, comme au
  poste : elles n'apparaissent sur la fiche qu'à l'envoi.

## [18.0.11.36.4] — 2026-09-15

La garde des destinataires survit au report des notifications.

### Fixed

- 🔴 Un envoi différé recalculait ses destinataires SANS la garde. Odoo jette
  la liste filtrée dès qu'une `scheduled_date` est posée, ne garde que
  `notification_parameters`, et le cron rappelle `_notify_thread` depuis son
  propre environnement, avec `msg_vals=False` : la garde (S-M6) ressortait
  sans rien filtrer, et les abonnés recevaient trente secondes plus tard ce
  que l'envoi immédiat leur avait refusé. La portée voyage désormais dans les
  `kwargs`, que le noyau sérialise avec la programmation et rend au cron.
- ⚠️ Elle se DÉCLARE : le noyau refuse tout paramètre de notification inconnu
  (`_raise_for_invalid_parameters`), donc `_get_notify_valid_parameters`
  l'ajoute à la liste. Sans cette déclaration, la faire voyager lève
  `ValueError` sur tout envoi gardé.
- Les deux chemins du téléphone forcent l'envoi — le composeur pose
  `force_send` en fiche unique — donc rien ne change pour eux. C'est la
  garantie qui devient inconditionnelle, quel que soit le module de report
  installé.

### Tests

- Un envoi gardé, différé pour de bon, puis le cron joué : le destinataire
  saisi est notifié, les abonnés non. Sans la portée dans les `kwargs`, les
  deux abonnés le sont.
- Le témoin du poste qui lisait zéro est réparé : il posait le contexte sur le
  courriel et jamais sur la fiche visée, alors que c'est la fiche qui poste.

## [18.0.11.36.3] — 2026-09-15

Un brouillon envoyé du téléphone ne va qu'à ses destinataires.

### Fixed

- 🔴 `mobile_draft_send` (`/draft/send`) postait le brouillon sans la garde de
  la 11.36.0 : les abonnés de la fiche, portail compris, en recevaient une
  copie. Le brouillon suit maintenant la même règle que la réponse et le
  courriel neuf écrits au téléphone (S-M6).

### Tests

- Deux essais neufs dans `test_mobile_notifications` : le brouillon du
  téléphone et, en contrôle, le même brouillon envoyé par le poste. Sans le
  correctif, l'essai du téléphone tombe. Les essais témoins posent
  `mail_defer_seconds=0` : là où `mail_post_defer` est installé, la
  notification est différée et un essai lirait zéro.

## [18.0.11.36.2] — 2026-09-15

L'onglet « Pièces jointes » d'un courriel reçu par IMAP ne montrait jamais ses
pièces dans le navigateur.

### Fixed

- 🔴 **L'encadré des pièces du message brut, et son bouton « Extraire les
  pièces jointes », ne s'affichaient pas dans le client web.** La fiche y est
  lue avec `bin_size=True`, et `raw_rfc822` y vaut alors sa taille
  (« 156.46 Kb »), pas le message : le décodage levait, le listing rendait une
  liste vide et l'encadré restait caché. Le listing relit désormais le brut
  sans ce contexte ; le cache d'un `Binary` dépend de `bin_size`, la relecture
  rend donc bien les octets. Le défaut datait de la 11.22.0, qui avait posé
  l'encadré, et touchait toute ligne IMAP avec pièces. Les essais d'alors
  lisaient sans `bin_size`, et passaient. Aucune colonne, aucune migration.

### Tests

- `test_pieces_brutes_bin_size` lit la fiche comme la lit le navigateur, avant
  et après « Extraire ». Sans le correctif, l'essai de l'encadré tombe avec le
  message attendu.

## [18.0.11.36.1] — 2026-09-15

Chaque boîte porte sa couleur jusqu'au téléphone.

### Added

- `config.accounts[].color` : la couleur de l'avis du compte (`popup_color`)
  en `#RRGGBB`, vide quand aucune n'est choisie. L'app en peint la boîte dans
  la liste et dans le filtre par compte ; une app plus ancienne ignore la clé.
- `counts.by_account` : les mêmes totaux, boîte par boîte, dans toute réponse
  qui porte `counts`. Les sections d'une liste filtrée sur une boîte comptent
  cette boîte ; la pastille de l'onglet garde le total, qui n'est pas la somme
  des boîtes (un fil passé par deux boîtes compte une fois).

## [18.0.11.36.0] — 2026-09-14

L'app mobile : accord à l'appariement, push chiffré, envois du téléphone
bornés. Suite de l'audit de l'API mobile du 2026-09-08 ; une app plus ancienne
continue de fonctionner.

### Security

- 🔴 **Page d'accord à l'appariement (S-M1).** `GET auth/start` émettait le
  code et repartait aussitôt vers le schéma de l'app : une app tierce du
  téléphone qui déclare ce schéma pouvait ouvrir l'URL dans le navigateur où la
  personne est connectée et apparier un appareil sans qu'elle voie rien. Le GET
  valide la demande puis montre ce qui est demandé (compte, appareil, accès) ;
  seul le POST « Autoriser » de `auth/consent`, jeton CSRF compris, émet le
  code, après avoir tout revalidé. « Refuser » revient à l'app en
  `error=access_denied`. Page sans JavaScript, jamais dans un cadre.
- **Push chiffré (C-M3).** `register_push` accepte `p256dh` et `auth` ; un
  appareil qui les a remis reçoit ses poussées chiffrées en RFC 8291
  (`aes128gcm`, clé éphémère par message) et ne reçoit plus jamais de clair.
  La réponse dit ce que le serveur chiffre (`webpush`, `webpush_types`). Deux
  champs neufs sur `bf.email.mobile.device`, protégés comme le jeton et
  effacés avec l'endpoint. Sans clés, le JSON part en clair comme avant.
- **Les envois du téléphone ne vont qu'à qui on les adresse (S-M6).** Classer
  un courriel depuis le téléphone l'importe en note interne, et une réponse ou
  un courriel neuf écrit au téléphone part aux destinataires saisis (À, Cc)
  sans les abonnés de la fiche, portail compris. Le poste ne change pas : il
  montre ces abonnés avant l'envoi.

### Added

- **Pastille de la boîte.** `_mobile_counts` rend `inbox_unread`, les non-lus
  de la boîte de réception seulement ; `unread` comptait aussi la sourdine et
  ce qui est rangé hors de l'INBOX du serveur.

## [18.0.11.35.2] — 2026-09-14

Répondre à un courriel qui cite une image d'un autre domaine faisait tomber
l'envoi.

### Fixed

- 🔴 **« Tainted canvases may not be exported » à l'envoi.** Avant qu'un
  courriel quitte le composeur, Odoo redessine chaque image `.svg` et `.webp`
  sur un canevas et la remplace par le PNG qu'il en relit (`convertToPng`,
  `mail/.../html_mail_field/convert_inline.js`). Le navigateur refuse de
  relire un canevas qui a reçu une image d'un autre domaine servie sans
  en-tête CORS : `toDataURL` lève `SecurityError`, toute la passe s'arrête et
  le courriel ne part pas. Il suffisait de répondre à une annonce du site de
  l'instance quand le site est servi sous `www.` et le poste sur le domaine
  nu. Le code est le même dans Odoo 18.0 en amont.
- `convertToPng` est privée à son module et ne se patche pas.
  `static/src/js/bf_email_inline_cross_origin.js` enveloppe donc
  `HtmlMailField.getInlinedEditorContent` et, le temps de la passe seulement,
  fait noter à `drawImage` l'adresse de l'image reçue par chaque canevas ; un
  `toDataURL` que le navigateur refuse rend cette adresse au lieu de lever.
  L'image repart comme elle est arrivée, distante, avec sa taille fixée en
  attributs. Une image du même domaine est convertie en PNG comme avant.
  Aucun changement Python, aucune colonne.

### Tests

- Éprouvé dans Chromium avec le code d'Odoo recopié tel quel : sans la garde,
  l'erreur est reproduite ; avec la garde, 13 vérifications sur 13 (`.webp`
  et `.svg` d'une autre origine, fond `.webp`, conversion PNG conservée pour
  le même domaine, prototypes rendus après la passe, après deux passes
  simultanées et après une passe en erreur). Deux mutations du code en font
  tomber 4 chacune.

## [18.0.11.35.1] — 2026-09-13

Le téléphone montrait une boîte de réception vide depuis l'arrivée de la
sourdine, au-dessus d'une boîte pleine au poste.

### Fixed

- 🔴 **Les lignes d'avant la sourdine sortaient de la boîte du téléphone.**
  `is_muted` est arrivé en 18.0.11.34.0. Odoo n'écrit pas la valeur par défaut
  d'un booléen neuf dans les lignes qui existent déjà, puisque pour l'ORM NULL
  et faux se valent : sur une base réelle, la colonne est restée NULL sur
  toutes les lignes sauf celles arrivées après la montée. Le domaine Python
  `('is_muted', '=', False)` devient `is_muted IS NULL OR is_muted = false` et
  voyait tout ; le filtre du téléphone, du SQL écrit à la main,
  `is_muted = false`, écartait tout. Il transcrit maintenant ce que l'ORM
  génère : `IS NOT TRUE` pour les booléens (boîte, non lus, non classés), et un
  dossier IMAP vide compte comme absent, comme un Char à `False`. Aucune
  écriture en base.

### Tests

- L'essai de parité entre le domaine et le SQL mobile comparait bien les deux
  sur les mêmes lignes, mais ces lignes naissaient par l'ORM, qui écrit
  `false` : il éprouvait une population qui n'existe pas en production.
  `test_boite_mobile_lignes_anciennes` pose la population réelle (NULL,
  dossier vide) et vérifie la liste de l'app et la pastille, pas seulement le
  SQL. Ses cinq essais tombent sur la 18.0.11.35.0.

## [18.0.11.35.0] — 2026-09-13

La détection d'absence à l'agenda ne voyait pas les deux tiers de l'agenda, et
le répondeur exigeait qu'on ait rédigé un gabarit avant de pouvoir s'armer.

### Fixed

- 🔴 **L'organisateur ne dit plus qui est absent.** `_cron_sync_calendar`
  cherchait `calendar.event.user_id = user`. Sur un agenda tenu par une
  synchronisation, les événements ont pour organisateur ET pour `create_uid` le
  superutilisateur, parce que c'est sous son identité que la synchronisation
  écrit : mesuré sur une base réelle, les deux tiers d'une année entière. La
  recherche lit maintenant **l'organisateur ou les participants**, et une
  invitation **déclinée** n'arme rien, puisqu'elle dit le contraire d'une
  absence.
- 🔴 **Une occurrence de récurrence n'arme plus rien.** Le motif attrape
  `f[ée]ri[ée]`, et un jour férié annuel est une seule chaîne de récurrence qui
  court sur des siècles. Les deux défauts se masquaient l'un l'autre : corriger
  le premier seul aurait armé un répondeur pour un férié, chaque année,
  indéfiniment.
- 🔴 **La date de retour se lisait dans le fuseau du LECTEUR.** `_placeholders`
  prenait `context_timestamp`, c'est-à-dire le fuseau de l'utilisateur courant :
  une absence qui finit à 23 h 59 s'annonçait au lendemain chez un
  correspondant situé plus à l'est. C'est le fuseau de la **personne absente**
  qui fait foi, et le défaut ne se voyait nulle part, puisque personne ne lit
  son propre courrier sortant. La date se rend aussi en `d MMMM y` plutôt qu'au
  format court, ambigu hors du Québec (« 09/17/2026 »).

### Added

- **`_absence_seed(user)`, le point d'accroche du texte.** La détection à
  l'agenda exigeait un « message type » personnel : sans lui, la passe sautait
  son tour en silence. C'est ce préalable qui expliquait qu'un répondeur
  complet, en service depuis des semaines, n'ait **jamais** été armé sur aucune
  base. Un module qui porte un message par défaut surcharge désormais cette
  méthode, et la règle qui reste est la bonne : **sans texte, on ne répond
  pas** — un gabarit vide envoyé à un client coûte plus cher qu'un silence.
- **Un plafond de durée** (`bf_email.absence_calendar_max_days`, 90 jours par
  défaut) : ceinture pour le titre malheureux posé sur un événement d'un an. Un
  répondeur allumé trop longtemps ne se voit pas.

## [18.0.11.34.0] — 2026-09-13

La recherche voit enfin le corps entier, un fil se met en sourdine, et nos
envois sans réponse ont leur dossier.

### Added

- **`body_text`, le corps entier, avec un index trigrammes.** `body_preview`
  est un `Char(300)`, et c'était le SEUL champ de corps que lisaient les quatre
  surfaces de recherche (la boîte OWL, la vue liste, la palette de commandes, le
  téléphone) **et le moteur de règles**. Mesuré sur une base réelle : **11,2 %
  du texte reçu était indexé**, et 92,5 % des corps dépassaient la coupe. Une
  règle écrite sur un mot du deuxième paragraphe ne se déclenchait jamais, en
  silence. ⚠️ Un `ilike` sur `body_html` aurait cherché dans les attributs de
  style, les URL de pistage et les images en base64 : le texte est extrait UNE
  FOIS, à l'écriture. L'index n'est posé que si `pg_trgm` existe.
- **Une grammaire d'opérateurs** dans la boîte : `de:`, `à:`, `cc:`, `objet:`,
  `corps:`, `fiche:`, `boite:`, `cat:`, `pj:`, `avant:`, `après:`, `est:`
  (douze états), et les phrases entre guillemets. ⚠️ Une clé inconnue redevient
  un mot ordinaire : refuser la ligne apprendrait à ne plus jamais écrire de
  deux-points, et un objet de courriel en contient plus souvent qu'un usager ne
  vise un opérateur.
- **La sourdine d'un fil** (`bf.email.thread.mute`). Mesuré sur une base
  réelle : 164 fils portent trois messages reçus ou plus sans qu'on y ait
  jamais répondu, 618 lignes en tout. Une règle sort un EXPÉDITEUR, pas un FIL.
  ⚠️ Le drapeau vit sur la LIGNE (`is_muted`) parce que les deux autres
  transcriptions du domaine de la boîte, le SQL du téléphone et le JavaScript du
  badge, ne savent pas interroger une table de sourdines. Un message qui rejoint
  un fil en sourdine naît en sourdine.
- **Le dossier « Relance à faire »** : les fils dont le dernier message est de
  nous et qui n'ont rien reçu depuis. Posé par un cron, parce que « le dernier
  message du fil » n'est pas une expression qu'un domaine ORM sait dire.
- **Le désabonnement lu dans les en-têtes** : `List-Unsubscribe` et le clic
  unique de la RFC 8058, avec un bandeau dans l'aperçu et un panneau des
  abonnements classé par volume. ⚠️ Le POST sort vers une URL écrite par
  l'expéditeur : il passe par la garde anti-SSRF déjà écrite pour les points de
  poussée, plutôt que par une deuxième qui finirait par dire autre chose.
- **Les petits gestes** : `z` annule la dernière action, `?` ouvre enfin la
  grille des raccourcis, `Maj+U` marque tout un dossier comme lu, une corbeille
  (⚠️ refusée sur une ligne classée sur une fiche : le message appartient à son
  dossier), le rappel de pièce jointe oubliée, la règle créée depuis le courriel
  ouvert, le rattachement de contact, « Envoyer et classer », et un assistant de
  ménage qui compte avant d'agir.
- **La lecture par conversation au poste**, en option. ⚠️ Et la mesure dit de ne
  pas en attendre un miracle : le pli ne retire que **4,3 %** des lignes d'une
  boîte réelle, parce que 11 157 fils sur 12 746 tiennent en un seul message.
  C'est un confort de lecture, pas un gain de volume, et c'est pourquoi ce n'est
  pas le défaut.
- **L'assistance de Gen** : résumé d'un fil, réponse proposée. ⚠️ **Éteinte tant
  que personne ne l'allume**, et son texte n'est **jamais écrit sur la ligne** :
  le stocker le ferait entrer dans la recherche, les sauvegardes et le
  calendrier de conservation. Le module s'installe et tourne sans le pont.

### Changed

- Le moteur de règles lit `body_text` : « Corps du message » veut enfin dire le
  corps, et non ses trois cents premiers caractères.

## [18.0.11.33.0] — 2026-09-13

Trois choses qui étaient fausses depuis longtemps sans que rien ne le dise.

### Fixed

- 🔴 **Les images distantes n'étaient parquées que sur le TÉLÉPHONE.** Au poste,
  ouvrir un courriel annonçait la lecture à l'expéditeur, avec l'heure et
  l'adresse IP. Mesuré sur une base réelle : **7 189 reçus portent une image
  distante**, et 172 des 250 plus récents portent une image de 1 pixel. La
  défense déménage dans `bf.email._body_html_blocked`, une seule fois pour les
  trois surfaces, et un essai compare les deux sorties pour qu'elles ne puissent
  plus diverger. ⚠️ Son interrupteur d'instance est le seul du module dont
  l'absence vaut OUI : le défaut d'une protection est la protection.
- 🔴 **« Hors heures » lisait le fuseau du LECTEUR.** La version précédente avait
  corrigé l'heure UTC en heure du propriétaire ; c'était encore le mauvais
  fuseau. Kooti et al. 2015 mesure l'heure locale de **celui qui écrit**, et
  l'en-tête `Date:` la porte (400 reçus récents sur 400 en ont un lisible). Avec
  un propriétaire à l'autre bout du monde, les heures de bureau du pays de
  l'expéditeur tombaient la nuit : **10 570 lignes sur 16 178** marquées à tort.
  Une machine qui date en UTC ne reçoit plus de signal du tout : elle n'a pas de
  journée de travail.
- 🔴 **La recette « calendar » du catalogue ne pouvait JAMAIS se déclencher.**
  Elle cherchait `Content-Type: text/calendar` dans `raw_headers`, qui ne garde
  que le PREMIER NIVEAU, alors qu'une invitation est un multipart dont une
  PARTIE porte ce type : **0 ligne sur 8 432**. D'où `has_calendar_part`, posé à
  la collecte comme `has_attachments`, et `is_invitation` qui s'y adosse avec un
  repli sur l'objet.
- **Le motif des expéditeurs automatiques** ne reconnaissait qu'**une** des
  1 357 lignes encore en boîte : `donotreply@` sans traits d'union,
  `nepasrepondre@`, `notifications@`, `alerts@` lui échappaient tous. Élargi, il
  en reconnaît 312, sans un seul faux positif sur le corpus d'épreuve.
  ⚠️ `auto@` reste dehors, trop large.

### Added

- Un bouton « Cocher les recommandées qui manquent » dans les règles courantes.
  ⚠️ Le semis d'usine ne passe QU'UNE FOIS, au premier compte : quand le
  catalogue grandit, les comptes plus anciens ne reçoivent rien, et personne ne
  le remarque.

## [18.0.11.30.0] — 2026-09-09

### Changed

- 🔴 **Les avis d'arrivée forment une file, et le survol gèle le décompte.**
  Renversement assumé du plafond de trente secondes. Avant : un minuteur par
  avis, tous partis en même temps, et l'avis déclaré `sticky` précisément pour
  que le `freeze`/`refresh` d'Odoo ne puisse pas l'étirer à la souris. Cinq
  courriels arrivés dans la même passe s'effaçaient donc tous les cinq huit
  secondes plus tard, alors qu'on ne peut en traiter qu'un.
  Maintenant : **un seul minuteur, celui du plus ancien avis affiché**. Les
  autres attendent leur tour, barre pleine et immobile, et chaque courriel a
  ses huit secondes à lui. Et **pointer n'importe quel avis de la pile arrête
  le décompte et le remet à neuf** : à la sortie de la souris il repart en
  entier, pas là où il en était.
  Le prix, payé en connaissance de cause : deux fenêtres ouvertes n'éteignent
  plus le même avis au même instant — chacune a sa file et son survol, donc son
  horloge. `sent_ms` reste lu, mais comme **date de péremption à l'arrivée**
  seulement : c'est encore lui qui jette les avis rejoués par le bus au réveil
  du navigateur, et il ne touche plus au décompte.
  Le survol passe par un écouteur `mouseover` à nous : le `props.freeze` du
  gabarit standard est branché sur `freezeAll`, et pour un avis `sticky` c'est
  une fonction vide. Impossible de s'y greffer.
  La pile est bornée à huit avis ; au-delà, le plus ancien cède sa place —
  c'est celui qui décomptait, donc celui qui allait partir.

- 🔴 **« Hors heures » se calculait en UTC.** `is_late_night` lisait
  `rec.date.hour`, et `date` est un datetime naïf en UTC : 08 h-18 h UTC valent
  04 h-14 h sur la côte est, donc **tout courriel reçu après 14 h était marqué
  « hors heures »**. Mesuré sur une boîte réelle avant correction : trois
  entrants sur quatre. Le calcul passe dans le fuseau du **propriétaire de la
  ligne** — c'est sa journée de travail qu'on qualifie — et une migration
  recalcule le champ stocké en SQL, un `UPDATE` par fuseau distinct.
  Le drapeau n'est affiché que sur le formulaire : il ne pondère aucun tri,
  aucune recherche, aucun score. Ce qui se répare est un affichage, pas une
  décision qui aurait été prise de travers.

### Added

- **Un bouton « Vu »**, quatrième de l'avis. Le X du coin ferme déjà l'avis
  sans toucher au message, mais seulement dans la fenêtre où on clique — un
  avis s'affiche dans TOUTES les fenêtres ouvertes, puisque le bus diffuse au
  partenaire. « Vu » repasse par le serveur (`popup_mark_seen`), qui rediffuse
  un `kind: "seen"` sur le même canal, et les autres fenêtres l'écartent.
  ⚠️ **Aucune écriture sur la ligne** : ni `is_handled`, ni `status`, ni recopie
  IMAP. Rien à persister non plus pour qu'elle ne revienne pas — `_sync_account`
  n'annonce que les lignes dont l'`id` dépasse le repère de la passe, donc un
  courriel n'est annoncé qu'une fois, et « Vu » ne reporte rien.

- **Une teinte de barre par compte** (`bf.email.account.popup_color`, six
  choix). Reconnaître que ça atterrit dans la boîte générale plutôt que dans la
  nominative, sans lire le nom du compte. La couleur voyage par un `related`
  lu dans la même lecture ORM que l'objet — pas par une clé de plus dans la
  charge utile, que le bus livre sans consulter aucune règle. Un report échu
  garde son orange : il passe devant la couleur du compte.

- **`popup_skip_bulk`** (défaut **oui**), par compte : un courriel portant
  `List-Unsubscribe` ou venu d'un domaine d'envoi connu (`is_bulk`) reste dans
  la boîte et ne fait pas surface. Mesuré sur une boîte réelle : un peu plus
  d'un entrant sur cinq porte ce signal. Le critère est l'en-tête et non la
  catégorie `marketing`, qui se corrige à la main et se tromperait sur un vrai
  client.

- **Cliquer le corps de l'avis vaut « Ouvrir ».** Les boutons, la croix et les
  liens gardent leur rôle, et un clic qui termine une sélection de texte
  n'ouvre rien.

- **Deux arrivées d'un même fil ne font qu'un avis** (« 2 dans ce fil »).
  Regroupé sur `thread_root_id`, dans la rafale d'une même passe : sans ça deux
  messages se volent leur tour de file pour dire deux fois la même chose. Les
  boutons agissent sur le plus récent ; « Vu » écarte le groupe entier. La
  rafale coûte désormais **une** lecture ORM au lieu d'une par message, et
  c'est un `searchRead` : une ligne effacée entre l'envoi et l'affichage
  disparaît du résultat au lieu de faire taire tout le lot.

## [18.0.11.29.0] — 2026-09-09

### Added

- **Le mode « ne pas déranger » se voit sans cliquer.** Tant qu'il est armé, la
  photo de profil porte un **cerne ambre** et une petite pastille **« zzz »**,
  avec en infobulle la raison et l'heure de fin. Il ne se voyait jusque-là que
  dans les Préférences et dans le menu déroulant, donc seulement quand on allait
  le chercher : un silence qu'on a oublié d'éteindre ne se remarque pas, c'est
  exactement son problème.
  ⚠️ Une héritée `t-inherit` sur la balise `<img>` de `web.UserMenu`, jamais
  une redéfinition : redéfinir emporterait la barre de navigation entière au
  prochain changement d'Odoo, alors qu'un `xpath` sur `o_user_avatar` casse
  **bruyamment** à la montée si la classe disparaît.
  ⚠️ `useState` sur l'état partagé et non une simple lecture : sans lui le
  cerne n'apparaîtrait qu'au prochain rendu de la barre, c'est-à-dire au
  rechargement de la page, et un mode armé par l'agenda passerait inaperçu.
  ⚠️ Ambre et non le bleu de la marque : le bleu dit « nous », pas
  « attention », et il ne tient pas sur les deux thèmes.
  ⚠️ `box-shadow` et non `border` : une bordure changerait la taille de
  l'image et ferait sauter la barre d'un pixel à chaque bascule.

## [18.0.11.28.0] — 2026-09-09

### Added

- **Les quatre durées dans le menu de la photo de profil** : 15 minutes,
  30 minutes, 1 heure, indéfiniment.
  ⚠️ `web.UserMenu` ne connaît que `item`, `switch` et `separator` : il n'a
  pas de volet déroulant, et le menu « Plus » d'Odoo lui-même aplatit plutôt
  que d'en faire un. Les durées sont donc quatre entrées, montrées
  **seulement quand le mode est éteint**. Armé, le menu retombe à une seule
  ligne, celle qui l'éteint, et elle dit la raison et l'heure de fin.
  ⚠️ L'heure de fin est convertie avant d'être affichée : le serveur rend de
  l'UTC, et la découper afficherait Greenwich, soit plusieurs heures d'écart
  selon le fuseau.

- **« Indéfiniment »** (`res.users.bf_dnd_manual_forever`), aussi dans les
  Préférences.
  ⚠️ Un **booléen**, pas une date lointaine : une échéance en 2099 se lirait
  comme un réglage accidentel, et le résumé de sortie n'arriverait jamais.
  Poser une durée l'efface, et l'éteindre le lève : les deux réglages ne
  coexistent jamais.

## [18.0.11.26.0] — 2026-09-09

### Fixed

- 🔴 **La page des Préférences ne s'ouvrait plus du tout.** La sélection de
  fuseau des heures calmes appelait `self.env["res.partner"]._tz_get()`, or
  `_tz_get` est une **fonction de module** d'
  `odoo.addons.base.models.res_partner`, pas une méthode de modèle :
  `AttributeError`. Et comme une sélection appelable n'est évaluée qu'au
  `fields_get`, ce n'est pas ce champ-là qui tombait, c'est **toute la page**,
  avec un `RPC_ERROR` sur `res.users`.
  ⚠️ Ni la montée ni un `get_view` (singulier) ne le voyaient : seul
  `get_views` (pluriel) passe par `fields_get`, et c'est ce que le client
  appelle. Un test emprunte désormais ce chemin-là.

### Added

- **La bascule « ne pas déranger » dans le menu de la photo de profil**, au
  premier rang, sous forme d'interrupteur. Un clic pose une heure de silence,
  un second le lève. L'état vient de `res.users.bf_dnd_state()` et suit le
  canal `bf_dnd/state`, donc un mode armé par l'agenda ou dans une autre
  fenêtre s'y voit aussi.
  ⚠️ L'entrée **ne s'affiche pas** chez un locataire qui n'a pas allumé
  `bf_email.dnd_enabled` : montrer un interrupteur inerte à qui n'a rien
  demandé serait pire que de ne rien montrer.
  ⚠️ `getElements()` du menu rappelle chaque entrée à chaque ouverture, mais de
  façon **synchrone** : l'état est donc gardé côté client, chargé une fois au
  démarrage et tenu à jour par le canal.

## [18.0.11.25.0] — 2026-09-09

### Added

- **Mode « ne pas déranger ».** Trois entrées qui s'additionnent — une
  rencontre en cours, un interrupteur manuel avec une durée, des heures calmes
  — et deux sources qui se taisent : l'avis d'arrivée de courriel et le rappel
  d'agenda.
  **Rien n'est jeté et rien n'est poussé vers le téléphone à la place** : ce qui
  n'a pas fait surface est noté dans `bf.dnd.held` et rendu en un seul résumé à
  la sortie, les rencontres en première ligne.
  ⚠️ « Occupé » ne veut pas dire « en rencontre ». Mesuré sur trente jours d'un
  agenda réel, `show_as = busy` seul vaut trois fois plus d'heures, parce qu'il
  avale les plages qu'on se réserve pour soi. La règle retenue est **occupé +
  plus d'un participant + hors journée entière**. Deux filtres qui paraissent
  évidents ont été écartés à la mesure : le RSVP accepté (la grande majorité
  des lignes restent à `needsAction`, un agenda CalDAV n'apportant aucun RSVP)
  et le lien de visioconférence (présent sur moins de la moitié des
  rencontres).
  ⚠️ Les heures calmes ont leur **propre fuseau**, distinct de celui de la fiche
  contact : ce champ-là suit souvent le lieu de résidence, et une fenêtre de
  22 h à 8 h lue dans un fuseau lointain vaut une journée de travail entière
  passée sous silence.
  🔴 **Le garde serveur ne suffisait pas côté agenda.** `get_next_notif` rend
  les alarmes des 24 **prochaines heures** et le client les arme avec un
  `setTimeout` : mesuré, des poussées portant un `timer` de plus de 72 000
  secondes, soit un rappel armé vingt heures à l'avance, qu'aucun garde serveur
  ne peut plus retenir. Le canal `bf_dnd/state` fait rejouer
  `/calendar/notify` au client à chaque bascule, ce qui efface ses minuteurs à
  l'entrée et les repose à la sortie — et le réarmement est aussi nécessaire
  que l'effacement, puisqu'après un sondage vide `lastNotifTimer` vaut 0 et le
  client ne reprogramme plus rien.
  **Défaut éteint à l'instance** (`bf_email.dnd_enabled` absent = non) : un
  `-u` ne doit changer le comportement de personne.

- **Une règle peut faire taire une ligne** : l'action *Pas d'avis à l'écran*
  pose `bf_no_popup`, et le courriel reste dans la boîte de réception sans
  surgir. Pour les émetteurs qui battent — un service de surveillance qui
  alterne « Warning » et « Recovered » produit deux courriels par cycle, et
  aucun des deux ne mérite d'interrompre une rencontre. À ne pas confondre avec
  *Sortir de la boîte de réception*, qui, lui, archive.

## [18.0.11.24.0] — 2026-09-09

### Added

- **« Répondre à tous » dans le menu « ... » du chatter.** Le chatter n'offrait
  que « Répondre », qui n'adresse que l'expéditeur : répondre à un fil de quatre
  personnes voulait dire retaper trois adresses, ou sortir d'Odoo. La nouvelle
  entrée met l'expéditeur dans « À » et le reste du fil en « Cc ». Elle
  n'apparaît que sur les messages qui sont des courriels, jamais sur une note
  interne ni sur une notification système.
- Les trois sources de destinataires s'**additionnent** au lieu de s'exclure :
  le miroir `bf.email`, les champs `email_to` / `email_cc` de `mail.message`
  quand `mail_tracking` est installé, et les `partner_ids` / `recipient_cc_ids`
  du message. Élire la mieux fournie perdait les destinataires que les autres
  connaissaient seules.
- Quand le calcul ne trouve personne, le bouton le dit au lieu d'ouvrir un
  composeur vide : un composeur sans destinataire poste un message qui ne
  notifie personne, sans que rien ne le signale.

### Fixed

- 🔴 **Un « Répondre à tous » ne met plus la passerelle en copie.** L'exclusion
  du catchall, du bounce et du « De » par défaut lisait trois clés
  d'`ir.config_parameter` qu'Odoo 18 a déménagées vers `mail.alias.domain`, et
  qui de toute façon portaient une partie locale comparée à une adresse
  complète : elle ne pouvait pas correspondre. Le catchall d'une instance étant
  le `To:` de tout courriel entrant, la réponse repartait vers la passerelle,
  qui l'aurait repostée dans le chatter d'où elle venait. Les alias de modèle
  (`mail.alias`) sont écartés pour la même raison. Vaut aussi pour le
  « Répondre à tous » de la boîte de réception, qui portait le même trou.
- **Un nom affiché qui contient une virgule ne compte plus pour deux
  destinataires.** `"Nom, Prénom" <adresse>` était coupé par un `split(",")` en
  deux adresses dont aucune n'existait ; le découpage passe désormais par
  `email.utils.getaddresses`.
- L'entrée voisine « Répondre » s'affichait en anglais même en français : le
  module tiers passe une chaîne nue, sans `_t()`. Elle est ré-enregistrée avec
  un titre traduisible et une place fixe dans le menu.

## [18.0.11.23.0] — 2026-09-08

### Security

- **Le jeton d'un appareil mobile n'est plus conservé en clair.** Seule son
  empreinte SHA-256 reste en base ; le jeton lui-même ne vit que le temps de
  parvenir à l'application. Une copie de la base ne remet donc plus un jeton
  utilisable entre les mains de qui la lit. Migration incluse : les lignes
  existantes sont converties sans que les téléphones s'en aperçoivent.
- **Le jeton de publication ntfy ne part plus vers n'importe quel hôte.** Il
  n'accompagne un envoi que si le point de terminaison est bien celui du serveur
  ntfy configuré. C'est un secret de serveur, et il suivait jusque-là le point
  de terminaison que l'appareil avait enregistré.
- **Le jeton et le propriétaire d'un appareil ne se modifient plus à la main.**
  Une écriture hors `sudo` sur ces champs est refusée : sans ça, un accès en
  écriture suffisait à forger un jeton ou à déplacer un appareil vers un autre
  usager.
- **Un appareil silencieux depuis quatre-vingt-dix jours perd son jeton.** Un
  téléphone perdu ou remplacé ne garde pas une porte ouverte indéfiniment.

## [18.0.11.22.1] — 2026-09-06

### Fixed

- 🔴 **La fiche d'un courriel classé pouvait refuser de s'ouvrir.** Passer
  `attachment_ids` de `related` à calculé avait fait perdre le `sudo`
  implicite : `related_sudo` vaut `True` par défaut. Un `mail.message`
  accroché à un enregistrement que le lecteur ne peut pas voir levait donc une
  `AccessError`, et comme le champ est dans le formulaire, ce n'était plus un
  onglet vide mais la fiche entière qui échouait.
- **L'encadré ne décode plus les pièces jointes pour en prendre la taille.**
  Il décodait chaque pièce, à chaque ouverture de fiche, uniquement pour en
  mesurer la longueur : vingt mégaoctets décodés en mémoire pour afficher
  « 20 Mo ». La taille d'une partie base64 se calcule exactement depuis la
  charge encodée ; les autres encodages, qui portent des pièces courtes,
  restent décodés.
- **Deux pièces jointes du même nom ne fusionnent plus.** Le dédoublonnage à
  l'extraction indexait par nom. Un message portant deux fois
  `image001.png` — ce qu'Outlook fait couramment — voyait le second transfert
  rendre deux fois le même fichier et perdre l'autre. Le suivi se fait
  désormais par file d'occurrences.

### Known limitation

- Les pièces matérialisées par un transfert **antérieur** à la 11.22.0 n'ont
  pas la marque `bf.email:part` et restent donc hors de l'onglet. Une
  migration qui marquerait toutes les pièces accrochées à une ligne `bf.email`
  serait pire que le mal : elle étiquetterait aussi les exports `.eml` et les
  fichiers postés dans le chatter de la fiche, ce que la marque existe
  précisément pour écarter. Une nouvelle extraction produit des pièces
  correctement marquées.

## [18.0.11.22.0] — 2026-09-06

### Fixed

- **L'onglet « Pièces jointes » ne montrait rien sur un courriel venu
  directement d'IMAP.** Le champ affiché était un `related` sur
  `mail_message_id.attachment_ids` : une ligne IMAP n'a pas de `mail.message`,
  donc la liste était vide — pendant que `has_attachments` et
  `attachment_count`, écrits à la collecte depuis l'analyse MIME, faisaient
  apparaître l'onglet et annonçaient le bon nombre. Le compteur et la liste
  venaient de deux sources qui ne parlaient pas de la même chose. Le champ est
  désormais calculé : les pièces du `mail.message` pour une ligne née du
  chatter, les pièces matérialisées pour une ligne IMAP.

### Added

- **Un encadré liste ce que le message brut contient**, nom, type et taille,
  tant que les pièces n'ont pas été matérialisées, et un bouton « Extraire les
  pièces jointes » les transforme en fichiers Odoo à la demande. L'extraction
  reste un geste explicite : ouvrir un courriel ne doit pas semer des
  `ir.attachment`, ce que l'API mobile respectait déjà en énumérant les parties
  MIME sans rien écrire. Un second clic, ou un transfert après extraction,
  réutilise les pièces existantes au lieu d'empiler des copies.
- Les pièces extraites portent la marque `bf.email:part`. Sans elle, l'export
  `.eml` et les fichiers postés dans le chatter de la fiche, accrochés au même
  enregistrement, passeraient pour des pièces jointes du courriel.

## [18.0.11.21.2] — 2026-09-06

### Fixed

- **Archiver plusieurs courriels d'affilée depuis le téléphone n'en perd
  plus.** Chaque appel authentifié de l'API mobile réécrivait « vu la
  dernière fois » sur la ligne d'appareil, dans la transaction de la
  requête. Deux appels simultanés du même téléphone — deux archivages
  rapprochés, ou un archivage pendant que la liste se relit — écrivaient la
  même ligne en même temps, et PostgreSQL refusait le second (`could not
  serialize access due to concurrent update`). Le refus sortait au moment de
  compter les pastilles, donc APRÈS le déplacement IMAP : le message quittait
  la boîte du serveur, la transaction Odoo était annulée, le téléphone
  recevait un 500 et remettait la ligne en boîte, et le miroir IMAP la
  marquait traitée cinq minutes plus tard. Onze occurrences dans les
  journaux de la seule nuit du 6 septembre. Le battement s'écrit désormais
  dans son propre curseur, au plus une fois la minute, et un conflit
  d'écriture qui surviendrait ailleurs dans la requête n'est plus converti en
  500 : il remonte à Odoo, qui rejoue la requête.

## [18.0.11.21.1] — 2026-09-05

### Fixed

- **The reading pane no longer throws "Cannot read properties of undefined
  (reading 'isDirty')" while the list is loading.** The controller subscribes to
  the `bf_email/changed` bus channel in `setup()`, which runs before the first
  list load has returned; a tick arriving in that window called `_busRefresh`
  500 ms later, and `this.model.root` only exists once `load()` has resolved —
  `RelationalModel` assigns it at the very end. The window reopens every time the
  list is opened, and a failed initial load leaves it open for good. The refresh
  now waits for the list to exist (retrying for 10 s, then giving up), and the
  post-load check reads the fresh root instead of assuming one is there.

## [18.0.11.21.0] — 2026-09-03

### Added

- **Recipient groups in the composer**, the way Outlook distribution lists work.
  A group carries hand-picked members, an optional filter over contacts, an
  owner, a "shared" flag, and the field its members land in (To, Cc or Bcc). It
  also owns a **contact record with no email address**, which is what lets you
  type its name straight into "To": the `onchange` replaces it with its members
  **on screen**, before anything is sent. That record is kept out of name search
  everywhere else in the instance, and only surfaces under the context flag the
  composer sets.
  Expansion has four entry points, deliberately: the `onchange`, so the list is
  visible while you write; the `partner_ids` and `partner_cc_ids` computes,
  because clearing a template resets them; and the send itself, as the last net
  against an RPC call that goes through no screen at all. A cap of 50 recipients
  applies **per group and to the union**, adjustable through a system parameter,
  with a warning past 10 since the composer sends one message in which every
  recipient reads the others' addresses.
  The feature ships **switched off**: `bf_email_management.recipient_group_enabled`
  is written as `0` with `noupdate` on install, and an administrator turns it on.
  On mobile, `mobile_search_contacts(include_groups=True)` and
  `/contacts?groups=1` return groups with their members already expanded; the
  flag is explicit so existing clients see no change.

## [18.0.11.19.0] — 2026-09-03

### Fixed

- **Changing the "From" now swaps the signature in the body.** The hook had been
  removed in 18.0.11.9.0, when the composer opened bare and the signature was
  added at send time, so there was nothing to swap. 18.0.11.13.0 put it back in
  the draft and the hook was never restored: since then, switching address
  changed the "From" and left the previous address's signature underneath. The
  replacement locates the block by its **CSS class** and compares normalised
  text only. It stands down in three cases: the signature lives at send time,
  the marker is missing or duplicated, or the block's text matches no identity's
  signature, meaning the writer edited it and a silent swap would destroy their
  work.

## [18.0.11.18.0] — 2026-09-03

### Fixed

- 🔴 **The sending-address selector was invisible to everyone since it shipped.**
  Its compute declared only `@api.depends_context("uid")`. With no FIELD
  dependency, Odoo never runs the compute during an `onchange`: the client
  received `bf_identity_count = 0` and `invisible="bf_identity_count < 2"` hid
  the row. Nothing showed server-side, since `get_view` listed the field and a
  direct read returned three identities; only the `onchange` path lied. Now
  anchored on `composition_mode`, and the field is renamed to "From".

## [18.0.11.17.0] — 2026-09-03

### Fixed

- **The signature follows the sending address.** All three paths (mailbox draft,
  composer preview, send) go through one cascade, `_signature_for_identity`: the
  identity's own signature, else the rendered signature of the company owning
  the identity's account, else the user's signature. The draft used to sign with
  the main company hard-coded, and since the body wins at send time the right
  signature never got its chance.

## [18.0.11.16.0] — 2026-09-03

### Security

- **Mobile pairing now requires PKCE.** An application scheme is not exclusive
  on Android: another app can declare the same return link, receive the pairing
  code instead of ours, and trade it for a bearer token on the person's mailbox.
  The `mobile_redirect_schemes` allowlist does not cover this; it closes the
  open redirect on the server, not the local interception of the code on the
  device. `bf.email.mobile.device` gains `pkce_challenge`; `/auth/start` refuses
  a pairing with no challenge and bounces back through the deep link with
  `error=pkce_required` rather than a dead-end page, because the app chains two
  modules in a single browser session; `/auth/exchange` requires the verifier and
  compares it in constant time. The pending row is **discarded** on either
  refusal, otherwise an intercepted code replays until the right app shows up.
  No grace period: already-paired devices keep their token and never come back
  through the exchange.

## [18.0.11.15.0] — 2026-09-03

### Added

- **One inbox per account, in its company's colour.** `bf.email.account` gains
  `company_id` (stamped on ingested rows, it restricts NOTHING) and `own_inbox`.
  Those entries are **children** of the shared inbox: mail born inside Odoo
  belongs to no account, and top-level per-account inboxes would leave it
  homeless.

## [18.0.11.14.2] — 2026-09-01

### Fixed

- **"Other…" finally snoozes a calendar reminder.** The button called
  `browser.prompt`, which does not exist: `@web/core/browser/browser` exposes an
  explicit list and stops at the methods a test needs to swap out. Clicking it
  raised a `TypeError` and opened Odoo's crash dialog instead of asking for a
  delay — from the day the button shipped, never otherwise. In its place, a
  small in-house dialog (the `NcPromptDialog` pattern): a number field
  defaulting to 30 minutes, `Enter` to confirm, and a button greyed out until
  the value is a positive integer. A `window.prompt` would have fixed the call
  but freezes the execution thread — and therefore the bus — for as long as the
  native box is open, and it ignores the theme.
- **A failed snooze no longer crashes on top of its own notice.** The five
  snooze paths now share a single call site; the free-form value, whose dialog
  has already closed by the time the request goes out, holds the error after
  showing it in red rather than letting an unhandled promise reopen the crash
  dialog.

## [18.0.11.14.1] — 2026-08-31

### Fixed

- **Drafts parked before the flag existed now carry it.** The ones kept the old
  way — scheduled at a sentinel at least four years out, sent by hand — stayed
  filed among the deferred sends: the list announced a 2031 delivery, and the
  cron would have posted them on the day. Migration `18.0.11.14.1`, four-year
  threshold (the convention), so a distant but deliberate send is never
  reclassified by mistake.

## [18.0.11.14.0] — 2026-08-31

The composer can finally keep an email without sending it.

### Added

- **"Save as draft" button** in the composer footer, next to "Discard". The
  composer is a `TransientModel`: closing it lost everything, and the only way
  to keep an unfinished text was to SCHEDULE it by typing a distant date by
  hand. The button does that in one click, and the draft lands in the mailbox's
  "Drafts" folder, from where "Send now" sends it. Nothing leaves from the
  button itself.

- **`mail.scheduled.message.bf_is_draft`** — the core model knows only a send
  date. This flag says what the date cannot: that the row is a draft, not a
  send someone is waiting for. It, and not the date, decides the sort order,
  the displayed date and the refusal to auto-send. Column and two filters in
  "Scheduled drafts".

### Fixed

- **A draft no longer leaves on its own the day its sentinel comes up.** The
  core cron sweeps on the date alone; the sentinel pushes it away but it
  arrives eventually, and every parked draft would have gone out at once, to
  recipients no longer expecting them. `_post_messages_cron` now sets drafts
  aside, whatever their date.

- **The "Drafts" folder sorts its two natures.** Drafts come first, most
  recently written to oldest; deferred sends follow, nearest to furthest. A
  single sort on `scheduled_date` buried the drafts at the very bottom, their
  sentinel being five years out. And the list shows a draft's writing date
  rather than its sentinel: it was announcing a send due in five years.

### Tests

- `TestSaveAsDraftButton`, nine tests, three of them counter-proofs: an
  ordinary deferred send must NOT carry the flag, the cron must still post a
  due deferred send, and the draft must survive the composer closing (the path
  that lost the email, cf. 18.0.11.13.2).

## [18.0.11.13.2] — 2026-08-31

A parked draft no longer leaves with the composer's shell.

### Fixed

- **🔴 The email that was written disappeared, without a word.** "New email"
  opens the composer on a `bf.email` shell that acts as its own thread. On
  close, `inbox_close_compose` kept the shell only if a `mail.message` had been
  **posted** on it. A scheduled send is not one: it waits in
  `mail.scheduled.message`. The shell was therefore deleted, and
  `mail_thread.unlink` **cascades** to the record's scheduled messages. The
  draft went with it, with no error and no trace in the log.

  It only bit on the mailbox composer with **no target**: "File under" is
  optional, and retargeting otherwise moves the scheduled send to the chosen
  record. It is, however, exactly the path a "Save as draft" button takes.

  The shell now survives as long as a `mail.scheduled.message` leans on it, and
  stays out of the mailbox (`is_handled`): the "Drafts" folder already shows
  it, and a duplicate under "Unfiled" would announce an email that has not
  gone out.

### Tests

- `TestComposeClosingKeepsAParkedDraft`, four tests, one of which checks that
  the guard still **discriminates**: a composer abandoned with neither message
  nor draft must still leave no shell behind. Counter-proof run against the
  uncorrected code: 2 failures + 1 error out of 4.

## [18.0.11.13.1] — 2026-08-31

A dismissed calendar reminder stays dismissed — across a series rebuild, and
across a reconnection.

### Added

- **`bf.calendar.reminder.ack`, a reminder acknowledgement that outlives the
  attendee row.** "Seen" and "snoozed" lived only on `calendar.attendee`. But
  `calendar_nextcloud_sync` handles a recurring series by RAZING it: as soon as
  the reimported `.ics` carries an `RRULE`, the recurrence and its occurrences
  are deleted and recreated with fresh ids. The attendee row goes with them,
  and its `bf_dismissed_at` too — so an already-dismissed reminder fired again
  on every workstation. The key therefore hangs on no id at all: it is the
  series' CalDAV UID, which the `.ics` preserves from one import to the next,
  plus the occurrence's start time. Measured on a production database: two
  recurring series each had several hundred occurrences destroyed and recreated an
  hour apart, each time followed by a push carrying a negative `timer`.

  ⚠️ The key is deliberately a string and not a typed link: this module does
  not depend on `calendar_nextcloud_sync`, and a Many2one would make that
  dependency mandatory everywhere it is installed.

### Fixed

- **A reminder replayed by the bus no longer surfaces on the spot.** `bus.bus`
  replays up to 24 h of messages on reconnection — `_poll` filters on
  `id > last` with no date bound, and the client keeps `last_notification_id`
  in `localStorage`, so it survives closing the browser. A laptop reopened the
  next day had the previous day's reminders poured into it, each with an
  already-negative `timer` that `setTimeout` rounds to zero and therefore shows
  immediately. `do_notif_reminder` now stamps each payload with the **server**
  clock (`sent_ms`), and the client drops the ones that have slept more than
  two minutes — wide for a live push, short against the 24 h of the replay.

  ⚠️ The counterpart: a workstation whose clock runs more than two minutes
  AHEAD of the server would see no bus-borne reminder at all, with no error and
  no trace. Hence the counter that eventually says so out loud. The direct
  `/calendar/notify` poll is never filtered, so reminders still arrive when the
  session opens.

- **A reminder for a meeting that is already over is no longer pushed.** The
  guard stops at the meeting's end, not at its start: opening a laptop at 08:55
  for a 09:00 meeting must still show the 08:45 reminder.

## [18.0.11.13.0] — 2026-08-31

The signature comes back into the draft, and where it lives becomes a setting.

### Added

- **"Where the signature lives" setting** (Email → Configuration), two modes,
  parameter `bf_email.signature_placement`:

  - **`brouillon` (draft), the default** — the signature is written into the
    body as soon as the composer opens, as before 18.0.11.9.0. You see it while
    writing, you can cut it for a one-liner, and above all **the copy kept in
    the chatter shows the email as it went out**: that is what the "on send"
    version had cost.
  - **`envoi` (send)** — the body stays bare and the signature is placed at
    render time, just before the quote. One single place puts it there; in
    exchange, on screen the message looks unsigned.

  Both modes guarantee ONE signature at the recipient's end.

### Changed

- **The anti-duplicate guard no longer depends on the sending path.** The block
  written into the draft carries a `data-bf-signature` marker, and
  `mail_thread._notify_by_email_prepare_rendering_context` refuses to add a
  second one when it sees it. That is what makes the draft mode safe: the
  18.0.11.8.0 duplicate came precisely from no guard looking at the body. A
  message posted elsewhere (bare chatter, automation) carries no marker and is
  therefore still signed by the template.

  ⚠️ If someone deletes the block from the draft, the marker goes with it: the
  template takes over and signs on send. Intended.

- The mobile app is handed a signature to pre-fill again in draft mode, and the
  composer preview (18.0.11.10.0) hides itself in that mode — the signature is
  already in plain sight, and showing it twice would lie.

## [18.0.11.12.0] — 2026-08-31

### Changed

- **The default reminder accepts SEVERAL delays.**
  `bf_email_management.default_alarm_minutes` now reads as a comma-separated
  list ("1,15" = one reminder a minute before and one fifteen minutes before);
  a single delay ("15") and `0` (none at all) still work. The list form already
  existed on the other side, in the sync module's
  `_bf_pull_fallback_alarm_minutes`; both readers of the same setting now read
  the same grammar. Values are de-duplicated and sorted, and an unreadable
  chunk is skipped rather than taking the valid delays with it. Each delay is
  matched against an existing `calendar.alarm` on `duration_minutes` before
  creating one, so a new delay does not fabricate a duplicate of the factory
  alarm.

  ⚠️ `_bf_default_alarm_minutes` now returns a **list** where it returned an
  integer. Its only caller is `_bf_default_alarm_ids`, but an override written
  elsewhere against the old signature would compare an integer to a list
  without raising.

## [18.0.11.11.0] — 2026-08-31

In a reply, the signature moves above the quote.

### Changed

- **The signature is placed before the quoted block, no longer at the end of
  the email.** Odoo's template renders `message.body` as one block then appends
  the signature below it: in a reply it ended up after the entire quoted
  thread. Measured on a real send: signature at byte 43,912, quote opening at
  13,430 of the body. `mail.thread._notify_by_email_render_layout` now asks the
  template to add nothing, and inserts the signature just before the quote
  opens — `<blockquote>` for a reply from the mailbox or from the chatter's
  Reply button, the "Forwarded message" header for a forward. One signature, as
  before.

  ⚠️ Three cases deliberately fall back to Odoo's behaviour: no quote at all, a
  quote that opens the body (nobody wrote above it), and a body that does not
  come out of the render unchanged. Losing the signature for want of an anchor
  would be worse than placing it too low.

  🔴 `Markup.replace` escapes any argument that is not already `Markup`: the
  first version inserted the block as a `str`, and the recipient would have
  received `&lt;div style=…` in plain text. One test holds that exact point.

## [18.0.11.10.0] — 2026-08-31

The composer shows the signature it no longer writes.

### Added

- **Signature preview under the composer body.** Since 18.0.11.9.0 the
  signature no longer enters the body — it is added once when the email is
  rendered — and nothing said so on screen: the composer opened bare and gave
  the impression the email would go out unsigned. The read-only
  `mail.compose.message.bf_signature_preview` field replays the SAME resolution
  as `_notify_by_email_prepare_rendering_context`: nothing when
  `email_add_signature` is false, otherwise the sending identity's signature,
  otherwise the person's, otherwise the company fallback
  (`res.company.brand_email_signature_default`).

  ⚠️ A preview showing what will not go out would be worse than no preview: the
  tests hold all four branches, including the one where the preview must stay
  silent.

## [18.0.11.9.1] — 2026-08-31

An email composed from the mailbox and filed on a record went out to nobody.

### Fixed

- **Recipients survive the composer's retarget.** "New email" opens the
  composer on a `bf.email` shell; when the user picks a record,
  `_bf_retarget_to_chatter` rewrites `model` / `res_ids` before sending. But
  `partner_ids` is a **stored compute** that depends on them, and Odoo's
  `_compute_partner_ids`, with no template and no parent, does not recompute
  anything: it sets `False`. The list was therefore **emptied**, silently.

  The message was still created on the chosen record, with its subject and
  body — those were already preserved, for the same reason — and showed up in
  the chatter like any other sent mail. But with not one `mail.notification`:
  nobody received it, and nothing said so, on screen or in the log.

  `keep` now carries `partner_ids`, `partner_cc_ids` and `partner_bcc_ids`
  alongside the subject and the body.

  Measured in production on 2026-08-31: seven messages over three months with
  no recipient at all, four of them real emails. The most recent one asked
  someone whether they were still free for a meeting that was starting.

  Three tests in `test_inbox_drafts_and_reroute.py` hold the rule — the
  recipient, the Cc, and the subject with the body.

## [18.0.11.9.0] — 2026-08-31

The signature leaves the body. It is added once, on send.

### Changed

- **The signature no longer enters a message body, anywhere.** It was written in
  four places — the "New email" composer, a reply's quote, a forward's header,
  and `mail_quoted_reply` behind the chatter's Reply button — while Odoo's
  notification layout appends it at render time regardless. Recipients were
  getting two. Measured in production on a real thread: nine blocks in the
  stored body, ten in the rendered mail.

  The asymmetry that made it visible: a **new** message composed on the mobile
  app carried none in its body (`mobile_compose` added nothing), a reply carried
  one. In the app one looked signed and the other did not — while both went out
  signed, and the reply went out signed twice.

  Now: the body carries it nowhere, `mail.mail_notification_layout` adds it at
  render time, and that is the only place. `_compose_signature_block` becomes
  `_compose_landing_line`, returning only the empty line the cursor lands on —
  still needed, or the composer opens inside the quote.

- **The signature follows the sending identity, at render time.** The feature is
  not lost with the body: `mail.thread._notify_by_email_prepare_rendering_context`
  resolves the identity from the message's From address (`_for_sender`) and uses
  its `signature_html` when it has one. An address matching no **verified**
  identity of the author changes nothing — signing as an identity someone is not
  entitled to carry would be worse than not signing.

- **The mobile app is no longer handed a signature to pre-fill.**
  `get_mobile_config` returns `""`. The key stays for app versions that still
  read it.

### Removed

- `mail.compose.message.bf_signature_snapshot`, and with it the signature swap
  on identity change (`_replace_signature`, `_canon`). It had to find, inside a
  sanitized body, the exact block it had inserted unsanitized, and gave up as
  soon as anyone had touched it. With no signature in the body, there is nothing
  left to swap.

  ⚠️ Removing a field from the model *and* from the view in one `-u` fails:
  Odoo validates the combined tree of every inherited view before applying the
  file, so the sibling view still in the database references a field that is
  already gone. Two passes: the field survives the first, the view lets go, then
  the field goes.

## [18.0.11.8.0] — 2026-08-31

A thread that leaves its record does not find its way back on its own.

### Fixed

- **Replying from the mailbox no longer tears a thread away from its record.**
  The IMAP cron creates the row before the mail gateway has routed the message —
  minutes apart, seventeen seconds on the day this showed up. During that window
  the row carries no `res_model`, so `_composer_target` fell back to
  `("bf.email", id)` and the outgoing Message-ID read `openerp-<id>-bf.email`.
  The correspondent replies to *that* header, the gateway reads it, and **the
  rest of the conversation** lands on the mailbox row's chatter instead of the
  record. Filing the row afterwards fixed nothing — the header was already out —
  and every later reply anchored one step further away.

  `_composer_target` now looks for the thread's record before falling back:
  `In-Reply-To`, then the `References` chain read nearest-first, then the thread
  root, then a filed sibling of the same thread. The row's explicit link is
  returned untouched — that is a decision, not an inference. Everything
  *inferred* is verified: filing model, live record, write access. With no lead
  at all, the fallback to the row itself remains — a brand-new email composed
  through `inbox_compose` still needs a thread of its own.

- **A reply aimed at the mailbox is redirected to the record, on arrival.** New
  `message_route` override (`models/mail_thread.py`): a route pointing at a
  `bf.email` row that carries a record is rewritten onto that record, walking up
  the anchor chain when it has to. This is what serves threads that **already**
  went astray — the Message-ID is with the correspondent and cannot be taken
  back, but where the row is filed can be read. Only the model and the id
  change: the alias and the default values the gateway picked stay its own.

### Added

- `tests/test_thread_anchor.py` — 14 checks, one of which replays the failure
  end to end through `message_process`. Every positive case is paired with the
  case where resolution must *not* happen (fallback preserved, explicit link
  untouched, foreign route left alone, dead record, ancestor itself in the
  mailbox). Against the previous code, 9 of the 14 fail.

## [18.0.11.7.0] — 2026-08-30

The phone's mailbox badges were telling the truth about the wrong thing.

### Fixed

- **`_mobile_counts` counts what the LIST shows, not what the table holds.**
  `get_mobile_threads` has folded a conversation into a single row for a long
  time; the counters kept counting messages. A five-message thread therefore
  rendered "Inbox · 5" above **one** row. Same folding key as the list (the RFC
  2822 root, else the row itself), and `grouped=False` counts messages, matching
  the flat view it serves in that case.

### Added

- **`GET /counts?grouped=`** — the badge numbers on their own, with no page of
  mail attached.

  ⚠️ This is the real fix. The app had **no way** to re-read its badges: they
  only arrived when the screen opened (`/config`) and in the response to a
  mutation made from the phone. Mail arriving, a cleanup done in the browser,
  and above all **opening a thread** — which `/conversation` marks read
  server-side while returning no counts — left the badge frozen. Pull-to-refresh
  did not help: the list reloaded, the numbers above it did not.

  Light enough to re-read on every refresh, which is what the Android app now
  does.

- **`grouped` accepted on `/mark_read`, `/handle` and `/snooze`**, and on
  `mobile_mark_read`, `mobile_set_handled` and `mobile_snooze`. Defaults to
  `true`, so a client written before this version keeps the behaviour it was
  built against. The flag only affects the counts returned — never what gets
  archived or snoozed.

## [18.0.11.6.0] — 2026-08-30

The arrival notice grew buttons, and a hard thirty-second ceiling.

### Added

- **Three buttons instead of one**: *Ouvrir*, *Reporter*, *Traité*.

  The last two go through two new `bf.email` methods, `popup_snooze` and
  `popup_mark_handled`, which **delegate** to `mobile_snooze` and
  `mobile_set_handled`. The delegation is the point: "handled" must mean exactly
  the same thing in the notice, in the inbox and in the app — IMAP write-back to
  `Archives/{YYYY}` and clearing the notification already sitting on the phone
  included. Two paths would end up archiving to two different places.

  ⚠️ Without a leading `_`, both methods are callable over XML-RPC by any
  logged-in account with any id it cares to guess. `_mobile_browse` is what
  refuses somebody else's row, reused as-is rather than duplicated — a
  `group_email_admin` member can read every mailbox, and a second check written
  apart would end up saying something different from the first. Two tests cover it.

- **`bf.email.account.popup_snooze_minutes`** (default 60) — what the *Reporter*
  button does. A longer deferral is picked in the inbox, which offers the full
  wizard; the notice only lives thirty seconds, so it needs a single gesture. The
  value is bounded to `[1, 43200]`: zero would produce a deadline already in the
  past, which `mobile_snooze` refuses with a `UserError`, and the notice would
  report "the snooze failed" on an account setting left at zero by accident.

- **An expired snooze wakes AND re-announces.** `_cron_imap_mirror` already woke
  rows whose `snoozed_until` had passed; it now asks for the notice again, flagged
  `wake`. Without it, *Reporter* would serve to make a mail **disappear** rather
  than defer it: it would come back to the inbox silently, and be seen again only
  at the next glance down the list. The toast then reads "report échu" instead of
  announcing an arrival that is not one. Only the popup is replayed — mobile push
  keeps its own switch, and turning it back on through this door would be a
  decision taken somewhere else.

- **A body you can triage without opening**: subject, preview, then a line of
  markers — account and folder (dropped when it is the account's INBOX, which
  teaches nothing), local time, attachment count, linked record, and the
  "Question" and "En copie" flags. Plus a pure-CSS countdown bar, without which a
  notice that clears itself reads as a bug.

  ⚠️ Everything coming from the mail goes through `escape()` before entering the
  `markup()`. A mail subject is a string supplied by a third party; leaving it raw
  would offer the first sender who tries it the run of the recipient's web client.
  Exercised in a browser with a subject carrying `<script>`.

- **The summary names its senders**: "De X, Y, Z et 4 autres" rather than a bare
  count. The payload carries up to eight **ids** for that — the client re-reads
  those rows through the ORM, so record rules apply as they do everywhere else,
  and the bus still carries no name.

### Changed

- **Hard thirty-second cap, across all windows.** 8 s transient (rather than
  Odoo's 4 s: three buttons do not get read in four seconds), 30 s sticky.
  "Sticky" therefore no longer means "until a gesture" — the cap forbids it — it
  means "the full thirty seconds".

  ⚠️ **`autocloseDelay` caps nothing.** The stock template calls `freeze` when the
  pointer enters the stack and `refresh` when it leaves, and `refresh` RESTARTS
  the delay in full: a "30000 ms" stretches indefinitely under the mouse. The
  notice is therefore declared `sticky` — which neutralises that mechanism — and
  our own timer decides.

  The countdown starts from `sent_ms`, the **server** clock at send time, never
  from display. Two open windows show the same notice and extinguish it at the
  same instant; opening a third lengthens nothing. Measured in a browser: 29 800 ms
  in both windows, 11 ms apart at both ends.

### Fixed

- **The bus replay when the browser wakes up.** `bus.bus` keeps its messages for
  **24 hours** (`bus.gc_retention_seconds`) and replays them on reconnect, with
  `last_notification_id` surviving in localStorage. In 11.5.0, reopening the
  browser the next morning dumped every notice from the day before at once. A
  replayed notice now arrives expired and never shows — the same arithmetic that
  holds the cap, not a second rule to keep in agreement.

  ⚠️ Accepted trade-off: a workstation whose clock runs more than thirty seconds
  **ahead** of the server will no longer see any notice at all. Because that is
  exactly the kind of failure that lies "all is well", the service counts the
  notices it discards and emits one `console.warn` at the fifth if none was ever
  displayed.

### Tests

- 33 tests for the notice, against 19 before this batch. Full module suite green
  on a fresh bench.
- Browser check (headless Chromium over CDP): durations measured on screen
  (7 800 ms / 29 800 ms), two windows going dark together, a replayed notice never
  displayed, a subject carrying `<script>` escaped, *Traité* really archiving the
  row, *Reporter* answering "Reporté de 45 minutes" per the account setting, and
  the "report échu" toast after a wake-up. No JavaScript exception.

## [18.0.11.5.0] — 2026-08-29

An arrival notice for incoming mail, inside Odoo.

### Added

- **Arrival notice (`bf.email.popup`).** A mail lands, a toast shows up in the
  open tab. It is the second transport for the same news, alongside the mobile
  push in `push_transport.py`; both are fed by the **same** sweep of fresh rows
  in `_sync_account`, so they cannot drift apart.

  Three levels of setting, widest to finest:

  - `ir.config_parameter` `bf_email.popup_enabled` — the instance, with its
    checkbox under Settings → Gestion des courriels. **Absent means no**: a
    database that receives this version at its next `-u` does not change
    behaviour.
  - `bf.email.account.popup_mode` (`none` / `transient` / `sticky`, default
    `transient`) — the person. The account already carries `user_id`, so setting
    it per account **is** the per-person setting; a field on `res.users` would
    have said the same thing twice and ended up saying it differently.
  - `bf.email.account.popup_sticky_folders` — the folder. A comma-separated
    list, case- and space-insensitive. What lands there stays on screen until a
    gesture. The field **narrows** attention, it switches nothing back on: no
    effect when the account is set to `none`.

  Past five notices of one kind in a single pass, a summary replaces the pile — a
  catch-up after downtime must not stack the mailbox on screen. Sticky and
  transient are counted separately, otherwise a batch of transients would drown
  the few stickies on a recovery day.

  ⚠️ **The bus payload carries an id and nothing else.** `bus.bus._sendone`
  broadcasts to the *partner*, one partner can carry more than one user, and the
  bus consults no record rule. The client re-reads the row through the ORM, which
  does apply them; a forbidden row comes back empty and produces no notice. Same
  reasoning as `_broadcast_change`, and the reason the `bf_email/changed` channel
  carries only a `reason`. A test forbids it explicitly, so "let us avoid the
  round-trip by putting the subject in" fails instead of shipping.

  The `calendarNotification` service is **not** overridden: calendar reminders
  keep their popup and their snooze buttons, mail notices sit alongside them.

- `tests/test_popup_notify.py` — 19 tests: the three shapes of the switch's "no"
  (**absent key**, empty key, key at zero), the payload's contents, the channel's
  addressee, filtering by account then by folder, the summary and its sticky /
  transient split, the settings checkbox round-trip, and the hook into ingestion.

  The test that matters most is the **absent key**, not the unreadable value: an
  absent key is the state of every fresh install, hence of every tenant at its
  next `-u`.

### Fixed

- 🔴 **`_sync_account` gave up as soon as no mobile device was registered.** The
  wrapper returned through `super()` when no `bf.email.mobile.device` carried a
  `push_endpoint`, and therefore did not sweep the fresh rows. Since the push
  endpoints had been cleared and `bf_email.push_enabled` set to 0 during the ntfy
  clean-up, **the notice would never have seen anything go by** — with no error
  and not one line in the log.

  The sweep now fires as soon as **either** transport asks for it, and stays
  single. The rule that follows: any consumer hooked onto `_sync_account` must
  add **its own** clause to the guard.

### Known limits

- The notice only covers mail ingested **over IMAP**. A row coming from a chatter
  or the mail gateway has no `account_id`, hence no setting to read, hence no
  notice.

## [18.0.11.4.1] — 2026-08-29

A tile that counted zero without saying so.

### Fixed

- 🔴 **"Awaiting reply" always counted zero.** Both dashboard domains
  (`action_view_awaiting_reply` and `_get_actionable`) filter on
  `external_age_hours >= 24`. That field is computed and **not stored**: Odoo logs
  `Non-stored field bf.email.external_age_hours cannot be searched` and returns
  nothing. The counter therefore showed 0 whatever the real backlog, and a wrong
  counter goes unnoticed — unlike an error.

  The field now has a `search` method translating to the stored fields that
  actually carry the value: `response_time_hours` for answered mail, `date` for
  the rest — with the operator **reversed**, since an older email carries a
  smaller date. Outbound and date-less rows count as 0.0 and only match when 0
  satisfies the comparison.

  Storing it would have been the wrong reflex: its value depends on `now`, so it
  would be stale the moment it was written.

  This also repairs the list view's "Waiting age" column, until now unfilterable.

- 🔴 **Calendar reminders went out exactly twice.** The cron fires a reminder up
  to a 70-second lead *before* `notify_at`, but both de-dup guards compared
  against `notify_at` itself. A reminder already pushed for the window therefore
  carried a timestamp *earlier* than `notify_at` and could never match, so every
  reminder was sent once on the tick that fired it early and once on the next.
  The lead now lives in a single constant that both the horizon and the guards
  read, which is what stops them drifting apart again.

### Added

- `tests/test_external_age_search.py` — the invariant rather than a walk-through:
  the set returned by `search` must be exactly the set of rows whose **computed**
  value satisfies the comparison, over the six operators and four thresholds.
  Plus a test proving the check discriminates, without which the invariant would
  hold over two empty sets.

- **Instance kill switch for the mobile push** — `ir.config_parameter`
  `bf_email.push_enabled`, default `"1"`. Clearing a device's `push_endpoint`
  does stop the push, but the app re-registers on its next launch and it all
  comes back; the parameter is the durable off.

## [18.0.11.4.0] — 2026-08-27

Where automatic mark-as-read stops. The answer was: nowhere.

### Fixed

- 🔴 **Showing the mailbox as a list marked every displayed mail as read.**
  Mark-as-read lives in `web_read`, documented as "auto mark-as-read on form
  open". But Odoo implements `web_search_read` as
  `records.web_read(specification)` (`addons/web/models/models.py`), so every
  list, kanban or dashboard render flipped every `new` row it returned to
  `read`.

  Two consequences measured in production on 2026-08-27. The unread counter and
  the `new` filter emptied themselves before anyone had opened the message: a
  `bf.email` row created at 21:27:51 was `read` at 21:27:52,23 — nobody opened
  it within a second. And every open client wrote the same row at the same
  instant: six concurrent writes per incoming mail, 33 serialization failures
  per half-hour replayed by Odoo.

  `web_search_read` now sets a context flag (`bf_email_reading_list`) that
  `web_read` honours. The list reads, the form marks. `@api.readonly` is taken
  back from the base method: now that this path no longer writes, the annotation
  is accurate again.

### Notes

- The form path's `_filtered_access("write")` guard is kept as is: reading a
  colleague's mailbox still does not mark it read on their behalf.
- New file `tests/test_mark_read_scope.py`: the list does not touch status, the
  form does, and a list does not consume the "unread" the form is waiting for.

## [18.0.11.3.0] — 2026-08-26

What a folder renamed or deleted on the server does to the emails held here.
Short answer: **nothing to the content**, everything to the pointer.
`imap_folder` is written on ingestion, on archive and on restore, and is
**never** reconciled against what the server actually holds.

### Fixed

- 🔴 **A restore that could not happen left the mail in no list at all.** With
  the source folder renamed or emptied in the webmail,
  `_imap_writeback_restore` found nothing to bring back, logged an `INFO` and
  returned. The row left *Handled* (`is_handled` went false) but did not enter
  the inbox, whose filter requires `imap_in_inbox` for an IMAP-born row. It
  landed in *To reply* and *Unfiled* only. Nothing on screen.

  `_imap_forget_location()` now says plainly what is known: `imap_uid` and
  `imap_folder` cleared — the server copy's whereabouts are unknown — and
  `imap_in_inbox` left false, because claiming otherwise would be the same
  database lie the 11.1 guard exists to catch. ⚠️ A refused `COPY` while the
  message **is** where the row says clears nothing: the pointer is still right.

- 🔴 **Rows of a vanished folder had no node in the folder rail.** The rail knew
  only what the server lists. After a rename the new folder showed at zero and
  the rows citing the old one appeared under no node — not lost (*All emails*,
  the category folders and search still hold them), but invisible on that axis
  and without a word. The rail is now built from the **union** of the server's
  folders and the folder names the rows still cite; the latter carry a
  broken-chain icon and an "absent from the server" tooltip.

### Changed

- **"Inbox" finally has one definition.** It lived in **six** copies — the
  folder rail, the mobile SQL filter, the dashboard action, the list-view search
  filter, the window action domain, and the systray badge (in JavaScript, in
  `bf_email_systray`) — each carrying a comment asking the other five to stay in
  step. `bf.email._inbox_domain()` is now the source; the Python copies derive
  from it, and the two that cannot are pinned by tests — the mobile SQL is
  compared to the domain **over the same rows** (never over its text), and the
  badge's JavaScript is read off disk and checked leaf by leaf.

  Third leaf added: `imap_folder = False`, the unknown server location. Counted
  before release — zero rows affected, so no first-day influx; the leaf serves
  only rows a failed restore will mark from now on.

### Notes

- Archiving toward a **deleted** archive folder recreates it (`ensure_folder`).
  Deleting the archive folder in the webmail does not stop the write-back.
- `_cron_imap_mirror` only walks rows with `imap_folder ilike 'INBOX'`, so a row
  pointing at a renamed folder is outside its reach by construction.

## [18.0.11.2.1] — 2026-08-26

### Security

- 🔴 **`store_imap_folders` was an RPC door onto another user's account.**
  Introduced in 11.1.0 so the mirror cron could store the folder-tree cache, it
  was **public** — therefore callable through `call_kw` from any internal user's
  browser console, on any account id. `ensure_one()` checks no right, no field
  was read before, and the `sudo().write()` walked past the record rule: one
  could write into a colleague's cache and poison the folder tree shown in their
  mailbox.

  Real reach: nuisance, not disclosure. It is a **write**, never a read; labels
  render through `t-esc`, so no injection; and nothing in that cache touches how
  mail is filed. But it was a gratuitous `sudo` on a record the caller cannot
  read.

  Two locks rather than one: the method becomes `_store_imap_folders`
  (`call_kw` refuses any leading-underscore name) **and** takes an explicit
  `check_access("write")` before the `sudo` — the underscore closes the network
  door, not the method. `get_imap_folders` becomes `_get_imap_folders` for the
  same reason; no client called it.

### Added

- **"Refresh folders"** button on the IMAP account form, beside "Test
  connection". `action_refresh_folders` had existed since 11.1.0 with no way to
  reach it from the interface.

- **19 isolation tests** (`tests/test_isolation_boites.py`) writing the contract
  down: an email is visible to its owner only; the "Email administrator — all
  emails" box opens **reading and nothing else** (no write, no delete); the IMAP
  account, which carries the password, stays shut even to that administrator;
  an administrator's folder rail and badge count only **their own** mail, not
  everything the rule lets them read; and a hand-forged folder key reopens none
  of these doors.

## [18.0.11.2.0] — 2026-08-26

### Fixed

- 🔴 **Two mailboxes, one person: the repair knocked at the wrong door.**
  `_cron_imap_writeback_sweep` resolves rows by `user_id`. One person can own
  two `bf.email.account` rows pointing at two different mailboxes, and an
  address delivered to both leaves **two physical copies** while a single
  `bf.email` row accounts for one of them. The sweep therefore saw, in account
  A's INBOX, a copy whose row follows account B — then handed the repair to
  `_imap_writeback_move`, which reconnects to the *row's* mailbox, finds nothing
  there, and returns. The message stayed in A's INBOX **for ever**, replayed
  hourly with no effect and no log line.

  `_imap_writeback_move(folder_template, account=…)` now acts in the mailbox
  **where the copy was observed**, with that mailbox's archive folder. ⚠️ The
  row is **not** rewritten in that case: its `imap_uid` and `imap_folder`
  describe its own copy, in its own mailbox, and overwriting them with a UID
  from elsewhere would mint exactly the stale UID the 11.1.0 guard catches.

## [18.0.11.1.0] — 2026-08-26

### Added

- **Shift-click range selection.** Tick one box, hold Shift, tick another:
  everything between them is selected, in the inbox and in the IMAP browser
  alike. The range walks the **displayed** order, so a live search filters it
  like everything else, and a second Shift-click extends the range instead of
  restarting from the first box.

- **The server's real IMAP folders under the inbox.** A collapsible "IMAP
  folders" group, second in the rail, mirroring the tree the mail server
  actually reports, subfolders included. What it lists is still `bf.email` rows:
  opening *Archives/2026* shows the mails filed there with their full toolbar
  and their link to the record they belong to. Reading the folder live off IMAP
  would produce messages with no row, hence nothing to file them to — that is
  what the separate IMAP browser is for, and it is still there.

  The tree is cached on `bf.email.account` (`folder_cache`,
  `folder_cache_date`, TTL `bf_email.folder_cache_minutes`, default 60 min) and
  never opens a connection on render. Counts come from two `_read_group` calls
  rather than one `search_count` per folder: `imap_folder` is not indexed and
  the rail reloads on every action.

- **Administrator switch.** Settings → Email management → Inbox. Unticking
  removes the group base-wide, for an organisation that judges server-folder
  browsing a distraction from filing mail onto records. The block also carries
  the cache freshness and a button to read the folders right now.

- **Collapsible action ribbon.** A chevron in the preview header shrinks the
  button row to a single line of icons. The header itself — subject, From, To,
  date, record, attachments — never collapses: that is the message's context,
  not an option. No action disappears; tooltips and keyboard shortcuts carry the
  meaning. Kept with the other display preferences, shared by both screens.

### Fixed

- 🔴 **"Handled here, still in the INBOX."** `_imap_writeback_archive` trusted
  the row's `imap_uid` without ever verifying it. A UID only means something
  **inside its own mailbox**: `UID COPY` aimed at an absent UID answers **`OK`**
  while copying nothing (RFC 3501 — UID commands silently ignore unknown UIDs),
  the `STORE \Deleted` that follows marks nothing, and the row records an
  archive that never happened. The COPY-status guard added in 6.7.0 cannot catch
  it, because the server genuinely answers `OK`.

  The fast path now verifies the UID (`UID FETCH … BODY.PEEK[HEADER.FIELDS
  (MESSAGE-ID)]`) before using it, and falls back to the header search when it
  does not match, leaving an `INFO` line behind — there was no signal at all
  before.

- 🔴 **The source of those stale UIDs, dried up.** `_imap_writeback_restore`
  kept the archive folder's UID when it could not locate the message back in
  INBOX, while writing `imap_folder = INBOX`. The row then carried an archive
  UID presented as an INBOX UID, and the next "Handled" fell straight into the
  trap above. The field is cleared instead.

### Implementation notes

- `preventDefault()` on the checkbox click is not cosmetic. The browser flips
  the box **before** OWL repaints; when the computed state happens to match the
  previous one (re-ticking an already-ticked box caught in a range), the
  attribute does not change, OWL skips that node, and the box renders unticked
  while still counting as selected. State is now the checkbox's only source of
  truth.

- ⚠️ The administrator switch does **not** use `config_parameter` on the
  boolean. `res.config.settings.set_values` calls `set_param(key, False)` when
  the box is unticked, and `ir.config_parameter.set_param` **deletes** the row
  on a falsy value; the absent parameter would fall back to the code default
  ("1") and the box would come back ticked on every save. `get_values` /
  `set_values` are overridden to write "0" explicitly.

- `bf_email_imap.list_folders` replaces the `LIST`-response parsing done in two
  places with `rsplit(None, 1)`, which cut at the first space: a folder named
  "Former clients" lost half its name.

- The folder cache is kept warm by `_cron_imap_mirror`, which already runs every
  five minutes with the connection open, so the rail never opens an IMAP session
  of its own. The lazy path — first render after install — uses an 8-second
  timeout rather than the default 30.

## [18.0.11.0.0] — 2026-08-25

### Added

- **Writing under another of your own addresses.** A person had a single
  `res.users.email` and a single `res.users.signature`: everything they sent
  left under the one identity their Odoo account knows. An invoice prepared for
  one company went out signed by the other.

  The new `bf.email.identity` model carries one row per address a person may
  legitimately hold, with its own signature and, where needed, its own outgoing
  server. The composer gains a "Send as" field, which appears only from two
  verified identities on — with one, there is nothing to choose.

  The `From` changes; the **author does not**. `_message_compute_author` returns
  `author_id` and `email_from` untouched as soon as both are supplied, which
  lets the visible address move without touching internal traceability.

- **An identity must be verified to serve.** Otherwise any internal user would
  write in anyone's name, in a message the recipient would read as authentic.
  Identities inferred from demonstrated possession — the user record's address,
  an IMAP account's login — are born verified; typed ones wait for an email
  administrator. Double guard: a Python constraint refuses self-verification,
  and sending refuses an unverified, archived or foreign identity. The guard is
  **before** the send: past it the `mail.mail` exists and a rollback does not
  recall an email.

- **The signature follows the identity**, and changing identity mid-draft
  replaces the block — but **only** while the body still carries the one the
  composer put there. Once the person has touched it, nothing is rewritten.

- **Reply from the mailbox that received.** A reply proposes the identity of the
  IMAP account the message arrived through, as the absence responder already did.

- **`delivery_warning` names what is missing.** Declaring an identity creates
  neither the outgoing server nor the DNS records. The field names both possible
  failures: the one where Odoo would replace the `From`, and the more frequent
  one where it lets it through on a server the domain does not authorise, SPF
  and DKIM then failing at the recipient.

### Implementation notes

- ⚠️ **The hook cannot be `_prepare_mail_values_static`.** `_prepare_mail_values`
  builds `dict(base_values, **additional)`, and in comment mode `additional`
  comes from `_prepare_mail_values_rendered`, which sets its own `email_from`.
  An `email_from` placed on the static side is therefore **overwritten without a
  word**. The override sits on `_prepare_mail_values`, after the merge.

## [18.0.10.2.0] — 2026-08-25

### Fixed

- 🔴 **A `mail.mail` created directly leaves `mail.message.body` empty.** The
  text lived only on `body_html`, which is transient: the record went mute with
  no error at all. Messages posted through that path carried a body on the way
  out and nothing in the chatter afterwards.

### Migration

- Existing rows are repaired where the outgoing copy still holds the text.

## [18.0.10.1.0] — 2026-08-23

### Added

- **An Outlook-shaped rule engine.** `bf.email.rule` grows AND/OR condition
  groups with exceptions over 21 attributes, "move to folder", "mark unread",
  internal and external forwarding with a log, organisation-wide rules, and a
  gallery of twelve recipes.

- **Destination folders are created.** `set_folder` names an IMAP folder in a
  text field, and nothing guarantees it exists. A refused `COPY` was correctly
  guarded — the message is never destroyed — but the row was already marked
  handled, so Odoo announced a filing that had not happened. The folder is now
  created and **subscribed** (most servers hide an unsubscribed folder from most
  clients) and the `COPY` retried once.

- **"Apply this rule now"**, the "Apply my rules" mass action, an action summary
  in the list, an alert for a rule that matches nothing, and a checkbox in the
  recipe picker.

### Fixed

- The `noreply` pattern matched nothing at all.
- The recovery sweep contradicted the rule that filed a message in the first
  place: it now honours `set_folder` instead of defaulting every stray to the
  archive.

## [18.0.9.11.0] — 2026-08-23

### Added

- **A log of automatic sends** (`bf.email.auto.log`), so a forward or an absence
  reply leaves a trace that can be read after the fact, with a pruning cron.
- **Absence replies** (`bf.email.absence`): answer once, per correspondent, over
  a period, with conditions of their own.

## [18.0.9.10.0] — 2026-08-22

### Added

- **The inbox refreshes itself.** A message that lands now appears in the list
  and bumps the systray badge without a reload: `bf.email` pushes a tick on
  `bus.bus` (channel `bf_email/changed`) from `create()`, and from a `write()`
  that moves a row between folders. Three surfaces subscribe — the inbox client
  action, the reading-pane list view, and the systray badge, whose poll drops
  from 120 s to 300 s and now only serves as a net if the websocket is down.

  ⚠️ **The tick carries nothing.** The payload is `{"reason": …}` — no subject,
  no sender, no body. The channel is keyed by partner, while who may read a
  `bf.email` row is decided by record rules the bus never consults; putting
  content on it would open a second read path with no guard. The client
  re-queries through the ORM, which does apply them. The test asserts the
  absence explicitly rather than trusting the payload to stay small.

  The refresh does not pull the rug: it reloads the span already on screen —
  infinite scroll included — instead of jumping back to page one, keeps the
  selection and the open preview, and drops them only when the row has really
  left the folder. It defers while an action, a drag or a sync is in flight.
  An ingestion pass calls `create()` per message, so ticks are debounced client
  side: a delivery of fifty messages costs one refresh.

  Useful side effect: a message handled **on the phone** now updates the list
  open on the desktop, which it did not before.

## [18.0.9.9.0] — 2026-08-22

### Security

- 🔴 **An inbound calendar invitation could delete an event from the owner's
  calendar, with nobody authenticated.** `_maybe_ingest_calendar_invite` runs
  on every inbound message and acts under `sudo()` — and nothing, anywhere in
  that path, looked at the `From` header. The one organizer check was
  **inverted**: it skipped a message that *claimed* to come from the owner,
  which an attacker simply does not claim. And the "is the owner actually
  invited" guard sat on the REQUEST branch, **after** CANCEL had already
  returned. So an email carrying `METHOD:CANCEL` and a known `UID` was enough
  to `unlink()` the matching event — and a UID appears verbatim in any `.ics`
  the owner has ever sent or shared. Varying the `Message-ID` defeated the
  dedup, so it was repeatable. The lookup also matched `x_nc_uid`, so the
  reach was the whole CalDAV-synced calendar rather than just the events this
  path had created. The trailing `except Exception` made every success
  silent.

  Now: the `From` address must **be** the VEVENT's `ORGANIZER`; the owner must
  appear among the `ATTENDEE`s, for CANCEL as well as REQUEST, and an empty
  attendee list no longer passes (it allowed injecting arbitrary events);
  touching an existing event additionally requires being the organizer that
  created it, recorded in a new `x_imip_organizer` field, since declaring
  yourself organizer of a UID you merely know proves nothing; a cancellation
  **archives** instead of deleting, so a forged one stays recoverable; and the
  lookup is restricted to `x_imip_uid`. Every refusal is logged. Covered by
  `tests/test_imip_authentication.py`.

  ⚠️ Deliberate narrowing: an invitation whose sender differs from its
  organizer — some scheduling systems post from a service address — is no
  longer ingested automatically. The email stays in the inbox and the event is
  added by hand.

- 🔴 **The "Sync now" button opened everybody's mailbox.** `action_sync_now`
  is reachable by any internal user (it backs the unified inbox button) and
  called `_cron_sync_imap`, which walks **every** active account, all owners,
  with their stored credentials, synchronously, inside the caller's HTTP
  worker. It now goes through `_sync_own_accounts`, bounded to the caller's
  own accounts. The cron path stays global. The mobile push still fires —
  both go through `_sync_account`.

- 🔴 **Unattributable mail was filed under whoever clicked.**
  `_route_target_users` ended with `return users or self.env.user`. Under the
  cron that is the cron user, as intended; called from the button it is the
  current user, so every message with no internal author, no notified internal
  recipient and no internal follower on its record — customer replies on
  invoices, bounces, service-account mail — became a `bf.email` row **owned by
  them**, carrying its subject, addresses and a `sudo()`-resolved record name.
  The fallback now resolves from the projection cron's own configured user, so
  it is the same answer whoever triggers it.

- **`imap_wake` is rate-limited** (once per 2 s per user). Unbounded, a loop
  on it kept the single cron worker busy — `max_cron_threads = 1` on a typical
  deployment — delaying scheduled actions across **every** module, not just
  this one. State is per process, so the bound is per worker: it turns an
  unbounded rate into a few calls per second, which is enough to remove the
  lever. A watcher is unaffected: it debounces already, and two close wakes
  would trigger the same pass anyway.

### Changed

- The IMAP ingestion cron now ships with `priority = 1`. `_get_all_ready_jobs`
  orders by `failure_count, priority, id`, so a long job with a lower `id`
  systematically went first when both were due — on a reference deployment a
  ~7 s health check every minute, turning a sub-second wake into a ten-second
  one. ⚠️ The data file is `noupdate="1"`, so only FRESH installs pick this
  up; set the priority by hand on an existing one.

## [18.0.9.8.0] — 2026-08-21

### Added

- **`bf.email.imap_wake()` — the entry point for real-time ingestion.** A public
  method whose entire body is a `_trigger()` on the IMAP ingestion cron. An
  external IMAP IDLE watcher — one process holding an IDLE connection per active
  account — calls it over XML-RPC the moment the mail server announces an
  arrival; the cron worker, parked in `select()` on `LISTEN cron_trigger`, wakes
  within a second. Ingestion latency, and with it the mobile push that fires from
  `_sync_account`, drops from five minutes to seconds.

  It is deliberately a `_trigger()` rather than a direct call to
  `_cron_sync_imap`: ingestion stays inside the single cron worker, so a wake can
  never run alongside the scheduled pass — `_acquire_one_job` takes the row
  `FOR NO KEY UPDATE SKIP LOCKED`. The watcher is an accelerator, never a second
  ingestion path. If it dies, the cron keeps its own schedule and nothing is lost
  but latency.

  The method is safe for an ordinary internal user: the only thing it can do is
  make a cron that was going to run anyway run sooner. No administrator rights
  are needed, and there is nothing to configure in Odoo.

  Measured: **138 ms** from the wake to the start of ingestion when the scheduler
  thread is free. Any latency beyond that comes from `max_cron_threads = 1` plus
  the ordering in `_get_all_ready_jobs` (`failure_count, priority, id`) — a long
  job with a lower `id` systematically goes first when both are due. The ingestion
  cron therefore now ships with `priority = 1`, which took a 10 s median down
  to 3.6 s. ⚠️ Its data file is `noupdate="1"`, so only FRESH installs pick
  that up — set the priority by hand on an existing one.

  ⚠️ **A measurement trap worth knowing before concluding a server lacks IDLE.**
  Many servers advertise only a minimal capability set in the greeting and send
  the full list — `IDLE` included — in the `LOGIN` response. Python 3.14's
  `imaplib` does **not** refresh `conn.capabilities` from that response (3.13
  does), so reading capabilities after `login()` can hand back the greeting list
  and make a perfectly capable server look unsupported. Issue the command and
  look for `+ idling`; do not trust the list your client happens to hold.

## [18.0.9.7.0] — 2026-08-20

Consolidated entry covering 9.6.1 → 9.7.0, both released on 2026-08-20. All three
changes are in the calendar reminder toast served by `bf_calendar_reminder.js`.

### Fixed

- **Reminder buttons no longer break mid-word (9.6.1).** Odoo's notification toast
  is 400 px wide and lays its buttons out in a plain `d-flex` with no wrapping, so
  the seven buttons were squeezed below the width of their own labels, which the
  template's `text-break` class then split inside the word: *5 min* rendered on
  three lines, as *5 / m / in*. A new `static/src/scss/bf_calendar_reminder.scss`,
  scoped to the reminder toast alone through the notification's `className` prop so
  no other notification is touched, keeps each label whole and lets the row wrap:
  the four presets first, the remaining actions after. The non-breaking spaces the
  labels carried against the same defect were powerless — `overflow-wrap:
  break-word` breaks precisely inside a word, and making *5 min* a single unbreakable
  word only made it a longer thing to break — and are back to ordinary spaces.

### Changed

- **The dismiss button reads *Vu*, not *Ignorer*.** It ignores nothing: it records
  that the reminder was read and keeps it from firing again for that event. The
  label now says so.
- **Three levels of emphasis in the toast.** The dismiss button carries the brand
  colour (declared `primary`, the only per-button appearance lever the stock
  template exposes), *Ouvrir* stays a solid grey, and the five deferral buttons
  become outline buttons. The outline is expressed in transparent neutral grey
  rather than `.btn-outline-secondary`'s fixed tints, so the toast still reads in a
  dark theme. Since the template accepts no per-button class, the stylesheet
  recognises the deferrals as *the grey buttons that are not the last one*; if the
  button order changes, appearance shifts and nothing breaks.

### Added

- **A reminder settled in one window closes in the others.** The toast only ever
  existed in the browser that received it, so deferring or dismissing somewhere left
  the same reminder standing in every other tab, each asking for a decision already
  made. `bf_snooze` and `bf_dismiss` now broadcast `bf_calendar_reminder/close` on
  the attendee's own `bus.bus` channel — every session of theirs is already
  subscribed to it — and the client removes the toast for that event. The originating
  tab receives its own message; removing an already-removed toast does nothing. The
  broadcast leaves at transaction commit, hence after the state is written, so a
  window replaying `/calendar/notify` right afterwards reads a reminder that is
  already extinguished.

## [18.0.9.5.0] — 2026-08-18

Consolidated entry covering 9.3.0 → 9.5.0, all released on 2026-08-18.

### Added

- **Re-routing a mail that is already filed (9.3.0).** The wizard used to refuse outright — *re-routing mails already in a chatter is not supported* — which left the one filing mistake people actually make, noticing after the fact that a mail sits on the wrong record, with no remedy short of editing the database. `bf.email._move_chatter_message` now **moves** the existing `mail.message` instead of posting a second one: posting a copy would leave the original on the wrong record, which is the very thing being undone, and two chatters would carry the same Message-ID — which the ingestion cron's dedup reads as a duplicate to drop at random. Attachments follow, and the source record gets a note; a message vanishing without a trace is what costs an hour to understand six months later.
- **Pulling a message out of a record is a write on that record**, so the move now requires write access on both the old and the new one. Without that check, being able to read a mail would be enough to take it out of a colleague's record, and the trace would disappear from where someone else looks for it.
- **The button says what it does.** *Route…* while the mail is filed nowhere, *Re-route…* once it is, with the current record recalled at the top of the menu. One label for both read as the first.
- **Target suggestion follows the thread.** `_suggest_from_thread` proposes the record another mail of the same RFC 2822 thread is filed under — a far steadier signal than "this contact has exactly one open task", since the contact may have three tomorrow while the thread does not change records. Three guards: every selected row must share the **same** root (on a batch where one is an orphan, filing it after its neighbour is a guess drawn from a row that is not in the thread); the record already held is **excluded**, or a re-route would be offered the very place it is trying to leave; and a record the user cannot write is never proposed.
- **Add ▾ menu in the preview** — Task, Lead, Ticket, Expense, Vendor bill, Customer invoice, created *from* the mail and importing it into the new record's chatter. Same methods as the form view's *New ▾*, so the two cannot drift; entries for apps that are not installed are not offered, and a batch is refused with a readable message rather than a bare `ensure_one`.
- **Drafts folder** — the current user's `mail.scheduled.message` rows, soonest first (the reverse of mail: on sends still to come, what matters is the next one out). Preview, *Send now*, *Edit*, *Open record*, *Cancel*, and an overdue date shown in red. It is the only folder in the rail whose source is not `bf.email`: a scheduled send has neither Message-ID nor IMAP counterpart, and minting a `bf.email` row so it could appear here would make it a fake mail in every count — so the list swaps source per folder while keeping one output contract, and pagination, search and infinite scroll never learn which folder is open. Scope is *mine*, not *what I can see*: the model's own access already spans records the user can post on, which would surface a colleague's draft on a shared task.
- **Preview pane right, not only bottom** (`paneLayout`), with a draggable splitter and a size remembered **per layout** — the height you would give a mail body is not the width you would give it. Two toolbar buttons plus a preferences entry; applies to the IMAP browser too.
- **Column selector (9.4.0)** — a table button picks which columns the list shows: Date, Correspondent, Record, **Category**, **Snippet**, State (IMAP browser: Date, Sender, State). Kept with the other preferences and stored **per screen**, the two column sets genuinely differing. **Subject cannot be unticked** (shown ticked and disabled): without that floor, unticking everything builds an empty list with nothing left to say how to get out of it. *Category* reuses the labels the folder rail already computes rather than querying per row, so the column and the folder necessarily say the same word; *Snippet* surfaces `body_preview`, until now only a tooltip.
- **Select-all checkbox (9.5.0)**, three-state, at the head of the checkbox column. The partial state rides on the DOM `indeterminate` *property*, which no `t-att-` can set, hence the after-render hook; without it a partial selection would render as "nothing ticked", the opposite of what it is. It covers the **loaded** rows, not the folder — the list fills on scroll, and claiming to select three thousand mails when a hundred are in memory is a lie that comes due on the first click of *Handled*. The bulk bar spells it out as soon as the folder holds more than the current page.

### Changed

- **Compact density finally means one line.** It only added `table-sm`, which tightens padding without stopping a cell from wrapping — and wrapping is exactly what happens once the preview moves to the right and the list narrows, halving how many mails fit on screen. Compact now forces `table-layout: fixed` (without it the browser widens the column to fit and the ellipsis never triggers), `nowrap` and ellipsis on every cell, badges included. Column widths tighten with a right-hand pane as well, or the Subject column — the one you actually read — gets crushed.
- New shared stylesheet `static/src/scss/bf_email_ui.scss` for both client actions, and `paneStyles()` centralises their layout: while each carried its own `flex: 1 1 50%` inline, changing one did not change the other.

### Fixed

- `loadSettings` merged preferences flat except for `paneSize`. Any object-valued key added later would have been replaced wholesale by the stored value, so a new column would have been born **missing** for anyone who already had preferences — invisible in development, where local storage is empty. Deep merge now covers a declared list of keys.
- `_inbox_folder_domain("drafts")` **raises** instead of returning an empty domain: without that refusal, reaching *Drafts* by the wrong path would render the whole mailbox while claiming to render the drafts.

### Tests

- `tests/test_inbox_drafts_and_reroute.py` — 31 tests over the three new surfaces, **mutation-proven**: restoring the re-route refusal, dropping the "my drafts" scope, dropping the write check on the source record and lifting the single-row guard each fail exactly the matching tests and no others. Full module suite: 182 tests, 0 failures.

## [18.0.9.2.0] — 2026-08-18

Consolidated entry covering 9.0.0 → 9.2.0, all released on 2026-08-17/18.

### Added

- **The inbox is an OWL client action (9.0.0).** Same layout as the IMAP browser — folder rail on the left, message list on top, preview below — but fed by `bf.email` instead of an IMAP session, so the "folders" are states: Inbox, Unread, To reply, Unfiled, Snoozed, Sent, Handled, plus a *By category* group. The preview toolbar finally offers everything the IMAP browser had — reply-all, forward, route with quick targets, activity, thread, record — and the keyboard vocabulary is identical (`J`/`K`, `R`, `Shift+R`, `F`, `E`, `Y`, `H`, `T`, `O`, `C`, `S` or `/`). Dragging a row onto Handled, Snoozed or Inbox files it there. Search is served by the database over the whole folder, not filtered client-side over the loaded page. The list view stays available as *Inbox (list)*: filters, group-by, pivot and export are things a client action does not provide.
- **Shared UI foundation** (`bf_email_ui_common.js`): preferences, storage key, date format, sender rendering and preview scaffold live in one place, so the two screens cannot drift apart. Setting density on one sets it on both.
- **Handled indicator on every chatter message.** `mail.message._to_store` joins the current user's mirror state in one query per rendered batch, and only on the `for_current_user` path — the state is personal and must never ride along in a broadcast. The message actions follow it, so *Handled* disappears once the mail is out of the inbox.
- **Compose (9.1.0)** — a new email attached to nothing. Odoo always posts on a record, so the created row is its own thread, the same trick `_composer_target` uses for IMAP orphans. The shell is born handled, so an abandoned composer leaves nothing behind; on close it is either adopted (subject, recipients and Message-ID copied from the posted message) or deleted.
- **Target picker in the composer (9.2.0)** — an optional *File under* field carrying the shared `bf_chatter_target` picker. Pick a record and the composer is retargeted **before** sending, so the message is born on the right chatter with its followers and thread rather than being moved afterwards. The same hook covers scheduled sends, which read `model`/`res_ids` too.
- **Hourly write-back sweep `_cron_imap_writeback_sweep`.** `_cron_imap_reconcile` and `_cron_imap_mirror` both run server → Odoo; this closes the other direction. It reads the Message-IDs actually sitting in INBOX, resolves each owner's row, and replays the archive write-back on the ones already marked handled — covering a write-back that failed on a transient error, which nothing ever retried. Chatter-born rows carry no account and would be skipped, so the sweep binds them to the account whose INBOX it just observed them in. `dry_run=True` turns it into a plain gap report.

### Fixed

- **"Archive after import" left the mail in INBOX for good.** The re-route wizard wrote `active=False, status='archived'` by hand instead of calling `action_archive()`. Three silent consequences: `is_handled` stayed false so the mail never counted as handled; the row left *every* view, so it could not be found again to repair; and the IMAP write-back never fired, so the message stayed in the real mailbox. The wizard now goes through `action_archive()`, and the checkbox reads *Mark handled after import*.
- **The mirror cron could not see deactivated rows.** `search()` without `active_test=False` skipped them, freezing their IMAP state at the day they vanished and leaving snoozed ones asleep forever.
- **`imap_in_inbox` lied on chatter rows.** It defaulted to `True`, including on rows with no IMAP counterpart at all, so any gap count between the two sides started from a falsehood. It now defaults to `False`; only ingestion from an IMAP folder sets it. Views are unaffected — a chatter row enters the inbox through its `source`, not this flag.
- **The composed body survived neither retargeting nor the send.** `subject` and `body` are stored computes depending on `model`/`res_ids`: pointing the composer at another record fires `_compute_body`, which blanks the body when no template is set, and `_compute_subject`, which rewrites the subject from the record. Both are read before and rewritten after, in a *separate* write — an explicit write removes the field from the recompute queue, which a write grouped with its own dependency does not guarantee.

### Changed

- Category folders now span **all** mail, handled included, plus an *Uncategorised* folder. Scoping them to unhandled looked logical — a category sorts what is left to do — but on an inbox-zero mailbox they are then permanently empty and therefore useless. What they are for is browsing the archive.

## [18.0.8.2.0] — 2026-08-17

Consolidated entry. This release catches the public repository up from
18.0.6.7.2; the intermediate versions (6.8.0 → 8.1.0, developed and deployed
between 2026-08-15 and 2026-08-17) are grouped here by theme rather than
replayed one by one, because the tree they were built in is not itself
version-controlled.

### Added

- **Unified chatter-target picker (8.2.0).** The re-route wizard, the *Guess & import* preview rows and the IMAP browser's quick-route now designate their destination through the new `bf_chatter_target` module: one search box over every chatter-bearing model, results grouped by model with an icon and a context line, no model to pick first. A pasted Odoo URL, a bare id, a shorthand (`task:22299`), a technical reference (`bf.email:17`) or an invoice name resolves in the same box and surfaces as an *Exact reference*. This module's own copy of the model list, its copy of the resolver and the separate "quick link" field are gone.
- **Mobile REST/JSON API under `/bf_email_management/mobile/v1/` (6.8.0),** consumed by the Odoo Inbox Android app. Login is captured from the real web flow (`auth/start` is `auth="user"`, so password, SSO and TOTP all apply) and swapped for a bearer token; conversations are folded on `thread_root_id` rather than served row by row; remote content is blocked by default; attachments are indexed by position, never by `ir.attachment` id. Push runs over UnifiedPush (ntfy), with no Google dependency. Full contract in [MOBILE_API.md](MOBILE_API.md).
- **Outgoing attachments (6.9.0).** `POST /attachment/upload` (multipart, one file per call, 25 MB) parks a file and returns an id that `/reply` and `/compose` consume. `_mobile_claim_uploads` is a security boundary, not a lookup: without it `/reply` would accept any `ir.attachment` id.
- **Offline compose with a send ledger (7.0.0).** `bf.email.mobile.send` de-duplicates replays, so the app can write without a network and reconcile on reconnect.
- **Assertive test suite for the mobile API (7.0.1, 73 tests)** plus `tools/smoke_mobile_api.py`, which checks the contract's *shape* against a live instance and exits with a status code.
- **Address-book completion (`/contacts`) and rich-text bodies (8.0.0).** Plain text is escaped — what you type is text — while HTML mode is sanitised.
- **The instance advertises its branding to the app (7.3.0)**: company name, primary and dark colours, public URL, through `/ping` and `/config`.
- **Thread view can be turned off (8.1.0)** via `grouped` on `/threads`: each message becomes its own row, like an ordinary IMAP client.

### Security

- **A device token outlived the deactivation of its user (6.8.1).** Tokens never expire and `_resolve` only checked `device.active`, so archiving an account revoked the web session but said nothing about a bearer token issued months earlier. Deactivating the user is the one gesture everybody performs on departure, so it now closes this door too.
- **`/route` and `/compose` only checked half of the access rules (6.8.1)** — `check_access_rule` without `check_access_rights`.
- **A redirect could bypass the push SSRF guard (6.8.1).** `requests.post` follows redirects by default, so an endpoint verified as public could bounce to a private address. Redirects are now disabled and the host re-checked at send time.
- **Recipient, bulk and send caps (7.1.0).** 50 recipients across To + Cc, 100 rows per bulk action, 100 sends per device per hour on a sliding window. A bearer token lives on a phone and does not expire; the point is to bound the damage window, not to police normal use.
- **The attachment size cap fired too late (6.8.1)** — the controller materialised the bytes *before* comparing them to 25 MB.
- **Abandoned logins left a live device row forever (6.8.1).** `/auth/start` mints the device, token included, before the app has proved anything.

### Fixed

- **"Back to inbox" did not put anything back in the real inbox (7.2.0).** Archiving is bilateral — the message moves to `Archives/{YYYY}` on the IMAP server — but the reverse action only flipped the Odoo flag.
- **Opening a thread did not mark it read (6.8.1)**, so the notification badge disagreed with what the reader had plainly seen.
- **A sent attachment stayed parked under the upload marker (6.9.0)**, so the 24-hour garbage collector would have deleted a file out of an already-sent email.
- **Desktop snooze presets fired at the wrong hour (6.9.0).** `fields.Datetime.now().replace(hour=18)` is naive, therefore UTC.
- **Batched notifications arrived in reverse (6.8.1)** — the notification shade stacks by publication order.
- **"Compose" was broken for any user who is not a contacts manager (7.0.1).**

## [18.0.6.7.2] — 2026-07-24

### Fixed

- **The inbox raised an access error as soon as another user's email showed up in a list.** `web_read` ("mark as read on form open") flips every still-`new` row to `read`. But `web_search_read` calls `web_read` on the batch it returns (`odoo/addons/web/models/models.py:46`), so the override also runs on **lists**, not just on a single form. The two record rules shipped for `bf.email` are asymmetric — "visible to owner only" (`[('user_id','=',user.id)]`, full rights) and "admin sees all" (`[(1,'=',1)]`, **read-only**): a member of the "Email administrator" group can therefore read other people's rows but not write them. Any view that does not pin `user_id = uid` — the conversation thread (`action_open_conversation` filters on `thread_root_id` alone), a cleared filter, a global search — then returned a foreign row still marked `new`, and the implicit write failed **the entire request** with `AccessError`, not just the offending row. Marking is now restricted to rows the user can actually write (`_filtered_access("write")`), which also closes a privacy side effect: browsing someone else's mailbox no longer marks their email read on their behalf.

## [18.0.6.7.1] — 2026-07-24

### Fixed

- **"Sync now" failed with "Access to unauthorized or invalid companies" in a multi-company environment.** The three per-owner environments (`_cron_sync_emails`, and the two in `_sync_account`) were built with `with_user(target).with_company(target.company_id)`. But `with_company()` **prepends** to `allowed_company_ids` instead of replacing it: the caller's companies stayed in the context. Launched from the web UI with several companies active, the sync therefore switched to a target that does not belong to all of them, and `env.company` raised `AccessError` (`odoo/api.py`, `set(company_ids) - set(user_company_ids)`) — inside `_prepare_email_vals` (`"company_id": self.env.company.id`), **outside** the loop's `try/except`, so the whole action aborted without importing anything. The crons were never affected: they run with no `allowed_company_ids`, which is why the symptom only appeared on a manual trigger. The context is now **replaced** by the row owner's company alone.

## [18.0.6.7.0] — 2026-07-19

### Fixed

- **An email arriving through the gateway and marked "Handled" stayed in the IMAP inbox.** When the `bf.email` row already existed (chatter/gateway projection) at the moment the IMAP cron discovered the same Message-ID, `_ingest_rfc822` backfilled `imap_uid` / `imap_folder` / `imap_in_inbox` but **not** `account_id`. Yet the three mechanisms relying on that traceability all filter on `account_id`: `action_archive`, `_imap_writeback_archive` and `_cron_imap_mirror`. As a result, a row with source `gateway` or `chatter` was a candidate for neither bilateral archiving (the message stayed in INBOX indefinitely after clicking "Handled") nor mirroring (its `imap_in_inbox` never fell back to false). The backfill now sets `account_id`, and it also applies to rows that already had a UID but no account.

### Changed

- **The writeback checks the COPY status before deleting.** `_imap_writeback_archive` chained `COPY` then `STORE \Deleted` + `EXPUNGE` without reading the `COPY` status. `imaplib` only raises on `BAD`, never on `NO`: a refused `COPY` (missing target folder, quota, lock) was therefore followed by deleting the message, with no copy anywhere. A non-`OK` `COPY` now leaves the message in INBOX and logs a warning naming the target folder and the record.

### Known issue

- **The writeback trusts the stored `imap_uid` without verifying it.** When two `bf.email.account` rows target different mailboxes for the same user, a row may carry a UID recorded against the other mailbox. `UID COPY` then answers `OK` without copying anything (RFC 3501 requires silently ignoring absent UIDs), and the row is recorded as archived while the message has not moved. No email is lost, but the archiving is phantom in the database. Planned fix: check the UID against the Message-ID before trusting it, otherwise fall back to a `HEADER Message-ID` search.

## [18.0.6.5.0] — 2026-07-06

### Changed

- **Incoming emails with no notified user now fall back to the record's followers, not the cron user.** `_route_target_users` projected one `bf.email` row per internal user *notified* on the message; when none was (the typical case: a client reply logged on a record as a plain "Note" — the `mail.mt_note` subtype, which notifies nobody, and which is what Odoo does for replies to **invoices** `account.move`, unlike tasks, which arrive as "Discussion" and notify the followers), the message fell back to the user running the sync cron (the cron's uid), who thereby inherited every unattributable email. Now, absent a notified user, the row is assigned to the **internal followers of the underlying record** (`model`/`res_id`) — a reply to an invoice goes to the invoice's salesperson/followers, a reply to a task to its followers. Only genuine orphans (no linked record, or a record with no internal follower: bounces, third-party notifications) still fall back to the cron user, so nothing is lost. The fallback is bounded and defensive (uninstalled model, target not a `mail.thread`, deleted record): a failure to look up the followers can never break the projection cron. Retroactive: no — only new messages are routed this way.

## [18.0.6.4.1] — 2026-07-02

### Fixed

- **Replies to orphan emails no longer pollute the user's own contact record.** `_composer_target` fell back for orphans (no linked record) to the user's `res.partner`: every reply was posted in the chatter of their own record, and correspondents' replies came back there through threading (`References`). The fallback is now the `bf.email` row itself (it has inherited `mail.thread` since 4.0): the conversation stays attached to the email it continues. The historical threads accumulated on the record were reassigned to their records (or to their bf.email row) in the database.

## [18.0.6.4.0] — 2026-07-02

### Added

- **Reading pane: a batch of 6 refinements.** (1) **Gmail-style auto-advance**: "Handled" and "Snooze" load the next email in the list (the order is captured before the action, falling back to the previous one and then to the same position) instead of closing the pane. (2) **The active row is highlighted** in the list (`table-info`) — the renderer subscribes to the pane's state through the sub-env (`useSubEnv` plus a second `useState` on the renderer side for cross-component reactivity). (3) **Keyboard navigation**: `J`/`K` = next/previous, `E` = Handled, the same vocabulary as the IMAP browser (`useHotkey`, editable fields ignored; the arrow keys stay with the list's native navigation). (4) **Clickable attachments**: named badges with direct download (`/web/content`), through the new `get_preview_attachments` method (bf.email attachments for IMAP, `mail.message.attachment_ids` for chatter/gateway, without sudo). (5) **Forward** and **Download .eml** buttons in the action row. (6) **Escape closes the pane.**

## [18.0.6.3.0] — 2026-07-02

### Changed

- **Reading pane: more room, a resizable splitter and a scrolling header.** Wider defaults (right 44% → 50%, bottom 45% → 55%, width cap removed) and a **mouse resize handle** between the list and the pane (bounded 25–75%, size remembered per orientation in `localStorage` `bf_email.preview_size.right|bottom`; `pointer-events: none` on the iframe while dragging so the mouse is not lost). The header (subject, From/To/Cc, action buttons) **now scrolls with the body**: the iframe is auto-sized to its content (`contentDocument.scrollHeight` plus a `ResizeObserver` for late-loading images, possible thanks to `allow-same-origin`) and the outer container becomes the single scrolling context — the pane's full height goes to the message.

## [18.0.6.2.0] — 2026-07-02

### Changed

- **Reading pane: your choice of position, right or bottom (Outlook style).** The single button becomes a group of two in the control panel (columns = pane on the right, rotated columns = pane at the bottom); clicking the active position hides the pane. `bottom` mode: a vertical split (`flex-column`, pane at 45% height, `border-top`); `right` mode: unchanged (44% width). The `localStorage` preference is extended (`right`/`bottom`/`0`, with the old `1` migrated to `right`).

## [18.0.6.1.0] — 2026-07-02

### Added

- **An optional reading pane in the list view (Gmail/Outlook style).** A new `js_class="bf_email_preview_list"` on the `bf.email` list view: a button (columns icon) in the control panel enables a right-hand pane (~44%, hidden below lg). Enabled, clicking a row loads the email into the pane — headers (From/To/Cc/date/attachments/linked record), a **sanitised** body (`body_html_display`) rendered in a script-free `iframe sandbox` (the same pattern as the IMAP browser, links openable through `allow-popups`), and Reply / Handled / Return to inbox / Snooze / Open buttons — and marks the email "Read" (the row decoration is refreshed). Disabled, the standard list behaviour is intact. The preference is persisted in `localStorage` (`bf_email.preview_pane`). OWL template inheritance from `web.ListView` (primary mode, replacing the Renderer with `$0` — the literal must be the EXACT text content of the node, since `template_inheritance.js` matches `text()='$0'` strictly).

## [18.0.6.0.0] — 2026-07-01

### Added

- **"Handled" / "Snooze" / "Return to inbox" chatter buttons.** Three new actions on hover over each chatter message (the `mail.message/actions` registry, the same mechanism as "Download as .eml"): no more going back to the Emails app to take an email out of the inbox once the record is dealt with. The `bf.email` mirror is resolved by Message-ID plus the current `user_id` (`mail.message.action_bf_mark_handled` / `action_bf_snooze` / `action_bf_unhandle`); if no mirror exists yet and the message is projectable (an incoming email, or a comment that notified by email), it is ingested on the fly and then handled — the same contract as `imap_browser_mark_handled`. The buttons are visible on `email`-type messages and on non-note comments, for internal users only.
- **"Handled" closes the email's reminders.** `action_archive` now marks as done (with feedback) the open activities carried by the `bf.email` row itself — a handled email no longer nags. Activities on linked tasks/tickets are never touched.
- **Default rules for every new user.** The 4 factory sorting rules (noreply, List-Unsubscribe, client_rank, supplier_rank) only existed for the user who installed the module (XML records). They are now seeded automatically (through `bf.email.rule._seed_defaults_for_user`) when a user with no rules yet creates their first `bf.email.account`.

### Changed

- **Multi-user chatter/gateway projection (fan-out per recipient).** `_cron_sync_emails` assigned every Odoo email (chatter plus gateway) to the cron's user (`base.user_admin`) — a second user never saw the Odoo-internal emails, only their own IMAP. The cron now projects each message **once per internal user involved** (author plus notified recipients, through `_route_target_users`), each row created in its owner's environment (`with_user`, the same pattern as `_sync_account`): dedup, direction and rules apply per owner. It falls back to the cron user when no internal user is involved (nothing is lost). Service accounts are excluded through the `bf_email.route_exclude_user_ids` ICP (for example a service API user such as an automated process). The `UNIQUE (message_id_header, company_id, user_id)` constraint already supports the fan-out.
- **`_detect_direction` is now relative to the user.** "Outgoing" means *I am the author* (`env.user`), no longer "the author is some internal user". This is required by the fan-out: a colleague's email is incoming for me. No change for existing single-user data.
- **A coherent dashboard for the admin group.** The ORM KPIs (`_date_domain`) and every navigation action now carry an explicit `user_id = uid` bound, aligned with the SQL KPIs: a member of `group_email_admin` sees their own dashboard, not a global mix.
- **The contact record's "Emails" counter is bounded per user.** `res.partner.bf_email_count` (raw SQL, which bypasses record rules) now counts only the current user's rows — consistent with the drill-through.

### Security

- **The admin group no longer sees other people's IMAP accounts (passwords in clear).** The `bf_email_account_rule_admin_all` rule (global read) exposed every user's `password` field through RPC/export — `password="True"` in the view only masks the widget. The rule is removed: members of `group_email_admin` see every email and every rule, never other people's accounts.
- **"Initial import" restricted to the admin group.** The wizard read EVERY `mail.message` in the database in `sudo` (subjects plus record names beyond the access rules) and copied that metadata into rows owned by whoever ran it — available to any internal user. The menu is restricted to `group_email_admin`/`base.group_system`, plus an explicit `has_group` check in `action_run` (menu gating does not protect the RPC endpoint).
- **Consistent IMAP injection defence.** `imap_browser_get_folders` quoted the `STATUS` folder name by hand (`f'"{name}"'`) instead of using `imap_quote_mailbox` — now aligned with the rest of the module (defence in depth; the value comes from the server's `LIST`, not from the user).

### Notes

- A known and accepted single-user residue: `_cron_recompute_expected_reply` aggregates median response times per partner across all users (analytical, no visibility leak). The ntfy relay for calendar reminders remains a global endpoint (`bf_email.ntfy_reminder_url`).
- Historical chatter/gateway rows remain owned by the admin user; the fan-out applies to messages created after the deployment.

## [18.0.5.8.0] — 2026-06-25

*(entry reconstructed after the fact on 2026-07-01 — the version had been deployed without a changelog note)*

### Fixed

- **The menu badge, the "Inbox" action and the `filter_inbox` filter are scoped to `('user_id', '=', uid)`.** Before, a member of the "all emails" group saw EVERY user's inbox (and the badge counted everything). Deployed together with `bf_email_systray` v18.0.1.1.0 (per-user systray counter).

## [18.0.5.7.0] — 2026-06-17

### Security

- **Hardening against IMAP command injection (CRLF).** `imaplib` does not validate its arguments: a sender- or user-controlled value (Message-ID, folder name, UID) containing a `CR`/`LF` could inject a second command into the authenticated session. New centralised guards in `bf_email_imap` — `imap_quote_mailbox` (escapes `\`/`"`, rejects `CR`/`LF`), `imap_reject_crlf`, `imap_uid_token` (digits plus `, : *` only) — applied to: `select_folder` (covering every `SELECT`, including the browser/backfill wizards that bypassed the OWL validation), the `SEARCH HEADER Message-ID` and the target `COPY` in `_imap_writeback_archive`, and the `COPY`/`STORE` in `imap_browser_move` / `imap_browser_move_to_trash` (where the UID was previously a raw `str(uid)`).
- **Stored XSS — an incoming email's raw HTML is no longer rendered as-is.** The `body_html` field is deliberately unsanitised (preserving the source, with sanitisation at reply time). It was nonetheless displayed raw in the form and in the browser wizard's preview, executing an `<img onerror=…>` in the user's session. A new non-stored computed field `body_html_display` (= `html_sanitize(body_html)`) is rendered in the form; `bf.email.browser.preview_body_html` switches to `sanitize=True`. `body_html` stays raw for the reply/forward builders. (The OWL browser preview was already safe — an `iframe sandbox` without `allow-scripts`.)
- **Access control — the "guess the destination" wizard.** `bf.email.guess.route.action_confirm` posted the email into the target's chatter through a `sudo` proxy, without checking the user's rights on that target (the `Reference` field being freely editable). Added a per-target `check_access_rights('write')` plus `check_access_rule('write')` before posting, aligned with the re-routing wizard.

### Fixed

- **A permanent capture gap in the `Sent` folder.** The IMAP capture paths advance **one-way** watermarks: `_cron_sync_imap` by UID (`last_uid_inbox` / `last_uid_sent`). Any message skipped or transiently failing during a cycle is passed over **permanently** — never retried — because the watermark moves beyond it. Reconciling a live `Sent` folder against the `bf.email` rows: **492 of 493 messages already captured; 1 missing** — an email sent from a mail client (UID 7426), never imported into Odoo, which the IMAP pass should have turned into an orphan but which `last_uid_sent` had already moved past without creating a row. Recovered through the new reconciliation pass. *(Note: 3 other messages from a thread filed into a task appeared "missing" to an `active=True` query — they had in fact been captured and then archived by the filing; no bug.)*
  - **An IMAP reconciliation pass** (`_cron_imap_reconcile`, a cron every 6 h, `data/imap_reconcile_cron.xml`). Independent of the watermarks: it re-sweeps the last N days (the `bf_email.reconcile_days` ICP, default 30) of the live folders (`INBOX` + `Sent`) and ingests any `Message-ID` with no `bf.email` row for the owner. **Capture side only — IMAP read-only (EXAMINE), no COPY/EXPUNGE/write.** Idempotent (dedup by `message_id_header` plus `user_id`). Use `_cron_imap_reconcile(days=60)` or `folders=['Sent']` for a targeted one-off catch-up.

### Changed

- **The chatter projection cron's bound is hardened (latent).** `_cron_sync_emails` filtered by **strict** `create_date > last_sync`. Since `create_date` is not unique (a batch import inserts a whole thread at the same second), if the watermark lands exactly on that second, messages sharing that instant can be skipped with no way back. Changed to `create_date >= last_sync`; `_should_sync` already dedups by `(message_id, user_id)`, so no duplicate is created. *Preventive hardening — no incident was observed attributable to this bound, but the risk was real for emails sent through Odoo (SMTP) that are absent from the IMAP folders, which the reconciliation does not cover.*

## [18.0.5.6.0] — 2026-06-16

### Added

- **"New ▾ › Lead" (crm.lead).** A new menu entry creating a CRM lead/opportunity from the email, with the email imported into its chatter. A non-stored computed field `has_crm` (through `_compute_optional_apps`): the entry only appears when the `crm` module is installed (no new hard dependency). `crm.lead.type` defaults on its own (lead or opportunity depending on the "leads" feature).
- **Attachment de-duplication settings.** `bf_email.import_attach_originals` and `bf_email.import_attach_eml` (both on by default) allow disabling either the plain attachments or the `.eml` (which already contains them) when importing into a chatter — for storage-sensitive tenants.

### Changed

- **Shared implementation between reroute and "New ▾".** `bf.email.reroute._reroute_one` now delegates to `bf.email._import_into_chatter(target, force_file=True)`: a single implementation of "import an email into a chatter" (body plus attachments plus `.eml`), instead of two diverging copies. A welcome side effect: "Link to a record" now also attaches the `.eml`. The now-unnecessary `base64` / `bf_email_imap` imports were removed from the wizard.
- **"New ▾" marks the email "Handled".** After a record is created successfully, `is_handled=True` is set on the `bf.email` row (the "Handled" flag already used by the Inbox filter, independent of the read/replied status, reversible through "Return to inbox"): the email leaves the sorting queue once it has become a task/lead/invoice.

## [18.0.5.5.0] — 2026-06-16

### Changed

- **"New ▾" imports the email into the chatter, not into the description.** The five actions (`action_create_task` / `action_create_helpdesk_ticket` / `action_create_expense` / `action_create_vendor_bill` / `action_create_customer_invoice`) created the record through a blank prefilled form in which **the email body was poured into `description` / `narration`** — a free-text field that has no business receiving an email. The record is now created immediately and **the email is imported into its chatter** (rendered body plus the original attachments plus the full `.eml`, rebuilt where needed), then the `bf.email` row is filed under the new record (IMAP orphans promoted, the Message-ID preserved so future replies re-attach). This is exactly the artefact "Link to a record" already produces. The `description` / `narration` fields stay empty.
  - Since `helpdesk.ticket.description` is `required`, it receives a short pointer to the thread (the full email lives in the chatter).
  - New helpers `bf.email._import_into_chatter` (the same logic as `bf.email.reroute._reroute_one`), `_materialize_email_attachments` and `_spawn_from_email`.
  - **Safety net:** create plus import run inside a `savepoint`; any exception (a missing required field — for example no employee for an expense — or a failed import) falls back to the old blank `default_*` form, so the button is never stuck on a production record.

## [18.0.5.4.0] — 2026-05-25

### Fixed

- **Replying to orphan emails: a corrupted editor (cursor stuck inside the quote, signature swallowed).** The quoted body of IMAP rows with no chatter injected the original email's raw HTML (`body_html` is only NUL-stripped, never sanitised): full documents, `<style>` blocks, Outlook/`mso` residue, unclosed tags. Loaded as-is into the OWL editor, that HTML reorganised the DOM and swallowed the editable line and the signature placed above the quote. `_build_reply_quote_body` (the orphan branch) and `_build_forward_body` now run `tools.html_sanitize` over the body, as the chatter branch already does through `_prep_quoted_reply_body`.
- **A duplicated "Re:" on the subject.** The chatter's standard reply button (`mail_quoted_reply.reply_message`) prefixed `Re:` unconditionally → "Re: Re: …". On the `bf.email` side, `_open_composer` only checked for an exact `Re:` header and let "Re: Re:" and the French "Ré :" (with a space before the colon) through. A new `subject_utils.dedup_subject_prefix` helper reduces any stack of prefixes (`Re`/`Ré`/`Rép`/`Fwd`/`Fw`/`Tr`, with or without a space) to a single canonical prefix; applied in `_open_composer` **and** in a `mail.message.reply_message` override. The `mail_quoted_reply` dependency is now declared explicitly in the manifest (deterministic MRO order).

## [18.0.5.3.0] — 2026-05-20

### Added

- **A "New ▾" button on the email record.** A new OWL header widget (`bf_email_new_record_dropdown`) creating a record from the email: **Task** (`project.task`), **Ticket** (`helpdesk.ticket`), **Expense** (`hr.expense`), **Vendor bill** and **Customer invoice** (`account.move`, `in_invoice`/`out_invoice`). Each entry opens the **prefilled** creation form (subject → name/ref, contact → partner, body → description) through the `default_*` `context`; "create only" behaviour — the email is neither attached to the chatter nor marked "Handled" (use "Link to a record" for that). Backend: the `bf.email.action_create_task` / `action_create_helpdesk_ticket` / `action_create_expense` / `action_create_vendor_bill` / `action_create_customer_invoice` methods plus the `_open_create_form` helper.
- **Optional Helpdesk / Expenses detection.** Non-stored computed fields `has_helpdesk` / `has_expense` (`_compute_optional_apps`): the *Ticket* / *Expense* menu entries only appear when `helpdesk_mgmt` / `hr_expense` are installed. No new hard dependency in the manifest — the module stays portable.

## [18.0.5.2.0] — 2026-05-20

### Fixed

- **Replying to orphan emails: missing signature and "quote mode".** For IMAP rows with no associated chatter (`mail_message_id` empty), the reply body contained only a `<blockquote>` — no editable line above it, no signature. The body now reproduces the structure of `mail.message._prep_quoted_reply_body` (editable line plus the user's signature plus the quote), as chatter replies do. New helper `bf.email._compose_signature_block`.
- **Forwarding: an emptied body.** Forwards passed `is_quoted_reply=False`, but `mail_quoted_reply._compute_body` only injects `quote_body` when that flag is true — the forwarded body was therefore silently lost and the composer opened empty. `_open_composer` now forces `is_quoted_reply=True` for both reply **and** forward, and `_build_forward_body` includes the editable line plus the signature.

### Added

- **A read-only admin zone on emails.** A new `group_email_admin` group (the "Email management" category) with read-only `[(1, '=', 1)]` `ir.rule` records on `bf.email`, `bf.email.account` and `bf.email.rule`. ORed with the existing owner rules, they give an admin visibility over every email while normal users still see only their own; no write access on other people's rows. Group membership is NOT shipped as data — assign it manually, to humans only.
- **A dedicated admin menu plus a red banner.** A new "All emails — admin" action/menu (gated by `group_email_admin`, `bf_admin_zone` context); a permanent red banner in the form and `decoration-danger` colouring of rows belonging to another user, through the non-stored computed field `is_foreign_owner`.

## [18.0.5.0.0] — 2026-05-12

### Added

- **IMAP browser — quick-target reroute.** The **Route…** button in the preview pane and in the bulk action bar now exposes a dropdown with three frequent targets (Task, Ticket, Contact) plus *Other target…*. The chosen target prefills `target_reference` in the `bf.email.reroute` wizard: for `res.partner`, the email's partner is selected directly; for `project.task`/`helpdesk.ticket`, the existing suggestion is kept but bounded to the requested model. Backend: a new `bf.email.imap_browser_quick_reroute(folder, uids, target_model=None)` RPC accepting either a single UID or a list.
- **Multi-selection plus bulk reroute.** Every browser row shows a checkbox. When at least one is ticked, a blue action bar appears above the list: *N selected*, a **Route…** dropdown, **Handled**, **Clear selection**. The `bf.email.reroute` wizard posts one `mail.message` per email onto the common target. The selection is cleared when the folder changes or after a destructive action.
- **A "Snooze" button.** The `bf.email.snooze` wizard (which existed but was not wired into the OWL view) is now reachable from the preview pane and the `h` hotkey. Backend: `imap_browser_snooze(folder, uid)`.
- **An "Activity" button (create an activity from an email).** Opens `mail.activity` with `target="new"` and `default_res_model=bf.email`, `default_res_id`, `default_summary` (the truncated subject), `default_note` (From/Subject in HTML). Hotkey `t`. Backend: `imap_browser_create_activity(folder, uid)`.
- **A "State" column.** A new column in the message list showing, as Font Awesome icons with tooltips: `fa-check-circle` (already routed), `fa-moon-o` (snoozed, `snoozed_until > now`), `fa-reply` (status=`replied`). It replaces the old ✓ badge that was stacked in the action column.

### Changed

- **The "Route" button is always visible.** The preview pane's button is no longer hidden when the email has already been ingested into `bf.email`; it now allows re-routing to another record (still blocked by the wizard with an explicit `UserError` if the row is already attached to a chatter — unchanged wizard behaviour).
- **`imap_browser_get_messages` enriched.** Each message dict now includes `is_snoozed` and `is_replied` (computed from `bf.email.snoozed_until` and `status='replied'` respectively) to feed the State column without an extra round trip.
- **`bf.email.reroute._suggest_target_reference`** accepts a new `model_hint` kwarg (`project.task` / `helpdesk.ticket` / `res.partner`) bounding the suggestion to the requested model. Without a hint, behaviour is unchanged.
- **The `escape` hotkey** clears the multi-selection when it is non-empty, otherwise the search (the previous behaviour).

### Notes

- No schema migration — `bf.email.reroute.target_model_hint` is a Char on a `TransientModel`.

## [18.0.4.0.0] — 2026-05-10

### Breaking

- **Per-user pivot.** The module no longer manages a single shared IMAP mailbox. Each internal user now owns one or more `bf.email.account` rows and only sees their own `bf.email`, `bf.email.account`, and `bf.email.rule` records via a record-rule on `user_id`.
- **Security groups removed.** `group_email_user` and `group_email_manager` (and the module category) are unlinked by `migrations/18.0.4.0.0/post-migrate.py`. ACLs target `base.group_user` directly; the per-row `ir.rule` does the isolation. No admin bypass.
- **IMAP credentials moved.** The `ir.config_parameter` keys `bf_email.imap_host`, `imap_port`, `imap_user`, `imap_password`, `imap_archive_folder`, `imap_writeback_archive`, `imap_batch_size`, `imap_last_uid_inbox`, `imap_last_uid_sent`, `sync_batch_size`, and `auto_link_threshold_days` are migrated to per-account fields and then deleted. `bf_email.last_sync_date` is kept (chatter projection still uses it).
- **`_ingest_rfc822(raw, uid, folder, account)`** — signature changed: the last positional argument is now a `bf.email.account` row instead of the `configured_user` string. Same for `_sync_imap_folder(conn, folder, account)`.

### Added

- **`bf.email.account`** model — per-user IMAP credentials (host, port, login, password), per-folder UID watermarks (`last_uid_inbox`, `last_uid_sent`), per-account archive folder template, batch size, writeback toggle, auto-link threshold, plus a `state` (draft/connected/error) and `last_error` for diagnostics. Actions: **Test the connection** and **Sync now**.
- **Menu** `Emails → Configuration → My IMAP accounts` (replaces the legacy Settings panel) listing only the current user's accounts.
- **`bf.email.user_id` + `account_id`** fields. New SQL constraint `UNIQUE(message_id_header, company_id, user_id)` lets two users ingest the same Message-ID without collision.
- **`bf.email.rule.user_id`** — required Many2one on `res.users`. `_apply_rules()` only evaluates rules whose `user_id` matches the row owner; `action_replay_rules()` operates only on the current user's own rows.
- **Migration ICP override** — set `bf_email_management.legacy_owner_uid` on `ir.config_parameter` before upgrading to override the legacy-owner auto-resolution (defaults to the lowest active non-share user with `id > 1`).

### Changed

- **Crons refactored** — `_cron_sync_imap` and `_cron_imap_mirror` now iterate over `bf.email.account.search([('active', '=', True)])` and run each sync via `with_user(account.user_id)`, so new rows inherit `user_id` and `company_id` from the account owner.
- **Dashboard SQL** — every raw `cr.execute` in `bf_email_dashboard.py` now appends `AND be.user_id = %s` so direct-SQL aggregates respect per-user isolation (record rules don't fire on `cr.execute`).
- **`mail.notification` propagation** — read-state propagation no longer reads the legacy single IMAP user from ICP; it derives the recipient internal user from `res_partner_id` and only flips rows owned by that user.
- **`mail.message.action_download_eml`** — adds `('user_id', '=', self.env.uid)` to the bf.email mirror lookup to prevent cross-user raw-RFC2822 access via a shared chatter message.
- **Wizards** — `bf.email.browser` and `bf.email.imap.backfill` gain an `account_id` selector (default = current user's first active account; domain `[('user_id', '=', uid)]`). The IMAP browser RPC surface (`imap_browser_*`) accepts an optional `account_id` and validates ownership.

### Removed

- `res.config.settings` IMAP fields (`bf_email_imap_host`, `bf_email_imap_port`, `bf_email_imap_user`, `bf_email_imap_password`, `bf_email_imap_writeback_archive`, `bf_email_imap_archive_folder`, `bf_email_imap_batch_size`, `bf_email_auto_link_threshold_days`) and `action_bf_email_test_imap`. The functionality lives on `bf.email.account` now.
- Tenant-specific default rule `rule_internal_bluefox`. Users define their own internal-domain rules.

### Migration notes

The 18.0.4.0.0 migration:

1. Resolves the **legacy owner uid** (from `bf_email_management.legacy_owner_uid` ICP, or the lowest active non-share user id `> 1`, falling back to `SUPERUSER_ID`).
2. Adds `bf_email.user_id`, `bf_email.account_id`, and `bf_email_rule.user_id` columns via raw SQL in **pre-migrate** to satisfy the new `required=True` constraints during Odoo model setup.
3. Cleans up FK references that point to the legacy `group_email_user` / `group_email_manager` (`ir_model_access`, `res_groups_users_rel`, `rule_group_rel`, `res_groups_implied_rel`) so `unlink()` succeeds in post-migrate.
4. Drops the legacy `UNIQUE(message_id_header, company_id)` constraint so the new three-column constraint can take its place during the registry rebuild.
5. In **post-migrate**, creates a single `bf.email.account` row from the legacy ICP credentials (owned by the resolved owner), links the existing IMAP `bf.email` rows to it via `account_id`, deletes the legacy `bf_email.imap_*` ICP rows, and unlinks the legacy groups + the module category record.

## [18.0.3.8.0] — 2026-05-10

### Added
- **IMAP browser preferences** — a gear button next to the search bar opens a panel with 5 settings persisted in `localStorage` (key `bf_email_browser_settings_v1`, versioned schema):
  - **Date format**: relative ("today 14:35", the default) versus absolute ("2026-05-10 14:35").
  - **Sender display**: name only (default), address only, or "Name &lt;address&gt;".
  - **Messages per page**: 50 / 100 (default) / 200 / 500 — reloads the current folder on change.
  - **Display density**: comfortable (default) or compact (`table-sm`).
  - **Bold unread messages**: on (default) / off.

### Notes
- The panel is purely client-side: no server round trip, no Odoo table. Cross-browser means unsynchronised (deliberate — each workstation sets its own comfort). Per-user sync through `res.users` will come if the need appears.

## [18.0.3.7.0] — 2026-05-10

### Added
- **IMAP browser — UX round 2**: 10 Apple Mail / Thunderbird style improvements, in a single commit.
  - **A folder tree** in the sidebar: `Archives` expands into `2024 / 2025 / 2026` (parsed on `/`). A `▸ / ▾` toggle, with parents auto-expanded on first load.
  - **Unread plus total counters** per folder: `imap_browser_get_folders` calls `STATUS folder (MESSAGES UNSEEN)` after the `LIST`. A blue badge when unread > 0, muted grey otherwise.
  - **Bold rows when unread**: `fetch_headers_bulk` now retrieves the IMAP `FLAGS` alongside the headers; the absence of `\Seen` gives `fw-bold`.
  - **A parsed sender name**: `email.utils.parseaddr` server-side; the *Sender* column shows "Symbifox" instead of "Symbifox &lt;notifications@github.com&gt;". The full address is in the tooltip.
  - **Apple Mail style relative dates**: `today 14:35` / `yesterday 09:12` / `Mon 14:35` / `5 May` / `2024-12-05` depending on age.
  - **Keyboard shortcuts** through `useHotkey` (Odoo core): `J/K` or `↓/↑` to navigate · `R` reply · `Shift+R` reply all · `F` forward · `E` Handled · `Del`/`Backspace` Trash · `Y` route · `/` focus search · `Esc` clear search.
  - **Search within the loaded page**: an `<input type="search">` above the list, filtering `subject` + `sender_name` + `from` client-side in real time.
  - **A per-row "Handled" button**: a `✓` icon at the right of each row. No need to click the row first — a single click ingests, archives and jumps to the next row.
  - **Automatic jump to the next message** after Handled / Delete / drag-and-drop. No more empty preview pane in the middle of triage.
  - **Infinite scrolling**: the Previous / Next buttons are gone, replaced by an `IntersectionObserver` loading the next page when you scroll down (rootMargin 200 px). Pages already loaded stay visible.
  - **Drag-and-drop between folders**: dragging a row onto a folder in the sidebar calls `imap_browser_move` server-side (COPY + EXPUNGE).

### Added (server)
- `bf_email_imap.fetch_headers_bulk` now returns `{uid: (msg, seen)}` instead of `{uid: msg}`. Two call sites updated (`bf.email.imap_browser_get_messages` and `bf.email.browser.action_load_page`).
- `bf.email.imap_browser_reply_all(folder, uid)` for the Shift+R shortcut, mirroring `imap_browser_reply`.
- `bf.email.imap_browser_move(folder, uid, dst_folder)` for drag-and-drop. Refuses an empty target, or one equal to the source.

## [18.0.3.6.0] — 2026-05-10

### Changed
- **IMAP browser: iframe preview plus full actions** — the email body is now rendered inside an `<iframe sandbox="allow-same-origin" srcdoc="…">` with a small HTML container (Lexend / system fallback, 12 px margins, `img { max-width: 100% }`, `pre { white-space: pre-wrap }`, blue-grey quotes). No more CSS leaking between the email and the Odoo interface, and no more horizontal overflow on emails with 800 px wide tables.
- **An action bar under the subject**: *Reply* (auto-ingestion plus a composer pointed at the bf.email row), *Forward* (same, in forward mode), *Handled* (auto-ingestion plus `action_archive`, which COPY+EXPUNGEs to `Archives/{YYYY}`), *Route* (only when not yet ingested), and *Delete* on the right (moves to `Trash` on the IMAP server through COPY+EXPUNGE, without touching bf.email). After *Handled* or *Delete*, the message is removed from the in-memory list.

### Added
- 4 new RPC methods on `bf.email` consumed by the OWL client:
  - `imap_browser_reply(folder, uid)` — conditional ingestion plus `action_reply()`
  - `imap_browser_forward(folder, uid)` — conditional ingestion plus `action_forward()`
  - `imap_browser_mark_handled(folder, uid)` — conditional ingestion plus `action_archive()` (bilateral writeback)
  - `imap_browser_move_to_trash(folder, uid)` — IMAP `COPY uid Trash` plus `EXPUNGE` in the source folder

### Notes
- *Delete* explicitly refuses when the source folder is already `Trash/*` — no permanent deletion from this browser, use the IMAP webmail.
- The iframe has `allow-same-origin` but no `allow-scripts`: scripts inside emails are neutralised.

## [18.0.3.5.0] — 2026-05-10

### Changed
- **The IMAP browser rebuilt as two panes, Apple Mail / Thunderbird style** — the action moves from a `bf.email.browser` form view to an OWL client action (`bf_email_browser`). Layout: a left sidebar (240 px) with the IMAP folder list, and a right panel split vertically (50/50) between the message list at the top and the body at the bottom. Clicking a folder loads the first page (newest first, 100 messages). Clicking a message loads the body through FETCH RFC822 and shows it in the bottom panel with *Ingest* / *Ingest and route* buttons. All IMAP I/O goes through 5 new `imap_browser_*` RPC methods on `bf.email`; the `bf.email.browser` TransientModel remains as a diagnostic action not tied to a menu.
- Real pagination (Previous / Next 100 messages) with a "1–100 / N" counter in the list header.

### Notes
- The `action_bf_email_browser` action is now an `ir.actions.client` (tag `bf_email_browser`) — the menu points at the same place, but opens the OWL view instead of the transient form.
- Version 18.0.3.4.0 added the TransientModel plus its form; 18.0.3.5.0 keeps that as a fallback and makes OWL the default path.

## [18.0.3.4.0] — 2026-05-10

### Added
- **IMAP browser** — a `bf.email.browser` wizard (menu: Emails → IMAP browser) opening any IMAP folder (Archives/2024, Trash, Junk, Drafts, Templates, Snoozed, …) read-only, with no automatic ingestion. Shows up to 500 messages per page (newest first), with a full-screen preview (subject / sender / HTML body), an "Already ingested" indicator per row, and three per-row actions: *Preview*, *Ingest* (creates the `bf.email` row), *Ingest and route* (opens the prefilled Reroute wizard). Reuses the existing `bf_email_imap` helpers (`open_connection`, `select_folder`, `search_uids_in_range`, `fetch_rfc822`, `parse_rfc822`, `extract_body`) and `bf.email._ingest_rfc822` for ingestion.
- **`bf_email_imap.fetch_headers_bulk(conn, uids)`** — a new helper doing a single `FETCH (BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT MESSAGE-ID)])` over N UIDs and returning `{uid: email.message.EmailMessage}`. Avoids N IMAP round trips to populate the browser's table.
- **"Guess and import"** — a bulk server action on the `bf.email` list (Action → Guess and import). For each selected IMAP-orphan row, it runs `bf.email.reroute._suggest_target_reference` *per row* (rather than globally) so that a distinct target is prefilled per email when the contact has exactly one open task or ticket. Shows an editable list with a confidence badge (high / none) that the user can correct before confirming. A single confirmation routes N rows to N independent targets through `bf.email.reroute._reroute_one`, propagating the `mark_replied` / `archive_after` flags.

### Notes
- The browser never writes to the IMAP server (every selection is `readonly=True`). No risk of accidentally ingesting Trash / Junk: it takes an explicit click per message.
- "Guess and import" and the existing Reroute wizard coexist: the classic Reroute stays useful when every selected row goes to the *same* target. The new wizard is for independent N→N.
- No migration needed — both new models are `TransientModel`s. The tables are created automatically on install/upgrade.

## [18.0.3.3.0] — 2026-05-10

### Fixed
- **Rule-driven auto-handle never archived on IMAP** — `_apply_rules` wrote `is_handled=True` directly via `rec.write(vals)` and never invoked `_imap_writeback_archive`. Rules like *"List-Unsubscribe → Marketing + Traité"* and *"Expéditeurs noreply → Notification + Traité"* therefore left every matching message in the IMAP INBOX while marking it Traité in Odoo. The 18.0.2.4.0 backfill caught the chatter/gateway race cohort but not this one — they were two distinct root causes. `_apply_rules` now collects records that transitioned to handled and calls `_imap_writeback_archive` on the batch (gated on the same ICP `bf_email.imap_writeback_archive`, exception caught + warned).

### Migration
- `migrations/18.0.3.3.0/post-migrate.py` — same 180-day handled-but-still-in-inbox replay as 18.0.2.4.0, in 50-row IMAP chunks. Catches up rows accumulated between the 2.4.0 deployment and the 3.3.0 fix.

## [18.0.3.2.0] — 2026-05-10

### Changed
- **Reuse `mail_composer_cc_bcc` for Cc / Bcc** — 18.0.3.0.0 introduced its own `bf_to_partner_ids` / `bf_cc_partner_ids` / `bf_bcc_partner_ids` fields with a parallel composer view, but BF prod already had `mail_composer_cc_bcc` (Camptocamp / OCA-style) installed since 2026-03 with `partner_cc_ids` / `partner_bcc_ids` always-visible on the composer. Result: when the BF Reply-All flag was on, the user saw two Cc fields and two Bcc fields stacked. The split fields and view override are now removed; the BF Reply-All dispatcher feeds the existing `mail_composer_cc_bcc` plumbing via `default_partner_cc_ids` in context. To make the context defaults survive the inherited `_compute_partner_cc_bcc_ids` recompute (which otherwise resets to the company default on every fresh wizard), this module now overrides that compute and honors the context defaults when present.
- **Manifest now hard-depends on `mail_composer_cc_bcc`** — previously bf_email_management worked standalone; now we rely on its fields, so it's listed in `depends`.

### Added
- **Settings page « Inbox unifiée »** — Settings → Inbox unifiée surfaces the IMAP credentials (host / port / user / password), the bilateral archive toggle + folder template, the IMAP batch size and the auto-link threshold. All four params previously required Technical → Parameters → System Parameters editing. A "Tester la connexion" button opens an IMAP4_SSL session with the saved credentials and reports the INBOX count + the list of folders detected (capped at 25). Menu shortcut: Courriels → Configuration → Paramètres (compte IMAP).

### Migration
- `migrations/18.0.3.2.0/post-migrate.py` drops the three legacy m2m tables (`bf_compose_to_partner_rel`, `bf_compose_cc_partner_rel`, `bf_compose_bcc_partner_rel`), the dangling `ir.model.fields` rows for the four dropped fields, and the orphan view `bf_email_management.bf_email_compose_message_wizard_form`. No persistent data — these were all transient wizard fields.

## [18.0.3.1.0] — 2026-05-09

### Changed
- **Calendar reminder popup re-shows on page load** — the OWL `calendarNotification` service replacement now calls `getNextCalendarNotif()` on `start()`, in addition to subscribing to the `calendar.alarm` bus channel. Previously, an alarm that fired while the tab was closed would silently disappear: bus.bus only re-emits when `_notify_next_alarm` is called server-side, never on client connect, so a refresh after a missed alarm dropped it. Now, on every page load, the service polls `/calendar/notify` to surface any pending alarm whose `notify_at > calendar_last_notif_ack`.
- **Snooze button labels shortened + non-breaking spaces** — Odoo's notification toast renders 7+ buttons in a narrow strip and was wrapping French labels mid-word (e.g. `"Demain 8 h"` → `"De\nma\nin\n8\nh"`, `"Détails"` → `"D\nét\nail\ns"`). New labels: `5 min` / `15 min` / `1 h` (with U+00A0 NBSP between the number and unit) / `Demain` / `Autre…` / `Ignorer` / `Ouvrir`. Behavior unchanged — only display strings.

## [18.0.3.0.0] — 2026-05-07

### Added
- **An enriched To / Cc / Bcc composer** — the `mail.compose.message` override adds three distinct Many2many fields (`bf_to_partner_ids`, `bf_cc_partner_ids`, `bf_bcc_partner_ids`) activated by the `bf_email_split_recipients` flag. When the composer is opened from the unified inbox (`bf.email.action_reply`, `action_reply_all`, `action_forward`), those three fields replace the monolithic `partner_ids` list. The three lists are merged into `partner_ids` on send so the standard notification flow is respected, and `email_to`/`email_cc` are injected into `_prepare_mail_values_*` so the outgoing To and Cc headers reflect the separation. Bcc recipients receive the email through `partner_ids` but appear in neither To nor Cc (Gmail style). On any composer opened elsewhere in Odoo, the flag stays `False` and standard behaviour is intact.
- **A "Reply all" button** in the `bf.email` form header for incoming emails. It prefills To with the original sender and Cc with the thread's other recipients (To+Cc), excluding the current user and internal aliases (`mail.bounce.alias`, `mail.catchall.alias`, `mail.default.from`, `bf_email.imap_user`).
- **Unified search in the re-routing wizard** — `bf.email.reroute` now passes the `bf_email_reroute_search=True` context to the `target_reference` field. The `name_search` overrides on `project.task`, `account.move` and `res.partner` detect that flag in order to:
  - accept a bare integer (e.g. `22299`) and resolve to `id = 22299`,
  - accept the invoice/entry format (`INV/2026/00017`) as an exact match on `name`,
  - return enriched labels `#{id} — {display_name}` (and `… <email@…>` for contacts) so the dropdown shows the full name.
- **A "Quick link" field** in the wizard. Accepts an Odoo URL (`https://.../all-tasks/22299`, `/odoo/project/N/22299`), a prefix (`task:22299`, `ticket:42`, `partner:1234`, `invoice:NNN`), a bare integer, or an invoice name. Resolves `target_reference` automatically through onchange.
- **`target_reference` prefill** — when every selected row shares a single `partner_id`, the wizard looks for a single open task (`state in [01_in_progress, 02_changes_requested]`) or a single open helpdesk ticket for that partner, and pre-suggests it.
- **A "Wake-up" column** (optional, hidden by default) in the `bf.email` list — shows `snoozed_until` with the `remaining_days` widget, to visualise when snoozed emails come back.
- **The `_cron_auto_link_orphans` cron** (disabled by default, 6 h interval) — auto-links orphan IMAP rows (`source='imap'`, `res_model=False`) to the contact's single open task or ticket. Conservative: a single exact match, a customer or vendor partner, a window configurable through `bf_email.auto_link_threshold_days` (default 14 days). Nothing is posted to the chatter — it is a soft link, and re-routing stays at the user's discretion.

### Notes
- No migration needed: the new Many2many fields on `mail.compose.message` are transient wizard fields (never persisted). The new parameters are added with `noupdate="1"`.
- The auto-link cron stays `active=False` for a cautious deployment. Enable it manually through Settings → Technical → Scheduled Actions once validated in review.
- The module does not depend on Helpdesk (`helpdesk_mgmt`): the helpdesk branch in the prefill and the auto-link is guarded by `'helpdesk.ticket' in self.env`.

## [18.0.2.4.0] — 2026-05-06

### Fixed
- **IMAP writeback never archived gateway/chatter rows server-side** — when the chatter cron created the `bf.email` row before the IMAP cron saw the UID (a 5-minute race that played out for ~24% of inbound gateway rows), `_ingest_rfc822` skipped backfilling `imap_uid` because it only touched rows whose `source` was already `imap`. Without a UID, `_imap_writeback_archive` filtered those rows out and silently no-op'd. Two changes:
  - `_ingest_rfc822` now backfills `imap_uid`/`imap_folder`/`imap_in_inbox` on any existing row that lacks them, regardless of source.
  - `_imap_writeback_archive` falls back to `IMAP SEARCH HEADER Message-ID` against INBOX when the UID is missing or stale, so gateway/chatter rows still get archived even if they never picked up a UID via the cron path.

### Migration
- `migrations/18.0.2.4.0/post-migrate.py` — replays the IMAP writeback for `is_handled=True AND imap_in_inbox=True` rows from the last 180 days, in 50-row IMAP chunks. Catches up the historical backlog (~2.6k handled rows that never moved server-side).

## [18.0.2.1.0] — 2026-05-05

### Added
- **.eml download** — a "Download .eml" button in the `bf.email` form header, and a "Download as .eml" entry in every chatter message's kebab menu (visible to internal users, on `email`-type messages). For rows with `raw_rfc822` (direct IMAP ingestion), the original RFC 2822 bytes are served as-is — `Received:`, `DKIM-Signature:` and so on are preserved. For chatter/gateway rows, the `.eml` is rebuilt from `mail.message` (From/To/Cc/Subject/Date/Message-ID/In-Reply-To, a multipart text+HTML body, attachments).
- A new `mail.message` inheritance with an `action_download_eml` method delegating to any `bf.email` mirror (looked up by `Message-ID`) before rebuilding.
- Helpers on `bf.email`: `_build_eml_bytes`, `_build_eml_from_mail_message` (class), `_build_eml_from_self`, `_eml_filename`, `_eml_slug`.
- The OWL asset `static/src/js/bf_email_chatter_action.js` registered in the `mail.message/actions` registry (`sequence: 80`).

## [18.0.1.5.1] — 2026-04-28

### Fixed
- **Empty body on IMAP-orphan rows** — `body_html` was a related field on `mail.message.body`, which returned empty for IMAP-direct rows that have no linked `mail.message`. Converted to a stored compute that parses `raw_rfc822` for `source='imap'` rows and reads `mail.message.body` for chatter/gateway rows. Plain-text bodies are wrapped in `<pre>` for chatter-style rendering.
- **Internal Odoo wins on dedup** — the IMAP cron previously created orphan rows even when a `mail.message` with the same Message-ID already existed (because the chatter projection had run earlier and the IMAP UID was new). It now checks `mail.message` proactively and creates the row already linked to the chatter (annotated with IMAP UID for traceability) instead of as an orphan.
- **NUL byte stripping** — PostgreSQL `TEXT` columns reject `0x00` bytes; some clients embed them via inline images or quoted-printable artifacts. Bodies are now scrubbed before storage to prevent `A string literal cannot contain NUL` errors during compute persistence.

### Migration
- `migrations/18.0.1.5.1/post-migrate.py`:
  1. Retroactively promotes IMAP orphans whose Message-ID already exists in `mail.message` (link `mail_message_id`, copy `res_model`/`res_id`, switch `source` to `gateway`/`chatter`).
  2. Backfills `body_html` from `mail.message.body` for chatter/gateway rows (fast SQL path).
  3. Backfills `record_name` for newly-promoted rows.
  4. Recomputes `body_html` for remaining IMAP orphans by parsing `raw_rfc822`.

## [18.0.1.5.0] — 2026-04-28

### Added
- **Direct IMAP ingestion** — new cron `_cron_sync_imap` (5-minute interval) connects via IMAP4_SSL to a configured mailbox, polls `INBOX` and `Sent`, and creates `bf.email` rows with `source='imap'`. Per-folder UID watermarks (`bf_email.imap_last_uid_inbox`, `imap_last_uid_sent`).
- **Re-routing wizard** (`bf.email.reroute`) — single-record button on every IMAP-orphan row, plus list-view bulk server action. Posts the email to any `mail.thread` model (project task, helpdesk ticket, contact, lead, calendar event, invoice, sale order, etc.) via `record.message_post(...)`, preserving Message-ID, original date, author, and attachments.
- **Archives backfill wizard** (`bf.email.imap.backfill`) — one-shot scan of any IMAP folder (e.g. `Archives/2025`) with optional `SINCE`/`BEFORE` date filters. Idempotent — UNIQUE Message-ID constraint plus existence checks prevent duplicates on re-runs.
- **RFC 2822 thread tracking** — new `thread_root_id` field, indexed, computed from the `References` header (or `In-Reply-To` / `mail.message.parent_id` chain). Smart button "Conversation" on the form view filters `bf.email` by thread root.
- **Auto-replied** — when an outbound row is created with `in_reply_to` matching an inbound row's Message-ID, the inbound is flipped to `replied` automatically.
- **New fields on `bf.email`**: `imap_uid`, `imap_folder`, `raw_rfc822` (Binary attachment), `thread_root_id`, `thread_count` (compute).
- **`source` selection** extended with `imap`.
- **`in_reply_to`** is now indexed.
- **List view enhancements**: warning decoration on rows without a linked record, inline "Import to chatter" button, badges for `imap` source.
- **Search filters**: `À répondre`, `Sans réponse > 7 jours`, `Dernières 24h`, `Dernières 48h`, `Sans dossier (à router)`, `Avec dossier`, `IMAP orphelin`.
- **Group-by-thread** in search view.
- **`models/bf_email_imap.py`** — reusable RFC 2822 helpers (IMAP4_SSL connection, UID search, body extraction, attachment parsing, thread header parsing, NUL-byte scrubbing).

### Changed
- **Default action context** — `bf_email_action` (action 1785) no longer applies `search_default_filter_new=1`. Default view is now the unified inbox sorted by date desc, including read and replied (excludes archived only).
- **`_should_sync(msg)` extended** — no longer just dedup; now actively promotes existing IMAP-orphan rows when a chatter `mail.message` with the same Message-ID arrives, instead of skipping or creating a duplicate.

### Migration
- `migrations/18.0.1.5.0/post-migrate.py` — recursive CTE backfill of `thread_root_id` for existing rows by walking `mail.message.parent_id` chains. Seeds `thread_root_id` from `in_reply_to` or `message_id_header` for rows without a linked `mail.message`.

### Configuration (`ir.config_parameter`)
- `bf_email.imap_host`, `bf_email.imap_port` (default `993`), `bf_email.imap_user`, `bf_email.imap_password` — IMAP server credentials. Empty by default; cron skips silently when unset.
- `bf_email.imap_batch_size` (default `100`) — UIDs fetched per cron tick.
- `bf_email.imap_last_uid_inbox`, `bf_email.imap_last_uid_sent` — per-folder UID watermarks (managed automatically).

### Notes
- Container restart required after the upgrade — Odoo's registry signaling reloads model definitions but does NOT reload Python bytecode for already-running workers.
- Re-routing preserves the original Message-ID, so subsequent gateway projections of the same email won't duplicate the row (UNIQUE constraint enforces this).

## [18.0.1.4.1] — 2026-04-27

### Fixed
- **`_compute_category` AttributeError on tenants without `sale_team`/`purchase`** — `customer_rank`/`supplier_rank` are not always present on `res.partner`. Replaced direct attribute access with `getattr(partner, 'customer_rank', 0)`.
- **FK violation on deleted partners** — `mail.message.author_id` is a raw int FK that Odoo doesn't auto-null when a partner is deleted. Added `partner.exists()` check in `_prepare_email_vals` to prevent `bf_email_partner_id_fkey` errors.

### Migration
- `migrations/18.0.1.4.1/post-migrate.py` re-runs the 1.4.0 backfill so rows that failed under the earlier hardening get a second pass.

## [18.0.1.4.0] — 2026-04-27

### Fixed
- **Watermark uses `create_date`, not `mail.message.date`** — the previous filter `("date", ">", last_sync)` advanced past back-dated imports (manual scripts, forwarded threads with original `Date:` headers, cross-tenant imports), permanently hiding them. Caught when an inbound reply imported retroactively never appeared in the module. Now uses insertion time (`create_date`).

### Migration
- `migrations/18.0.1.4.0/post-migrate.py` — backfills missing rows by sweeping `mail.message` records that were skipped by the buggy watermark.

## [18.0.1.3.x and earlier]

Initial chatter projection (`mail.message` → `bf.email`), enrichment fields, OWL dashboard, scheduled-drafts cross-record list, security groups, multi-company isolation. See git history for details.
