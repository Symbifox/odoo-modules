# Email Management for Odoo 18

A centralized email management module for Odoo 18 that provides a single, deduplicated inbox combining **direct IMAP ingestion** with **chatter projection** from `mail.message`. Includes a two-pane IMAP folder browser (Apple Mail / Thunderbird layout), UI re-routing of orphan IMAP emails into any Odoo record's chatter, bulk per-row target inference, RFC 2822 thread tracking, and an interactive OWL dashboard.

## Features

### Unified Inbox (1.5+)
- **Two ingestion sources, one row per Message-ID**:
  - **IMAP direct** — polls `INBOX` and `Sent` every 5 minutes via IMAP4_SSL, stores raw RFC 2822 for later re-use.
  - **Chatter / mail gateway** — projects `mail.message` rows that originated from Odoo chatter or were routed by the mail gateway.
- **Deduplication by Message-ID** — `UNIQUE(message_id_header, company_id, user_id)` constraint (per-owner since the 4.0 per-user pivot) plus active promotion: when a chatter `mail.message` arrives for an IMAP-orphan row, the row is upgraded in place (`source` switches from `imap` to `gateway`/`chatter`, `res_model`/`res_id` populated). Internal Odoo always wins.
- **Re-routing wizard** — single button on every IMAP-orphan row opens a wizard that posts the email to any model with `mail.thread` (project task, helpdesk ticket, contact, lead, calendar event, invoice, sale order, etc.). Preserves the original Message-ID and date so the RFC 2822 thread stays intact. Bulk action available from the list view.
- **Archives backfill wizard** — one-shot scan of any IMAP folder (e.g. `Archives/2025`) with optional date filters. Idempotent — re-running it never creates duplicates.

### Email Enrichment
- **Auto-categorization** — Client / Internal / Vendor / Notification / Marketing, computed from `res.partner` rank fields and sender pattern matching. Defensive against tenants without `sale_team`/`purchase` modules.
- **Routing rules (2.0+, Outlook-shaped since 9.11)** — a `bf.email.rule` is *a list of conditions* (all of them, or any of them) *minus a list of exceptions*, then actions. Twenty-one matchable attributes: every address field on its own, subject, body preview, a named RFC 2822 header (folded continuation lines included), attachment count, direction, category, priority, and the module's own computed signals — `is_cc_to_me` means "in Cc **and not** in To", which is what makes "put everything I'm only cc'd on out of the box" a single rule. Two escape hatches (`partner_field`, `odoo_domain`) are the only paths that reach `safe_eval`; every other operator is a plain comparison over a length-capped haystack.
  - **Actions**: category, priority, contact, mark read/unread, move to an IMAP folder (`{YYYY}`/`{MM}` expanded), snooze, out of the inbox, hand the row to a colleague, forward.
  - **Ordering**: `sequence, id`; the first rule to claim a target wins, `stop_processing` cuts the walk. A rule with **no** condition never fires — the other reading turns a half-written rule into a mailbox-wide action.
  - **Scope**: personal by default; a rule with no owner applies to every user of its company, is readable by all and writable only by `base.group_system`.
  - **Quick create**: « Règles courantes » offers twelve ready-made recipes and greys out the ones already installed. Same catalogue as the per-user seeding, so improving a recipe improves both.
  - **Test before you trust**: « Essayer » lists what a rule would catch without touching a single message.
  - **Rules fire on arrival, so backfilling is explicit (10.1+)**: « Appliquer cette règle maintenant » runs *that one rule* over exactly the messages « Essayer » just listed — mail already out of the box included, without which a rule that only files or reclassifies could never be applied after the fact. It acts as the rule's **owner** (the admin read-all rule grants no write), and never forwards. « Rejouer toutes les règles » remains the whole-rule-set pass over the open inbox; « Appliquer mes règles » is the same thing on a hand-picked selection in the list. The « Règles courantes » picker offers the backfill on the way in.
  - **A rule that would do nothing says so**: no action at all is flagged on the form and greyed in the list, the mirror of « a rule with no condition never fires ». A `set_folder` the owner's account cannot honour (no `writeback_archive`) names that account instead of only whispering to the log.
  - **Destination folders are created (10.1+)**: `set_folder` names an IMAP folder in a text field. A refused `COPY` was correctly guarded — the message is never destroyed — but the row was already marked handled, so Odoo announced a filing that had not happened. The folder is now created and **subscribed** (most servers hide an unsubscribed folder) and the `COPY` retried once. The recovery sweep re-files where the *rules* asked rather than defaulting every stray to the archive.
- **Automatic forwarding (9.11)** — internal or external, from *your* address (never spoofing the original sender, which would fail SPF/DKIM), original sender in Reply-To. Every guard is answered before a `mail.mail` exists: `Auto-Submitted` messages are never relayed, a message already stamped by this instance breaks the loop, a hop ceiling and a per-rule daily cap bound runaway, your own addresses are never a destination, and an out-of-organisation recipient needs a box only an administrator can tick (`bf_email.internal_domains` says which domains count as inside). Every send **and every refusal, with its reason**, lands in `bf.email.auto.log`, pruned after `bf_email.forward_log_retention_days` (180).
- **Direction badges** — inbound (`←`) vs outbound (`→`), inferred from author membership and IMAP folder.

### Connecting a mailbox (11.41+)

- **Two fields, then it is connected.** Type the address; the server, the port
  and the way in are discovered. A seven-route cascade, stopping at the first
  answer: the domain's own `autoconfig` file, `.well-known`, the Thunderbird
  ISP database, an `_imaps._tcp` SRV record, **the MX record and then the ISP
  database on the MX's own domain**, a provider fingerprint table, and finally
  a probe of `imap.<domain>` / `mail.<domain>` that is only trusted when a real
  IMAP greeting comes back. Measured on 53 real domains: 49 resolved, 0.43 s
  median.
  - The MX route is the one that decides. A business domain hosted by a large
    provider publishes no `autoconfig`, no `.well-known` and no SRV, and is not
    in the ISP database under its own name: only its MX names the provider. It
    carries 42 points of coverage on its own.
  - `.well-known` returned nothing at all on those 53 domains, and the
    `imap.`/`mail.` guess was wrong roughly half the time, which is why the
    probe requires a greeting rather than a DNS record.
- **The way in is decided by the provider, never by what the server
  announces.** Microsoft's IMAP server advertises `AUTH=PLAIN` and then answers
  `Basic authentication is disabled.` to every attempt. An assistant that read
  the CAPABILITY would promise a connection that cannot happen, so the mode
  comes from the recognised provider: OAuth 2.0 where no password is accepted,
  an app password where one is required (with the link to create it), an
  ordinary password elsewhere.
- **OAuth 2.0 per person, not per company.** Odoo's own Gmail and Outlook
  bridges keep their tokens on the mail server record, behind
  `base.group_system`; this module keeps them on the account, under the same
  record rule as the password they replace, so the person who owns the mailbox
  is the one who links it. Register the application once per deployment in
  Settings (the redirect URL to declare is shown there).
- **The defaults are a safety decision.** A new account is created with
  server-side archiving **off** and its watermark seeded to the last seven
  days, so connecting a mailbox never rearranges it and the first pass does not
  replay years of history before reaching today's mail. Importing the backlog
  stays a separate, dated gesture.
- **Nothing is written until the connection works.** The IMAP session is opened
  first; on refusal the wizard explains what the server actually said and
  creates nothing. The outgoing server is created with its sender filter
  written by the code, pinned to the account's own address, and it holds no
  copy of the secret: both authentication modes borrow it from the account at
  send time.
- **Only public mail servers.** The typed host must resolve to a public
  address; a private, loopback or link-local address is refused, so the wizard
  cannot be turned into a probe of the network the server sits on. A deployment
  whose mail server really is internal opens it with
  `bf_email.autoriser_hotes_internes`.

### Out-of-office responder (11.0+)
- **RFC 3834 by the letter, because a responder that answers once too often loops with the one facing it.** Never to a message carrying `Auto-Submitted`, never to a list (`List-*`, `Precedence: list/junk/bulk`), never to a null return path or a service local-part, never unless a valid address of yours appears explicitly in `To` or `Cc`, and **one reply per sender** over a sliding window (seven days by default, as §4.3 recommends). The reply carries `Auto-Submitted: auto-replied`, `In-Reply-To`, `References` and no attachment.
- **The message depends on who writes.** Each period holds a list of messages with the routing engine's own conditions, so "clients" and "this contact in particular" are expressible, not just internal versus external. A period may also **hand the record to a stand-in** and **decline the invitations** that fall inside it — the event is never modified, only your own attendee answer.
- **Detected from the calendar, when you ask for it (11.35+).** A per-user setting turns a calendar event whose title says holiday, leave or out-of-office into a period for its duration, copied from a default message. It reads the event's **organiser or its attendees**, because on a calendar kept by a synchronisation the organiser is the superuser, not the person who is away; a **declined** invitation arms nothing; an **occurrence of a recurrence** arms nothing, since an annual holiday would otherwise arm a responder every year for centuries; and a duration ceiling (`bf_email.absence_calendar_max_days`, 90 days) bounds a title that lands on a year-long event.
- **No text, no answer.** Without a message of your own and without one lent by another module (`_absence_seed` is the hook), nothing arms: an empty template sent to a client costs more than a silence.
- **Four-state workflow (2.0+)** — `status` = New → Read → Replied (orthogonal to handled). `is_handled` = the Inbox-Zero "out of inbox" boolean. Archiving sets `is_handled=True` only — the read/replied status is preserved. The legacy `archived` value in `status` is kept as a tombstone for historical rows.
  - **new** — nobody has seen it yet.
  - **read** — the user (or chatter) opened it. Auto-flips on bf.email form open AND when the underlying mail.message is read in any chatter (via `mail.notification` override).
  - **replied** — an outbound message with matching `In-Reply-To` was sent.
  - **handled** — `is_handled=True`. Removed from the Inbox view, but `status` (and history) preserved.
- **Heuristic signals (2.0+)** — 8 stored booleans/floats per row, evidence-based. See §Research. `is_late_night` is computed in the **row owner's** timezone since 11.30, not the server's.
- **Response time** — automatically computed delta between an inbound row and the first outbound reply matching its Message-ID.

### RFC 2822 Thread Tracking
- **`thread_root_id`** — root Message-ID of the conversation, resolved from the `References` header (or `In-Reply-To` / parent chain). Indexed for fast grouping.
- **Conversation smart button** — opens the full thread filtered by `thread_root_id` directly from any row.
- **Group-by-thread** in the search view.
- **A thread never anchors on the mailbox (11.8+)** — `bf.email` inherits `mail.thread`, so the gateway *can* file a message on an inbox row, and it used to: reply to a row the gateway has not routed yet (the IMAP cron creates it minutes earlier) and the outgoing Message-ID reads `openerp-<id>-bf.email`. The correspondent replies to that header and the whole conversation leaves the record — permanently, since every later reply cites the same header. Two defences: `_composer_target` resolves the thread's record from `In-Reply-To`, the `References` chain read nearest-first, the root, then a filed sibling of the same thread, before ever falling back to the row itself; and `message_route` rewrites any route aimed at a `bf.email` row onto the record that row is filed under, which is what recovers threads that already went astray. Everything *inferred* is verified (filing model, live record, write access); an explicit link is returned untouched.

### Smart Actions
- **Reply / Forward — always available (2.0+)**. Single dispatcher with 4 branches:
  | direction | res_model | composer target               |
  |-----------|-----------|-------------------------------|
  | in        | yes       | source record (chatter)       |
  | in        | no        | own res.partner (orphan IMAP) |
  | out       | yes       | source record (chatter)       |
  | out       | no        | own res.partner (orphan IMAP) |
  Forward attaches original RFC 2822 attachments for orphan rows.
- **Attachments tab (11.22+)** — the tab shows the attachments of the linked `mail.message` for chattered rows, and the materialized parts for orphan IMAP rows. Until they are materialized, a notice lists what the raw RFC 2822 actually holds — name, MIME type and size — and an **Extract attachments** button turns those parts into `ir.attachment` records on demand. (Before 11.36.2 the notice and its button never showed in the web client: the form is read with `bin_size=True`, which turns `raw_rfc822` into its size, and the listing now re-reads the raw message without it.) Opening a message never writes any: that is the same rule the mobile API already follows when it enumerates MIME parts without touching the attachment table. Extracted parts are tagged `bf.email:part`, so a downloaded `.eml` or a file posted in the record's own chatter — both bound to the same record — is never mistaken for an attachment of the email; a second click, or a forward after extraction, reuses what is already there instead of stacking copies.
- **Snooze (2.0+)** — defer rows out of inbox until a chosen datetime. The IMAP mirror cron flips them back automatically.
- **Bilateral IMAP archive (2.0+, opt-in)** — set `writeback_archive=True` on the account and Archive in the UI also `UID COPY` + `EXPUNGE` from the IMAP INBOX.
- **Auto mark-as-read** — opening an email in the form automatically transitions the row. Reading the underlying `mail.message` in any chatter also flips status (via `mail.notification` override).
- **Auto mark-as-replied** — when an outbound row is created with `in_reply_to` matching an inbound row's Message-ID, the inbound is flipped to `replied` automatically (no manual click).
- **Bulk actions** — Mark read, Mark replied, Traiter, Remettre en boîte, Reporter, Re-router — all available as server actions on the list view.
- **Chatter buttons (6.0+)** — « Traité », « Reporter » and « Remettre en boîte » directly on each chatter message (hover/kebab actions, `mail.message/actions` registry, next to « Télécharger en .eml »). Resolve the *current user's* `bf.email` mirror by Message-ID; if none exists yet and the message is projectable, it is ingested on the spot then acted on — no round-trip to the Email app.
- **Reply All from the chatter (11.24+; in the bridge `bf_email_management_cc_bcc` since 11.78.0)** — the chatter's « ... » menu offered a plain *Reply*, which addresses the original sender and nobody else; answering a four-person thread meant retyping three addresses or leaving Odoo. **Répondre à tous** puts the sender in *To* and the rest of the thread in *Cc*, reusing the same quoted body, subject de-duplication and signature handling as the single reply. It appears on email messages only, never on an internal note or a system notification.
  - **Odoo does not keep a received email's `To:` and `Cc:` headers.** `_message_route_process` persists only the `partner_ids` it managed to resolve, and it drops the instance's own addresses, so a mail sent to the catchall alone lands with an empty recipient list. Three sources are therefore **added together**, never elected: the `bf.email` mirror (which keeps the headers verbatim), `mail.message.email_to` / `email_cc` when `mail_tracking` is installed, and `partner_ids` / `recipient_cc_ids`. Duplicates are removed per partner afterwards, which is what makes the union safe. Where none of the three knows the other participants, the button degrades to *reply to the sender* rather than inventing recipients.
  - **Addresses that route back into this Odoo are excluded** — the catchall, the bounce alias, the default From and every `mail.alias` — because Cc'ing the gateway makes the reply come back in and re-post itself in the chatter it came from. Your own addresses, including your IMAP accounts' logins and aliases, are excluded too.
  - When the computation finds nobody, the action says so instead of opening an empty composer: a composer with no recipient posts a message that notifies no one, and nothing on screen says it did.
- **List reading pane (6.1+)** — optional Gmail/Outlook-style preview pane on the `bf.email` list view (`js_class="bf_email_preview_list"`). Position **right or bottom** (Outlook-style two-button control, persisted in localStorage), **drag-to-resize splitter** (25–75 %, size persisted per orientation), header + action buttons scroll away with the body (content-sized sandboxed iframe, `ResizeObserver` for late images). Row click loads the sanitized email (`body_html_display`), marks it read, and highlights the active row; **auto-advance** to the next email after Traité/Reporter; hotkeys `J`/`K`/`E`/`Escape`; clickable attachment badges (`get_preview_attachments`); Répondre / Transférer / Reporter / .eml / Ouvrir buttons. Pane off (default): the list is 100 % stock.
- **Per-recipient fan-out (6.0+)** — the chatter/gateway projection cron creates one `bf.email` row per involved internal user (author + notified recipients, `direction` relative to each owner), so every user's unified inbox carries the Odoo-internal traffic that concerns them. Service accounts are excluded via ICP `bf_email.route_exclude_user_ids`; messages with no internal user fall back to the cron user.
- **« Nouveau ▾ » — create a record from the email (5.3+; chatter import 5.5+)**. Header dropdown (OWL widget `bf_email_new_record_dropdown`) creates a **Tâche** (`project.task`), **Piste** (`crm.lead`), **Ticket** (`helpdesk.ticket`), **Dépense** (`hr.expense`), **Facture fournisseur** or **Facture client** (`account.move`) from the email. The record is created immediately and **the email itself is imported into its chatter** — rendered body + original attachments + the full reconstructed `.eml`, exactly like *Lier à un dossier* — instead of dumping the body into a `description` / `narration` text field. The source `bf.email` row is then filed under the new record and marked handled (`is_handled=True`). If a server-side create fails (e.g. a required field, or no employee for an expense), it falls back to the legacy pre-filled blank form so the button is never dead. The Piste / Ticket / Dépense items appear only when `crm` / `helpdesk_mgmt` / `hr_expense` are installed (`has_crm` / `has_helpdesk` / `has_expense`) — no hard manifest dependency. The attachments carried into the chatter are governed by `bf_email.import_attach_originals` / `bf_email.import_attach_eml` (both default on; the `.eml` already re-contains the originals, so storage-sensitive tenants can keep just one).

### Full-text search and search operators (11.34+)

`body_preview` is a `Char(300)`, and until 11.34 it was the only body field the
four search surfaces read (the OWL inbox, the list view, the command palette and
the phone) **and the rule engine**. Measured on a real mailbox: **11.2 % of the
received text was indexed**, and 92.5 % of bodies ran past the cut — a rule
written on a word from the second paragraph never fired, silently.

- **`body_text`** stores the whole body as plain text, with a `trigram` index
  where the `pg_trgm` extension exists (Odoo skips the index otherwise and search
  stays correct, only slower). ⚠️ An `ilike` on `body_html` would match style
  attributes, tracking URLs and base64 images: the text is extracted **once, on
  write**, not traversed on every search.
- **An operator grammar**: `de:` `from:`, `à:` `to:`, `cc:`, `objet:`, `corps:`,
  `fiche:`, `boite:`, `cat:`, `pj:oui|non`, `avant:` `après:` (YYYY-MM-DD),
  `contact:` (`#42`, a name or an address), `est:` (twelve states,
  plus `avis` for automatic sends) and quoted phrases. Terms narrow (AND); a bare word
  searches subject, sender, recipients and body (OR). ⚠️ An unknown key falls
  back to an ordinary word rather than rejecting the line — an email subject
  carries a colon far more often than a user means an operator.
- The **rule engine** reads `body_text` too, so "Body of the message" finally
  means the body.

### Muting a thread (11.34+)

A routing rule takes a **sender** out of the inbox; it cannot take out a
**thread**, and that is the difference between following a service and following
one conversation of it. Measured on a real mailbox: **164 threads carry three or
more received messages with no reply ever sent**, 618 rows.

`bf.email.thread.mute` holds the muted roots per user, and the flag lives on the
**row** (`is_muted`) because the two other transcriptions of the inbox domain —
the phone's SQL filter and the systray badge's JavaScript — cannot query a mute
table. A message joining a muted thread is born muted, so the mute holds past the
next message. Nothing is deleted and nothing is marked read.

### Follow-ups on our own sends (11.34+)

"To reply" and "No answer > 7 days" both look at **incoming** mail. The
**Relance à faire** folder looks the other way: threads whose last message is
ours and that have had no answer since, between a floor and a ceiling in days.
Set by a cron, because "the last message of a thread" is not something an ORM
domain can express, and a computed field depending on all its siblings would
recompute on every arrival.

**Ways out (11.52+).** **No follow-up** (preview ribbon, selection bar),
**Handled** and the trash set `awaiting_dismissed` on our last message of the
thread, and the cron honours it; **Back to inbox** clears it. The action counts,
not the state: a message born handled (below) can still be followed up. A
message sent into a thread that is already handled is **born handled** when
nothing earlier in that thread is still in the owner's inbox, so a thank-you
does not bring a filed thread back; a received reply always does.

### Unsubscribe, read from the headers (11.34+)

`List-Unsubscribe` (RFC 2369) and one-click `List-Unsubscribe-Post` (RFC 8058)
are parsed into `unsubscribe_url`, `unsubscribe_mailto` and
`unsubscribe_one_click`, surfaced as a banner in the preview and as a
**subscriptions panel** listing senders by volume.

⚠️ Two honest limits, stated in the panel itself. The POST goes out from the
server to a URL **the sender wrote**, so it runs through the same anti-SSRF guard
as push endpoints (public addresses only); and a subscriptions panel does not
clean an inbox whose bulk mail is already filed by rules — what remains is
transactional machine mail, which carries no such header at all.

**Headers on every row that has a reachable copy (11.60.4).** Until then only
IMAP-ingested rows had `raw_headers`, so the banner, the bulk signal and the
sender's time zone stayed silent on mail that came through the Odoo gateway or
was born in a chatter. The IMAP mirror now writes the headers whenever it meets
an existing row without them, the gateway projection reads them from the
original Odoo keeps (only the first `original_email.eml`, posted by the gateway
itself, and only when every active incoming server keeps originals), and a
backfill (`_bf_rattraper_entetes`, read-only on the server) plus a nightly cron
catch up the existing rows. Header conditions in rules still ignore chatter and
gateway rows, on purpose.

### Small gestures (11.34+)

- `z` undoes the last action (handled, snoozed, muted, trashed). ⚠️ Re-routing is
  deliberately **not** undoable: it moved a message into another record's chatter
  and left a note there; half a promise is worse than none.
- `?` opens the shortcut grid, which until now lived only in button tooltips.
- `Maj+U` marks the open folder read. Marking read is not handling, and the two
  axes have always been separate here.
- A **trash** action, refused on a row filed against a record: the message
  belongs to its record, and "Re-route…" is how it leaves.
- A **forgotten-attachment reminder** in the composer, a **rule created from the
  open email**, **contact linking**, **send and file**, and a **clean-up
  assistant** that counts before it acts.

### Conversation reading, as an option (11.34+)

The phone has folded threads from the start; the desktop showed one row per
message. 11.34 adds the same fold on the desktop, **as an option**, on the same
`thread_root_id` key.

⚠️ And the measurement says not to expect a miracle: on a real mailbox, folding
removes **4.3 %** of the rows (1 528 rows in 1 462 threads), because 11 157 of
12 746 threads hold a single message. It is a reading comfort for the few active
threads, not a volume win — which is why it is not the default.

### Gen assistance (11.34+, off by default)

Two gestures in the preview: **summarise the thread** and **suggest a reply**.

⚠️ Three rules govern them. The text is rendered on screen and **never written to
the row** — storing it would put it into search, backups, the retention calendar
and the destruction register, for a value that does not outlive the reading. The
instance switch is **off** until somebody turns it on, because mail carries
clients' personal information and sending it to a model is a disclosure to a
third party. And the bridge module is **not** a manifest dependency: without it
the buttons are not offered and everything else works.

**🪄 Send to Gen (11.51+)** is a different door, and the switch above does not
govern it. From the preview ribbon or the selection bar (at most 10 messages),
each message gets its own Gen conversation, linked to it, and the "Brief me"
prompt runs as a background turn; you stay in the inbox and a notification
offers **Open**. It shortens a path the Gen panel already opens, so it is
offered whenever `bf_claude_chat` 18.0.1.33.0 or later is installed and open to
the user (probed through `_send_to_gen_max`) and the bridge is present (the
route's own test, since 11.54.1), and hidden otherwise.

### Folder rail (11.55+)

The chevron in the "Folders" header, or the `[` key, folds the folder pane into a
48 px rail: Compose, Sync, and one icon per top-level folder with its unread pill.
The three drop targets (Handled, Inbox, Snoozed) still accept a dragged row;
sub-folders, per-account boxes and categories need the pane reopened. Each screen
keeps its own choice (full page, systray panel, IMAP browser) in the
`bf_email_folders_rail_v1` key of `localStorage`, apart from the display
preferences so that no screen overwrites another's choice, and the systray panel
starts folded when it is narrower than
900 px until you choose. The IMAP browser gets the same toggle; its rail keeps
only the toggle and the open folder, since IMAP folders have no icon of their
own. The native keys (`!`, `[`, `/`, `?`) belong to the last
mail screen mounted, so a panel opened over the full page does not act twice.

### Spam and phishing reports (11.55+)

A **Spam** button (preview ribbon, selection bar, list action, `!` key) opens a
small window. It is refused on a message filed against a record (like the trash)
and on our own sends:

- the message goes to the **server's own junk folder** — the one flagged `\Junk`
  (RFC 6154), else a known name (Junk, Spam, Indésirables, Pourriels). A folder
  is never created: on a server that files spam elsewhere (`[Gmail]/Spam`), a
  hard-coded "Junk" would only add a folder nobody reads. Without one, the row
  leaves the inbox and the server is left as it is. `z` undoes it;
- **block the sender**: a personal rule on the sender's real address (never the
  display name) whose destination is the `{JUNK}` folder token, resolved per
  account. On accounts with *Archive write-back* enabled, the message is moved to
  that account's own junk folder; an account without a known junk folder gets no
  rule;
- **phishing**: when `bf_security_awareness` is installed, a report is filed
  there with the original `.eml` (clawback, ticket, drill recognition), with no
  manifest dependency;
- **complaints**, one per message, when the company enables them (Settings,
  email management, inbox block, *Spam complaints*): authorities
  are a list (`bf.email.report.authority`), shipped with Canada's Spam Reporting
  Centre (email, CASL complaint), the US FTC (web form: the window shows the link
  and the text to paste, since the FTC retired its forwarding address) and the
  APWG (email, phishing: offered with the *Phishing* choice, which needs
  `bf_security_awareness`). An email complaint is prepared as a **draft** on a task
  of the chosen project, the original message attached; nothing leaves before
  *Send now*. The section 6(2) grounds of the CASL text are established from the
  message: no contact-information ground when a phone number or postal address
  appears, no unsubscribe ground when a `List-Unsubscribe` header or unsubscribe
  wording is present. The consent ground (section 6(1)) is stated in the
  complainant's name, and a look-alike domain ground is added when the subject
  advertises a domain name: both are for the complainant to confirm in the draft
  before sending.

### Old mail held for a decision (11.55+)

On the automatic paths only (live INBOX/Sent sync and the reconciliation cron), a
Message-ID never seen whose `Date` header is older than
`bf_email.ingest_max_age_days` (30 by default, `0` turns the guard off) is
**held** in `bf.email.held` instead of entering the inbox. This is what an import
dated today, a restore or a drag from another client would otherwise pour into the
inbox. Nothing is touched on the server. A grouped notice per batch (account and
folder, never subjects or senders) and a **To decide** folder offer:

- *Add to the inbox*: ingested in the background by batches of 200, with no
  arrival notice; rules classify (category, priority) but nothing is forwarded,
  answered, handled, snoozed, reassigned or moved on the server, and old
  calendar invitations are not replayed;
- *Ignore*: remembered, never asked again for those Message-IDs.

A catch-up you start yourself (catch-up assistant, reconciliation run with
`days`, IMAP browser) is not held: it is already a decision. A message without a
readable `Date` header is never held.

### A web inbox that does not wait (11.56+)

- The folder list and the first page load in parallel; the Gen buttons no longer
  hold up the first paint.
- The tab keeps, in memory and per user, the last folder tree and the last page of
  each folder: reopening the inbox or the systray panel shows them at once, then
  refreshes them through the ORM. Nothing reaches the disk, a search is never
  cached, and message bodies are never cached (opening one marks it read).
- **Handled** (`e`) removes the row at once and lets the next key through; the
  move to the server's archive folder follows within seconds through
  `ir_cron_bf_email_writeback_pending`, which locks its rows first so an undo
  arriving mid-move is replayed correctly. If the account cannot be reached, the
  rows come back to the inbox with a notice. Only rows the move would touch are
  deferred; every other caller of `action_archive` keeps the synchronous move.
- One folder refresh per gesture instead of two, and the category counters are
  two grouped queries instead of two counts per category.

### Contact email history (11.57+)
- **One definition of "this contact's emails"** (`bf.email._contact_domain`): the contact is the row's `partner_id`, **or** its exact address appears in From, To or Cc. A company also counts the people filed under it (`child_of`), except the current user's own contact; the user's own addresses (`_get_self_addresses`) never match, otherwise the user's own company would bring back the whole mailbox.
- **`bf.email.participant`** — one row per address and role (`from` / `to` / `cc`), normalised by `email_normalize_all`, indexed. Derived data: rewritten in SQL on every `create` and on any `write` touching `email_from` / `email_to` / `email_cc`, back-filled by the 18.0.11.57.0 migration. A table rather than `ilike`: `ilike` scans the whole mailbox on every form open, several times for a company, and it lies (`a@x.com` matches `data@x.com`).
- **"Courriels" button on the contact form** — counts with that definition, sits first in the button row (view `priority` 1, so it no longer falls into Odoo 18's "More" menu), and opens the inbox **panel over the form**, filtered on the contact across every folder (`Tous les courriels`). The filter shows as a removable chip; the panel title names the contact. Without `bf_email_systray`, or in "page" mode, the full-page inbox opens instead, filtered the same way.
- **Search operator `contact:`** — `contact:#42` targets one contact, `contact:Name` or `contact:address` resolves up to 20 contacts by name or email. No match means no emails, never a fallback to plain text search. "Mark all as read" follows the same search line.
- **Automatic sends (11.59+)** — what Odoo sends on its own (a secure-transfer link, a booking poll, a signature request, a calendar invitation, a report) is captured in `mail.mail._postprocess_sent_message`, just before Odoo deletes the mail and its recipients with it, as one `bf.email` row per message and per owner with its own direction, `notice`. Everything that tests `direction == "out"` (Sent, follow-ups, dashboard, reply times) or `"in"` (Unread, To reply) leaves it out on its own; it is born read and handled, rules do not run on it, and the phone's lists and threads never return it (the app only knows `in` and `out`). Owner: the internal user who triggered it (the message's creator, `create_uid`, before the mail's); sent by a service account, a visitor or a cron running as the superuser, the responsible user of the source record; otherwise `bf_email.avis_repli_user_id`, by default the main administrator (`base.user_admin`). The email-admin group is deliberately NOT the fallback: it grants read access to every mailbox. Service accounts: `bf_email.route_exclude_user_ids`, `bf_email.avis_exclude_user_ids` and the Gen user (read from a parameter that an unpublished bridge sets). Never a notice: a discussion (subtype Discussions, even posted as `notification`), an account email (`res.users`, portal invitations: password and sign-up links), a record-less send triggered by a visitor (one-time codes), a mass mailing, a mail stamped `X-BF-Sans-Suivi` (the internal "leave no trace" header of the signup modules), a send that only reaches colleagues. Notices stay out of Handled too, and out of the phone's threads. A notice never keeps a body Odoo itself does not keep: a mail Odoo deletes with its message after sending (`auto_delete`, not a notification: signature invitations, surveys, bare module sends) leaves only its envelope (`bf_avis_sans_corps`), so the link it carried is not kept; so does a visitor-triggered notice that lands on the fallback account. So does a notification with an empty message body whose mail Odoo deletes (a tracking-only notification on a record), whose rendered buttons would carry an access link. The fallback account must be a system administrator, otherwise `base.user_admin` is used. A notification Odoo splits into several mails (per language, per batch) makes a single notice with all its recipients. Never twice: no row if a copy of the message already exists for that user, and a copy that arrives later replaces the notice. A notice keeps the Message-ID as its thread root but NOT in `message_id_header`, whose uniqueness would otherwise turn away the real IMAP copy of the same mail. The 18.0.11.59.0 migration back-fills the past only where a recipient is still on record. Search: `est:avis`.
- The panel bypasses the per-tab page cache while a contact filter is on: the cache key is the folder only, and a contact's page would otherwise pass for the whole folder.

### Filed emails keep their chat bubble (11.58+)
Filing an email into a record (« Lier à un dossier », the phone) posts it as an **internal note**: it notifies no follower and stays off the portal. Odoo, however, only draws the blue / green bubble for messages that are *not* notes, so filed emails looked like hand-typed notes. `bf_email_chatter_bubble.js` patches `Message.bubbleColor`: an email-type message (`message_type` containing `email`) that is a note gets blue (someone else) or green (self), a mention's orange still winning. Display only: the subtype stays `mail.mt_note`, no data is rewritten. The SCSS restores the body padding a non-note message has.

### Interactive Dashboard (OWL)
- Date range filters: 7d / 30d / 90d / year / all / custom — **all charts including daily volume now respect the selection** (preset "Tout" derives the range from the actual data).
- **"À faire maintenant" (11.87+)** — six cards that ignore the period: Boîte, À répondre (with the age of the oldest), Clients en attente, Relances, Invitations, Sans dossier. Each opens the OWL inbox on the matching folder (`params.folder`), and each counts exactly what that folder lists: one domain, `_inbox_folder_domain(folder)`, feeds both.
- **"À répondre" means awaiting my reply (11.87+)** — a mail from someone I have already written to (address found in the To/Cc of my own outgoing mail), addressed to me rather than copied, that is the last message of its thread and still in the inbox, and is neither bulk, notification, marketing, monitoring, invitation nor `Auto-Submitted: auto-…`. Only my own reply, the same sender writing again, or someone from outside closes the wait (11.88.1); a colleague's reply on the thread does not. One SQL query, candidates first (`_bf_attend_ma_reponse_ids`), kept one minute per user. The "known correspondent" test is what separates people from automated senders that carry no category. *Clients en attente* narrows it to partners with an active project or open opportunity (`_bf_partenaires_actifs`, commercial partner level).
- **Follow-ups need an outside recipient (11.87+)** — the awaiting-reply cron drops sends addressed only to our own **addresses** (accounts, aliases, identities, internal users, companies), chatter notifications and invitations (`_bf_relance_exclues_ids`). Exact addresses, not domains: a fetched Gmail account must not make every send to Gmail "internal".
- **Company filter (11.87+)** — dashboard and inbox, separate from Odoo's company switcher, "Toutes" by default, bounded to the user's companies. In the inbox it shows as company chips and rides on the search operator `societe:#1,#5` (or a name).
- "Tout traité ?" handled-rate badge — handled / total ratio for the selected period.
- KPI cards for the period: received and sent with the change from the previous period (hidden under 10 mails), **median** response time with p90 and the median towards clients (a few threads picked up days later drag a mean far above the typical case), noise share and how much of it was filed by hand. Insights: noisiest senders, silent clients (active, mail in the last 120 days, none in 30), share of mail routed and uncategorized. Raw-SQL readers flush the ORM first.
- Category breakdown, top contacts, daily volume chart.

### OWL Inbox (9.0+, client action)
The **Boîte de réception** menu is an OWL client action (`bf_email_inbox`) laid out exactly like the IMAP browser — folder rail on the left, message list on top, preview below — but fed by `bf.email` instead of an IMAP session.

- **Folders are states, not mailboxes** — Boîte de réception, Non lus, À répondre, Sans dossier, Reportés, Envoyés, Traités, plus a collapsible *Par catégorie* group (Client / Interne / Fournisseur / Notification / Marketing / Sans catégorie). Counts and unread badges come from one `search_count` per folder. The vocabulary deliberately mirrors `_mobile_filter_sql`, so phone, list view and client action agree on what "inbox" means. Category folders span **all** mail, handled included: scoping them to unhandled leaves them permanently empty on an inbox-zero mailbox, and what they are for is browsing the archive.
- **Real IMAP folders under the inbox (11.1+)** — a collapsible *Dossiers IMAP* group, second in the rail, mirroring the tree the mail server actually reports (`LIST`), subfolders included. What it lists is still `bf.email` rows, not an IMAP session: opening *Archives/2026* shows the mails filed there with their full toolbar and their link to the record they belong to. Reading the folder live off IMAP would produce messages with no row, hence nothing to file them to — that is what the separate IMAP browser is for, and it is still there. The tree is cached on `bf.email.account` (`folder_cache`, `folder_cache_date`, TTL `bf_email.folder_cache_minutes`, default 60 min) so the rail never opens a connection on render, and an unreachable server serves the last known tree instead of taking the inbox down with it. Counts come from two `_read_group` calls rather than one `search_count` per folder: `imap_folder` is not indexed and the rail reloads on every action. **Admin switch**: Settings → Gestion des courriels → uncheck to remove the group base-wide, for an organisation that judges server-folder browsing a distraction from filing mail onto records.
- **Composer (9.1+, target picker 9.2+)** — a new email attached to nothing, with an optional « Classer dans » field carrying the same `bf_chatter_target` picker as the rest of the instance. Pick a record and the composer is *retargeted before sending*, so the message is born on the right chatter with its followers and thread rather than being moved afterwards; the same hook covers scheduled sends, which read `model`/`res_ids` too. Leave it empty and nothing changes. ⚠️ `subject` and `body` are stored computes depending on `model`/`res_ids`: retargeting fires `_compute_body` (which blanks the body with no template) and `_compute_subject`, so both are read before and rewritten after, in a *separate* write — an explicit write removes the field from the recompute queue, which a write grouped with its own dependency does not guarantee. Odoo always posts on a record, so the created `bf.email` row is its own thread, the same trick `_composer_target` already uses for IMAP orphans; the row lands in *Sans dossier* and « Router… » files it later. The shell is born handled so an abandoned composer leaves nothing behind, and `inbox_close_compose` either adopts it (subject, recipients, Message-ID copied from the posted message) or deletes it.
- **Full preview toolbar** — Répondre, Répondre à tous, Transférer, Traité / Remettre en boîte, Reporter, Activité, Router… (with quick targets), Ajouter ▾, Fil, Dossier, .eml, Ouvrir. Every one of them delegates to the existing record method through a server-side allow-list.
- **Router… / Re-router… (9.3+)** — the label follows the mail: *Router…* while it is filed nowhere, *Re-router…* once it is, with the current folder recalled at the top of the menu. The two gestures differ — the second **moves** the message out of the chatter it sits in — and one label for both read as the first. Re-routing an already-chattered mail moves the existing `mail.message` instead of posting a copy: a copy would leave the original on the wrong record, which is the very thing being undone, and two chatters would carry the same Message-ID. Attachments follow, the old record gets a note, and pulling a message out requires **write access on that record** — otherwise being able to read a mail would be enough to take it out of a colleague's folder.
- **Target suggestion follows the thread (9.3+)** — the reroute wizard pre-fills with the record another mail of the same RFC 2822 thread is filed under, which is a far steadier signal than "this contact has exactly one open task". Every selected row must share the *same* root, the folder already held is excluded, and a record the user cannot write is never offered.
- **Ajouter ▾ (9.3+)** — Tâche, Piste, Ticket, Dépense, Facture fournisseur, Facture client, created *from* the mail and importing it into the new record's chatter. Same methods as the form view's « Nouveau ▾ », so the two cannot drift; entries for apps that are not installed are not offered, and a batch is refused with a readable message rather than a bare `ensure_one`.
- **Brouillons folder (9.3+)** — my `mail.scheduled.message` rows, soonest first (the reverse of mail: on sends still to come, what matters is the next one out). Preview, *Envoyer maintenant*, *Modifier*, *Ouvrir le dossier*, *Annuler l'envoi*, and an overdue date shown in red. It is the only folder in the rail whose source is not `bf.email`: a scheduled send has neither Message-ID nor IMAP counterpart, and minting a `bf.email` row so it could show here would make it a fake mail in every count — so the list swaps source per folder, keeping one output contract. Scope is *mine*, not *what I can see*: the model's own access already spans records I can post on, which would surface a colleague's draft on a task we both follow.
- **Server-side search** across the whole folder (subject, from, to, body preview) — the source is an indexed table, so there is no reason to filter only the loaded page the way the IMAP browser has to.
- **Drag a row onto a folder** — Traités marks it handled, Reportés opens the snooze wizard, Boîte de réception puts it back.
- **Select-all checkbox (9.5+)** — three-state (all / partial / none) at the head of the checkbox column, inbox only. The partial state rides on the DOM `indeterminate` *property*, which no `t-att-` can set, hence the `onPatched` hook; without it a partial selection would render as "nothing ticked". It covers the **loaded** rows, not the folder — the list fills on scroll, and claiming to select three thousand mails when a hundred are in memory is a lie that comes due on the first click of « Traité ». The bulk bar spells it out ("N selected of M loaded — T in this folder") as soon as the folder holds more than the current page.
- **Shift-click range selection (11.1+)** — tick one box, hold Shift, tick another: everything between them is selected, in both the inbox and the IMAP browser. The range walks the **displayed** order, so a live search filters it like everything else, and a second Shift-click extends the range instead of restarting from the first box. ⚠️ The handler calls `preventDefault()`: the browser flips the checkbox *before* OWL repaints, and when the computed state happens to match the previous one (re-ticking an already-ticked box caught in a range) the attribute does not change, OWL skips that node, and the box renders unticked while still counting as selected. State is now the checkbox's only source of truth.
- **Collapsible action ribbon (11.1+)** — a chevron in the preview header shrinks the button row to a single line of icons. The header itself — subject, De, À, date, folder — never collapses: that is the message's context, not an option. Attachments fold on their own (11.77.5+): beyond three, a single "📎 N attachments" line opens the list, which keeps about three rows and scrolls, so a message carrying forty files still shows its body. No action disappears; tooltips and keyboard shortcuts carry the meaning. Stored with the other display preferences and shared by both screens.
- **Column selector (9.4+)** — a table button next to the layout controls picks which columns the list shows: Date, Correspondant, Dossier, Catégorie, Extrait, État (IMAP browser: Date, Expéditeur, État). Since 11.93, *Suivi* (`\Flagged`) in both screens (shown by default in the inbox since 11.93.1, hidden in the browser); the browser only reads it, and its *Répondu* icon also reads the server's `\Answered`. Kept in the browser with the other preferences, and stored *per screen* — the two column sets genuinely differ, and one shared key would force each screen to filter out what does not concern it. **Subject cannot be unticked** (shown ticked and disabled): without that floor, unticking everything builds an empty list with nothing left to say how to get out of it. *Catégorie* reuses the labels `inbox_get_folders` already computes for the folder rail rather than querying per row, so the column and the folder necessarily say the same word; *Extrait* surfaces `body_preview`, until now only a tooltip.
- **Preview pane right or bottom (9.3+)** — `paneLayout`, with a draggable splitter and a size remembered *per layout*: the height you would give an email body is not the width you would give it. Two toolbar buttons plus a preferences entry, and it applies to the IMAP browser too.
- **Compact density means one line (9.3+)** — it used to only add `table-sm`, which tightens padding without stopping a cell from wrapping, and wrapping is exactly what happens once the preview moves to the right and the list narrows. Compact now forces `table-layout: fixed` (without it the browser widens the column to fit and the ellipsis never triggers), `nowrap` and ellipsis on every cell, badges included. Column widths tighten with a right-hand pane as well, or the Subject column — the one you actually read — gets crushed.
- **Shared preferences** with the IMAP browser (`bf_email_ui_common.js`): storage key, date format, sender rendering, preview scaffold and pane layout all live in one place, so the two screens cannot drift apart.
- **Direct link (11.87+)** — `?email_id=<id>` (or `params.email_id`) opens the inbox on that mail; the address bar follows the open mail through `router.replaceState` (merge, no history entry: `pushState(…, {replace: true})` replaces the state keys and dropped the action). A *Copier le lien* button and the `L` key copy it; without a clipboard (plain http) the link is shown in a notification.
- **Invitation card (11.88+)** — an invitation, cancellation, guest reply or counter-proposal opens on a read-only card: title, date and time in the reader's timezone, place, conference link (known providers, http/https only), organizer, my answer as the calendar holds it, up to three overlapping meetings of mine (declined ones left out), and *Voir à l'agenda*. No RSVP buttons: nothing sends an iMIP REPLY to an outside organizer yet. The card applies the fetch's sender and DMARC guards (« Non vérifié »), and one that fails to compute leaves the preview as it was.
- **Monitoring category (11.88+)** — `monitoring` (« Surveillance »), set by rules only; never counted in « À répondre », counted as noise on the dashboard; search `cat:surveillance`.
- **Starred, both ways (11.93+)** — `is_flagged` mirrors the server's `\Flagged` (Gmail's star, Thunderbird's "Starred"). A *Suivi* column (shown by default since 11.93.1; the classic list view also shows the star, read-only) and a star in the preview header set or clear it: the row changes at once and `imap_flag_pending` sends `STORE ±FLAGS (\Flagged)` through a triggered cron (`_cron_imap_flag_writeback`, 15-minute safety pass), on the stored UID once verified by Message-ID, otherwise found by Message-ID in the row's folder. An unreachable server, or a connection lost mid-pass (`NOOP` before concluding "not found"), keeps the row pending; a message found nowhere drops it after 20 minutes (a « Traité » in the same second is still moving it). A row taken out of the INBOX by another client (folder unknown) keeps its star locally, and the INBOX pass never decides for it. Server to Odoo: the five-minute mirror reads `UID SEARCH FLAGGED` on the INBOX it already holds, and the reconcile pass runs one `SEARCH FLAGGED` per folder it reads (the whole folder, not only the last 30 days), then fetches the Message-IDs of the starred messages only. 🔴 A row waiting for its write is never overwritten by a server read, which would undo the click. Search `est:suivi` (`is:starred`). The phone reads it as `is_flagged` / `thread_flagged` and sets it through `POST /flag` (11.94).
- **Drafts badge (11.87+)** — an outlined badge counts true drafts (`bf_is_draft`); the tooltip splits drafts and scheduled sends.
- **Noise (11.82+)** — « Bruit » (`B`) marks a received mail as noise and takes it out of the inbox like « Traité »; « Remettre en boîte » undoes it. A « Bruit » folder and a per-sender review (Garder, Règle…, À retravailler, Revue faite), with a « Revoir le bruit » activity on Monday morning in each user's timezone, only when the list is not empty.
- **Keyboard** — `J`/`K`/`↑`/`↓` navigate · `R` reply · `Shift+R` reply-all · `F` forward · `E` Traité · `B` bruit · `Y` router · `H` reporter · `T` activité · `O` dossier · `C` composer · `S` or `/` search · `L` copy link (11.87+) · `Escape` cancel.

The list view is still there under **Boîte de réception (liste)**: filters, group-by, pivot, export and server actions are things a client action does not provide, and there was no reason to lose them.

### The email form takes the inbox ribbon (11.95.1+)
The form of an email renders the same ribbon as the inbox preview: one shared
template (`bf_email_management.EmailRibbon`, with `EmailGenPanel` for Gen's
answer), three screens (inbox, systray panel, form). In the form, the
`bf_email_ribbon` widget runs each gesture for that one row through the same
server-side allow-list (`inbox_run_action`), then reloads the record; a pending
edit is saved first, and an invalid field stops the gesture. Same buttons,
labels, icons and keyboard shortcuts, same collapse preference; "Open the full
form" is the only one left out. The Odoo header, status bar and smart buttons
are gone; a compact header shows the context and the message takes the full
width. Someone else's email (admin area) shows no ribbon: `form_ribbon_data`
answers `can_act: false` and the form reads only. Other modules add their
buttons under the ribbon, in `div[@name='bf_email_ribbon_extra']`. The widget
is kept by Odoo from one record to the next (pager, "New"): it notes the email
it targets at once and drops any answer that comes back for another one.

### Chatter handled indicator (9.0+)
Every chatter message carries a badge — **À traiter**, **Traité** or **Reporté** — reflecting the current user's `bf.email` mirror. `mail.message._to_store` joins `bfEmailState` in one query per rendered batch, and only on the `for_current_user` path: the state is strictly personal and must never ride along in a broadcast. The message actions follow the same state, so « Traité » disappears once the mail is out of the inbox and « Remettre en boîte » only shows where it means something.

### Arrival notice (11.5+, buttons and 30 s cap in 11.6, a queue in 11.30)
A mail lands, a toast shows up in the open tab. This is the **second transport for
the same news**, alongside the mobile push in `push_transport.py`; both are fed by
the *same* sweep of fresh rows inside `_sync_account`, so they cannot drift apart.

Seven levels of setting, widest to finest:

- `ir.config_parameter` **`bf_email.popup_enabled`** — the instance, with a
  checkbox under Settings → Gestion des courriels. **Absent means no**, so a
  database that receives this version at its next `-u` does not change behaviour.
- **`bf.email.account.popup_mode`** (`none` / `transient` / `sticky`, default
  `transient`) — the person. The account already carries `user_id`, so setting it
  per account *is* the per-person setting; a second field on `res.users` would say
  the same thing twice and eventually say it differently.
- **`bf.email.account.popup_sticky_folders`** — the folder. A comma-separated
  list, case- and space-insensitive. What lands there gets the full 30 seconds
  instead of 8. The field **narrows** attention, it never switches anything back
  on: it has no effect when the account is set to `none`.
- **`bf.email.account.popup_snooze_minutes`** (default 60) — what the *Reporter*
  button does. Bounded to `[1, 43200]`: zero would mean a deadline already in the
  past, which `mobile_snooze` refuses.
- **`bf.email.account.popup_skip_bulk`** (11.30+, default **yes**) — the kind. A
  mail carrying `List-Unsubscribe`, or sent from a known bulk-sending domain
  (`is_bulk`), stays in the inbox and never surfaces. Measured on a real mailbox,
  a little over one inbound in five carries that signal. The criterion is the
  **header**, not the `marketing` category: a category is a computed field with
  `readonly=False`, it gets corrected by hand and would eventually be wrong about
  a real client.
- **`bf.email.account.popup_color`** (11.30+, six choices) — the tint of the bar
  on the left of the notice, so you can tell the shared mailbox from the personal
  one without reading the account name. The colour travels as a `related` field
  read in the same ORM call as the subject, **not** as one more key in the bus
  payload. An expired snooze keeps its orange: it comes ahead of the account
  colour.
- **`bf.email.bf_no_popup`** (11.25+) — the row. Set by a routing rule that
  recognised a sender whose notices never have anything to say: a monitoring
  service alternating *Warning* and *Recovered* produces two mails per cycle and
  neither deserves to interrupt. The mail still lands in the inbox; it just does
  not surface. The rule action is *Pas d'avis à l'écran* — not to be confused
  with *Sortir de la boîte de réception*, which archives.

Past five notices of one kind in a single pass, a summary replaces the pile — a
catch-up after downtime must not stack the mailbox on screen. Sticky and transient
are counted separately, otherwise a batch of transients would drown the few
stickies on a recovery day.

⚠️ **The bus payload carries an id and nothing else.** `bus.bus._sendone`
broadcasts to the *partner*, one partner can carry more than one user, and the bus
never consults a record rule. The client re-reads the row through the ORM, which
does apply them; a row the reader may not see comes back empty and produces no
notice — that is the intended behaviour, not an error path. Same reasoning as
`_broadcast_change`, and the reason the `bf_email/changed` channel carries only a
`reason`. A test forbids adding the subject, so "let's avoid the round-trip" fails
instead of shipping.

A mail handled elsewhere — another tab, the phone, a rule — closes its own
notice, off the `bf_email/changed` tick. Mail notices never touch calendar
reminders: those come from the module's own replacement of the
`calendarNotification` service (see *Calendar reminders*), with their snooze
buttons, and mail notices simply sit next to them.

**Three buttons (11.6)** — *Ouvrir*, *Reporter*, *Traité*. The last two go through
`bf.email.popup_snooze` and `bf.email.popup_mark_handled`, which **delegate** to
`mobile_snooze` / `mobile_set_handled`. Delegation is the point: "handled" must
mean exactly the same thing in the notice, in the inbox and in the app — IMAP
write-back to `Archives/{YYYY}` and clearing the phone notification included.

⚠️ Both methods are public, hence callable over XML-RPC by any logged-in account
with any id it cares to guess. `_mobile_browse` is what refuses somebody else's
row, and it is reused as-is rather than duplicated: a `group_email_admin` member
can read every mailbox, and a second check written apart would end up saying
something different from the first.

**A fourth button, *Vu* (11.30)** — the `×` in the corner already closes a
notice without touching the mail, but only in the window you click in: a notice
shows up in **every** open window, since the bus broadcasts to the partner.
*Vu* goes back through the server (`popup_mark_seen`), which re-broadcasts a
`kind: "seen"` on the same channel, and the other windows drop it.

⚠️ **It writes nothing on the row** — not `is_handled`, not `status`, no IMAP
write-back. Nothing needs persisting for the row to stay gone either:
`_sync_account` only announces rows whose `id` is past the sweep's marker, so a
mail is announced once. The one possible re-announcement is a snooze waking up,
and *Vu* snoozes nothing.

**Clicking the body counts as *Ouvrir* (11.30)** — the buttons, the close cross
and any links keep their own role, and a click that ends a text selection opens
nothing.

**Two arrivals in one thread make one notice (11.30)** — grouped on
`thread_root_id`, within a single sweep's burst ("2 dans ce fil"); without it two
messages steal each other's turn in the queue to say the same thing twice. Until
11.60.2 the buttons acted on the most recent one only; *Vu* drops the whole group.
The burst costs **one** ORM read instead of one per message, and it is a
`searchRead`: a row deleted between send and display simply falls out of the
result instead of silencing the whole batch.

**…and so do later arrivals (11.60.2)** — the grouping no longer stops at the
burst. A mail of the same thread, or from the same sender with the same
normalised subject (`Re:`, `Fw:`, `Fwd:`, `TR:` stripped), merges into the notice
already on screen ("3 dans ce fil", "2 au même objet"), even seconds later: a
monitoring service sending *incident* and *recovered* under one subject no
longer stacks two identical toasts. The newest mail speaks for the group. When
an arrival merges into a notice on screen, the countdown starts over at the
longer of the two durations; a mail that matches two notices folds both into
one. *Traité* and *Reporter* act on every mail of the merged notice that is
still to handle (11.60.3): one filed elsewhere meanwhile is left alone, and the
group speaks with the last mail to arrive.

**Snoozing re-announces (11.6)** — `_cron_imap_mirror` already woke rows whose
`snoozed_until` had passed; it now asks for the notice again, flagged `wake`, so
the toast reads "report échu" rather than announcing an arrival. Without it,
*Reporter* would make a mail **disappear** rather than defer it. Only the popup is
replayed: mobile push keeps its own, separate switch.

**Hard 30-second cap, across all windows (11.6)** — 8 s transient, 30 s sticky.
"Sticky" therefore no longer means "until a gesture"; it means "the full thirty
seconds".

⚠️ `autocloseDelay` caps nothing. The stock template calls `freeze` when the
pointer enters the stack and `refresh` when it leaves, and `refresh` RESTARTS the
delay in full — a "30000 ms" stretches indefinitely under the mouse. The notice is
declared `sticky` (which neutralises that) and our own timer decides.

**One timer, the one at the head of the queue (11.30)** — a deliberate reversal of
the cap above. One timer per notice meant five mails arriving in the same sweep
all faded eight seconds later, when only one of them can be dealt with. Notices
now form a **queue**: only the oldest one on screen counts down, the others wait
their turn with a full, motionless bar, so every mail gets its own eight seconds.
And **pointing at any notice in the stack stops the countdown and resets it** — on
mouse-out it starts again in full, not where it left off. Pointing at a notice is
a deliberate gesture; freezing it is what the reader asked for.

The stack is bounded to eight notices; past that the oldest gives up its place,
which is the one that was counting down and therefore the one about to go.

The hover listener is our own `mouseover`. The stock template's `props.freeze` is
wired to `freezeAll`, and for a `sticky` notice that is an empty function: there is
nothing to hook into.

⚠️ **What the reversal gives up, knowingly**: two open windows no longer
extinguish the same notice at the same instant. Each has its own queue and its own
hover, hence its own clock.

`sent_ms`, the **server** clock at send time, is still read — but as an
**expiry date on arrival** only, and it no longer touches the countdown.

The same arithmetic fixes an 11.5.0 defect: `bus.bus` keeps its messages for **24
hours** (`bus.gc_retention_seconds`) and replays them on reconnect, with
`last_notification_id` surviving in localStorage — so reopening the browser the
next morning used to dump every notice from the day before, all at once. A replayed
notice now arrives expired and never shows.

⚠️ Accepted trade-off: a workstation whose clock runs more than thirty seconds
**ahead** of the server will see no notice at all. Because that is exactly the kind
of failure that lies "all is well", the service counts discarded notices and emits
one `console.warn` at the fifth if none was ever displayed.

**Known limit** — the notice only covers mail ingested **over IMAP**. A row coming
from a chatter or the mail gateway has no `account_id`, hence no setting to read,
hence no notice.

### Do not disturb (11.25+)
Off by default, at the instance: `ir.config_parameter` **`bf_email.dnd_enabled`**
is absent on a fresh install and an absent key means no, so a database that
receives this version at its next `-u` does not start silencing anybody. There is
a checkbox for it under Settings → Gestion des courriels.

Once it is on, each person arms it from their own Preferences, and **three inputs
add up**:

1. **during meetings** — a meeting is an event that is *busy*, has **more than one
   attendee**, and does not span the whole day. "Busy" alone is not enough: that is
   how you block out a slot for yourself, and it says nothing about anyone else
   being there. Measured over thirty days of a real calendar, `show_as = busy`
   alone is worth three times the hours, because it swallows the slots you keep
   for yourself. Two filters that look obvious were dropped at measurement and
   should not come back: `calendar.attendee.state = accepted` (most rows sit at
   `needsAction`, since events coming from a CalDAV calendar carry no RSVP) and
   `videocall_location` (present on fewer than half of real meetings).
2. **a manual switch with a duration** — 15 minutes, 30 minutes, an hour, or
   indefinitely, from Preferences or from the user menu. It forces in **both**
   directions: "leave me alone" beats the calendar, and "disturb me anyway" beats
   everything.
3. **quiet hours** — a window read in **its own timezone**, deliberately distinct
   from `res.partner.tz`. That field tends to follow where somebody *lives*: on an
   account set to `Pacific/Auckland`, a 22:00–08:00 window read there lands on
   06:00–16:00 on the east coast, which is a whole working day spent in silence.

**Nothing is thrown away, and nothing is pushed to the phone instead.** What did
not surface is recorded in `bf.dnd.held` and handed back as a **single summary**
when the mode ends, meetings named first. A notice that was forgotten rather than
held would never be noticed at all — the summary would simply come back empty.

Two sources go quiet: the mail arrival notice above, and the calendar reminder.

🔴 **A server-side guard is not enough for the calendar**, and this is the part
worth reading before touching it. `calendar.alarm_manager.get_next_notif` returns
the alarms for the **next 24 hours** (`time_limit = 3600 * 24`) and the client arms
each one with a `setTimeout`. Measured: pushes carrying a `timer` of more than
72 000 seconds — a reminder armed twenty hours ahead. A mode that arms itself in
the meantime is never consulted, because the timer was set the day before.

Hence the `bf_dnd/state` bus channel. On **every** toggle, in both directions, the
client replays `/calendar/notify`:

- going in, the poll returns an empty list and the client clears all its timers.
  ⚠️ An empty bus push would not do: `displayCalendarNotification` returns early
  on `if (!fresh.length)` and keeps the schedule already armed. Only the **poll**
  path clears.
- coming out, the poll returns the alarms again and the client re-arms. ⚠️ This is
  not optional: after an empty poll `lastNotifTimer` is 0, so the client schedules
  no further poll and would stay silent until the page is reloaded.

⚠️ Nothing is keyed on a `calendar.event.id`: a CalDAV sync that razes a recurring
series and recreates it hands back brand-new ids. The held queue is keyed the way
`bf.calendar.reminder.ack` is — CalDAV UID plus occurrence time.

**The mode shows without clicking (11.29+)** — while it is armed the user avatar
carries an amber ring and a small *zzz* badge, with the reason and the end time in
its tooltip. A silence you forgot to switch off does not get noticed; that is
exactly its problem.

### Where the signature lives (11.13+)
One setting, `bf_email.signature_placement`, decides where the signature is put,
and the recipient gets exactly one either way.

- **`brouillon` (draft), the default** — written into the body when the composer
  opens. You see it while writing, you can cut it for a one-liner, and the copy
  kept in the chatter shows the mail as it actually went out.
- **`envoi` (send)** — the body stays bare and the signature is placed at render
  time, just before the quote. One single place puts it there; in exchange the
  message looks unsigned on screen.

The anti-duplicate guard does not depend on the sending path: the block written
into the draft carries a `data-bf-signature` marker, and
`_notify_by_email_prepare_rendering_context` refuses to add a second one when it
sees it. A message posted elsewhere (bare chatter, automation) carries no marker
and is still signed by the template. In draft mode the composer also shows a
read-only preview (`bf_signature_preview`, 11.10+) replaying the same
resolution — sending identity, then person, then company fallback — so it can
never advertise a signature that will not go out.

In a reply the signature sits **above** the quote (11.11+): Odoo's layout
appends it under the whole rendered body, which in a reply put it after the
entire quoted thread.

### Calendar reminders (11.12+)
- `bf_email_management.default_alarm_minutes` accepts **several** delays,
  comma-separated (`1,15` = one reminder a minute before and one fifteen
  minutes before). A single delay still works, `0` places none. Values are
  de-duplicated and sorted, an unreadable chunk is skipped rather than taking
  the valid delays with it, and each delay is matched against an existing
  `calendar.alarm` before one is created.
- **`bf.calendar.reminder.ack` (11.13+)** keeps "seen" and "snoozed" outside the
  attendee row, which does not survive a CalDAV series being reimported (the
  recurrence and every occurrence are deleted and recreated with fresh ids, so a
  dismissed reminder fired again). The acknowledgement is keyed on the series'
  CalDAV UID plus the occurrence start — deliberately a string, not a typed
  link, so the module does not require the sync module to be installed.
- **Popup buttons.** Five snooze presets (*5 min*, *15 min*, *1 h*, *Demain* at
  08:00) plus *Autre…*, which opens a small dialog asking for a delay in
  minutes — 30 by default, `Enter` to confirm, refused unless it is a positive
  integer. *Vu* stops the reminder for that event for good, *Ouvrir* jumps to
  the event form. Every button hits a real server endpoint (`bf_snooze` /
  `bf_dismiss` on `calendar.attendee`), so a decision taken in one window
  closes the reminder in the others.
- **One reminder per meeting (11.60.2).** A meeting with two notification
  alarms (say 15 minutes and 1 minute before) used to stack two identical
  toasts. Reminders are keyed on the event: the next alarm replaces the toast
  on screen instead of adding one, and a poll that still returns the earlier
  alarm does not bring it back.
- A reminder replayed by `bus.bus` no longer surfaces on the spot. The bus
  replays up to 24 h on reconnection, and a replayed payload carries an already
  negative `timer` that `setTimeout` rounds to zero. Payloads are stamped with
  the server clock (`sent_ms`) and dropped client-side past two minutes; the
  direct `/calendar/notify` poll is never filtered. Reminders for a meeting that
  is already over are not pushed at all.

Since 11.48.1 a reminder is pushed to the attendee's **Symbifox Mobile** phones first, with its buttons; ntfy is only used for someone not reached on an up-to-date app, so an up-to-date phone does not ring twice. Snoozing or dismissing at the desk clears the phone notification. Only active internal users are pushed to Symbifox Mobile; the ntfy fallback is unchanged.

### Guests' answers to your invitations (11.50+)

When a guest clicks Yes / Maybe / No in Gmail or Outlook, their answer travels
back as an iMIP email (`text/calendar; method=REPLY`) to the **organizer's**
address. For a meeting the mailbox owner organizes, this module is the only
thing that reads that mailbox: Nextcloud does not, and core Odoo only hears the
links of its own invitation. The answer is now written on the guest's
`calendar.attendee` line, with a log line on the meeting (`_message_log`, a
`notification`, not a `comment`): it notifies nobody by construction, and it
earns the guest no `bf_gamification` XP.

Guards, all required (11.50.0): the REPLY's organizer is one of the owner's
addresses, and so is the meeting's real organizer (`user_id`, or the owner of
the synced calendar it lives in); the sender **is** the guest whose answer is
read (a REPLY may list others) and never the owner; the guest already has a
line on the meeting (no attendee is ever created); the owner is a participant;
the receiving server did not record `dmarc=fail` (topmost
`Authentication-Results` only); the meeting is **not a booking**
(`resource.booking.state` follows the booker's answer, and a tenant may email
the client when a booking becomes confirmed). Meetings are found by the UIDs Odoo sends out,
`x_nc_uid` (`calendar_nextcloud_sync`) and `bf_ics_uid` (`bf_calendar_invite`),
both soft links.

- A `RECURRENCE-ID` answers for that one occurrence. Without it, a series
  answer covers the occurrences not yet over when the guest answered, and only
  when the UID found is the series' base event: an occurrence moved under its
  own UID answers for itself.
- The last answer **given** wins: the `DTSTAMP` applied is kept on the line
  (`bf_imip_reply_stamp`), capped at the message's own date (and replaced by
  it when missing). Only a strictly newer answer replaces it: a tie is the
  same answer read twice and must not undo a click made in between. A line
  answered by another path (Odoo's own link, a manual edit) yields only to an
  emailed answer newer than its `write_date`.
- Google rewrites a foreign UID once it splits a series on its side
  (`_<base32hex(UID)>_R<start>@google.com`). Those are decoded, and the split
  start bounds the occurrences touched.
- Switch: `bf_email.apply_calendar_replies` (default `1`), separate from
  `bf_email.auto_add_calendar_invites`.
- Catch-up: `bf.email._imip_replay_replies(since=None)` replays the answers
  already stored (oldest first, idempotent) and returns what changed. Same
  ordering rules as live mail; each message is capped at the moment it was
  ingested, so a replay is stable from one run to the next.

⚠️ Odoo only. A meeting born in Nextcloud is never pushed back on update, so
its CalDAV copy keeps `PARTSTAT=NEEDS-ACTION`. For a **series** pulled from
Nextcloud, the pull deletes and recreates every occurrence when the series
changes there, and a per-occurrence answer is lost with it.

### Remote images: per person, per sender, per domain (11.60.5+)

A remote image tells the sender that the message was opened, when, and from
which IP address, so remote images are parked when a message is read. Each person
chooses in Preferences › *Courriels*: follow the company setting (the default),
always show, or always block. In the banner, *Toujours pour cet expéditeur* and
*Toujours pour ce domaine* add to a personal list (Courriels › Configuration ›
*Images autorisées*); a domain covers its subdomains, while public webmail
domains and public suffixes can only be allowed address by address.

The list is ignored when our receiving server recorded `dmarc=fail`, when the
message lacks its original headers, or when `From` is ambiguous: a tracker can
forge a sender you trust. One decision (`bf.email._reading_body`) serves the
form, the OWL inbox, the IMAP browser and the phone, for the person reading, not
the mailbox owner.

Parking walks the HTML tree (`models/bf_email_images.py`) rather than the text:
`src`, `srcset`, `poster`, `background`, `data`, SVG `href` and presentation
attributes, and remote CSS declarations, after normalising each URL the way a
browser reads it (whitespace and control characters dropped, `\` read as `/`,
CSS escapes decoded). `cid:`, `data:` and relative URLs stay.

### Notices you no longer receive, filed in your mailbox (11.67+)
Someone who reads their Odoo notices in Odoo stops receiving them by email, and
then cannot search them from their mail client. A toggle in the user menu keeps
a copy anyway: written directly by IMAP `APPEND` into a folder of the user's own
mailbox ("Odoo" by default), already marked read. No SMTP, no external hop, no
bounce possible. The hook is `_notify_thread_by_inbox`, so the copy reaches
exactly those who would have had an email with the "by email" preference. The
`APPEND` never runs in the writer's transaction: it goes through the
`bf.email.depot` queue and a cron, and each user only sees their own rows.

### Quoted thread on replies (11.68+)
A reply to a received email must carry the quoted message below the signature,
as "Reply all" does. When an integration drafts a reply and recognises the
email it answers, it sets `bf_citation_attendue` on the draft, and the check
runs at **send** time on every path (button, phone, forced send, cron). A batch
of sends is validated whole before the first one leaves, so a refusal halfway
cannot leave drafts both posted and sendable again. The box "Quoted thread
expected" unblocks a deliberate exception, on the desktop form and from the
phone (`draft_citation_api`, 11.68.2). Internal notes are not gated.

### Received invitations (11.76+)
A calendar invitation that arrives by email becomes an event under **its own
title**: "tentative" is carried by `bf_event_status` (from
`bf_calendar_invite`, soft dependency), flipped with one click in the event
bubble and carried in the `.ics`, instead of a "[Tentative]" prefix written
into the title. The event also keeps what the `.ics` said: the named
organiser, the guests with their answers, the video link in
`videocall_location`, the received file as an attachment, and a real HTML
description.

Guests never become attendees, even when they match a contact (11.77):
attendees are what the portal rule and the outgoing paths read, and nothing may
ever be sent to someone else's guests. The description names guests without
writing their address; the organiser keeps both. A "Join" button is only
offered when the URL's real host is a known conference host.
An invitation or cancellation whose DMARC check failed at the receiving
server is ignored, like a reply (11.77.2): it neither changes nor creates a
meeting, and stays in the inbox.

### A new time proposed (11.81+)

A guest's « Propose a new time » (iMIP `COUNTER`) is no longer dropped: it goes
through the same guards as a `REPLY`, its answer applies, and the proposed time
becomes a held slot of `bf_calendar_hold` (soft link; a chatter note
otherwise). A `DECLINECOUNTER` releases the slot of the time the user proposed.
**Propose another time** on a received invitation sends its organiser a
`COUNTER` built from the invitation's own `.ics` (UID, `RECURRENCE-ID`,
`SEQUENCE`), with Yes / Maybe / No, an optional note and a `Reply-To` set to the
invited address. Its wizard is owner-only, like the others.

### An email written in the chatter (11.81.3+)

What a person types in the chatter (Discussions subtype, no layout imposed by a
module or a template) reaches EXTERNAL recipients as an ordinary email, body
and signature, without the company wrapper (`mail_layout_redige`). Internal
recipients and automatic notices keep it. System parameter
`bf_email.courriel_redige_sans_habillage` set to `0` restores the wrapper.

### A reply stays in its thread (11.89+)

Odoo 18 never sets `In-Reply-To`, and builds `References` from the last
messages of the *record* it posts on: a reply posted on a contact's record
cited other exchanges, and Gmail opened it as a new conversation. The composer
(Reply, Reply all, phone, and the chatter's buttons through
`bf_email_management_cc_bcc` 1.1+) and API-created drafts
(`mail.scheduled.message.bf_reponse_a_id`) remember what they answer. At send
time the chain (root, ancestors read from the *received* headers, the answered
Message-ID; at most 20 ids and 850 characters, since Odoo never folds these
headers) is stored on the message (`mail.message.bf_references_reponse`, not
the context: `mail_post_defer` replays without it) and becomes `In-Reply-To`
and `References` of the email, its Sent copy and the outgoing `bf.email`. The
chain is read as the author (and as the sender of a draft); a note, a forward
or an internal message answers nothing.

### Calendar parts are bounded (11.88+)

Received calendar data is parsed within fixed limits (1 MB and 500 VEVENT per
part, 2 MB per message), and a VTIMEZONE is kept only when its rules are yearly
with one month and one day: vobject expands timezone rules as it parses, and a
forged rule could hold a worker for seconds. Between 512 KB and 1 MB a part still creates the
event, but its `.ics` is not attached; past 1 MB the part is ignored.

### Browser extension (11.79+)

Badge and system notifications for Brave/Chrome and Firefox, with the same
pairing as the Thunderbird extension and the same filters as the Odoo popup,
and (11.80) the full inbox in the extension's side panel, framed only for the
extension origins a paired device declared. Routes in MOBILE_API.md.

### Desktop mail client extension API (11.71+)
The Thunderbird extension talks to the same `/bf_email_management/mobile/v1/`
API as the phone, with the same device pairing and bearer token:

- `GET extension/open?header=<Message-ID>`: in one round trip, the email, its
  customer context (contact, record it is filed on, open tasks, unpaid
  invoices, hour bank) and the current settings. Matching is by Message-ID in
  both spellings, never by IMAP UID. A block the caller may not read is named
  in `restricted` rather than returned empty. `context.totals` (11.73) carries
  the real counts, counted in the database, with invoices per currency and
  never summed across currencies; lines carry `overdue` and `in_payment`.
- `GET extension/identities` (11.72): the caller's verified, active sending
  identities with the signature each one applies, so the desktop client can
  copy them. No secret is in the payload.
- `POST extension/resolve` (11.74): up to 200 Message-IDs at once, the gist of
  each email and its customer's overdue count, for the toolbar badge and for
  gestures on a selection. Read-only, and only the caller's own mailbox is
  matched; a count refused by access rights is `null` with `partial`, never
  zero.
- Pairing without a redirect (`?mode=code`): the consent page shows the code
  and the client copies it, since an extension origin cannot be registered.
  PKCE and the CSRF token remain required, and both pages warn never to copy
  the code at someone's request (11.77.2).
- Identities carry `organization` and `reply_to` (11.85), set by their owner
  only, which the extension copies into Thunderbird; Odoo's own sends ignore
  them.
- `GET`/`POST extension/settings` (11.85): the extension's settings follow the
  person from one workstation to the next (flat object, 8 KB, no secret-looking
  key).
- `POST extension/web_session` (11.85): a one-minute, single-use ticket that
  opens a web session from the device token, so Symbifox opens from
  Thunderbird without a second sign-in. **Off by default** (Settings → Email);
  posted only from an extension page, never replaces someone else's session,
  and dies with its device.
- `GET extension/icon` (11.91): the instance's own square icon (the website
  favicon, else the company logo, never Odoo's stock images, compared against
  known hashes rather than the file on disk, which an instance may replace),
  shown in Thunderbird's spaces toolbar.
- `GET extension/targets` (11.91): file an email into any record with a
  chatter, through the same search as the web reroute wizard
  (`bf_chatter_target`), shortcuts and pasted Odoo URLs included; `/route`
  accepts those models, write access checked. The « Inbox » action carries the
  path `bf-email`, which the extension opens after its web session.
- `GET extension/dav` and `POST extension/dav/key` (11.97): the calendars and
  address books of the instance, offered to the paired Thunderbird. The key is
  an API key of scope `dav`, issued from the pairing (no password typed again),
  returned once, and revoked with its device. Requires `bf_dav_server`, which
  this module does not depend on: without it the routes answer 404 and the
  panel does not offer them. ⚠️ Where the token web session is on, a stolen
  device token already opened Odoo; where it is off (the default), it also
  gives read and write access to the person's calendars and address books,
  shared ones included, until the device is revoked.
- **Pairing approved from another device (11.92, off by default)**: a new
  Thunderbird or phone shows a short code, typed on a device already paired or
  on `/bf_email_management/pair` in a signed-in browser. Single-use ten-minute
  requests, hashed secret, per-IP and per-instance caps, five misses per ten
  minutes; a device born from an approval cannot approve another, two approvals
  per approver per day, and revoking an approver revokes what it approved.
  Details in `MOBILE_API.md`.

### Recipients sent to the mobile API (11.77.4)

`to`, `cc` and `bcc` take a list of addresses; a string is now read as a `To:`
header instead of being walked one character at a time (which created one
contact per character). Every entry must be a real address, kept exactly as
received: the server refuses the whole message with a 400 rather than repair
`lise exemple@x.ca` into somebody else's address or drop an unreadable
recipient in silence. Contacts and drafts served to the phone carry the
normalised address. Details in `MOBILE_API.md`.

### Mail client autoconfiguration (11.70+)
`/.well-known/autoconfig/mail/config-v1.1.xml` serves the Mozilla
autoconfiguration file, so a mail client set up with an address finds its IMAP
and SMTP servers. It answers **only** for the domains listed in
`bf_email_management.autoconfig_domaines`, and the module ships none: an
instance that does not set the parameter publishes nothing. Each entry is
`domain` or `domain=provider`, the provider being a key of the same provider
table the add-mailbox wizard uses; `bf_email_management.autoconfig_fournisseur`
sets the default provider and `bf_email_management.autoconfig_nom` the display
name (one value for the whole instance, so only set it when it publishes a
single mail domain). The `?emailaddress=` sent by the client is never echoed
back: the file carries `%EMAILADDRESS%`, which the client fills in itself.

### The web inbox on a phone screen (11.75+)
Below 768 px, the inbox shows **one panel at a time**: opening an email hides
the list, the splitter and the folder rail, the form takes the full width, and
a "‹ List" button brings the list back with its folders and selection intact.
The action ribbon lays out on one scrolling row. Above that width nothing
changes.

### IMAP Folder Browser (3.5+, OWL client action)
A mail-client-style view of any IMAP folder, no permanent ingestion required.

- **Two-pane layout** — collapsible folder tree on the left (parent / child via `/` separator, e.g. `Archives > 2024 / 2025 / 2026`), message list and body preview stacked on the right.
- **Live folder metadata** — `LIST` discovery + `STATUS folder (MESSAGES UNSEEN)` per folder surfaces total / unread counts in the sidebar.
- **Unread display** — `\Seen` IMAP flag drives bold rows. Selecting a row auto-unbolds it locally; the server `\Seen` flag flips on next mail-client open.
- **Body rendering** — message bodies are rendered in a sandboxed `<iframe srcdoc>` so email-specific CSS (and large tables) don't bleed into Odoo's UI. Scripts inside emails are neutralised (no `allow-scripts`).
- **Per-row Traité button** — one-click ingest + IMAP archive + auto-jump to the next message.
- **Preview-pane toolbar** — Reply, Reply-All, Forward (open Odoo's mail composer wired to the ingested row), Traité (writeback to `Archives/{YYYY}` on the IMAP server), Router (open the Reroute wizard), Supprimer (IMAP `COPY uid Trash` + `EXPUNGE`).
- **Drag-and-drop** — drag a row onto any folder in the sidebar → `IMAP COPY` + `EXPUNGE`.
- **Infinite scroll** — `IntersectionObserver` on a sentinel `<div>` at the bottom of the list appends the next page (default 100) automatically.
- **Auto-jump** — after Traité / Supprimer / drag-and-drop, the preview moves to the next message; the cleared row is removed from the list in memory.
- **Keyboard shortcuts** — `J/K` or `↓/↑` navigate · `R` reply · `Shift+R` reply-all · `F` forward · `E` Traité · `Delete`/`Backspace` Trash · `Y` router · `S` or `/` focus search · `Escape` clear search. Implemented via `useHotkey` plus a native `/` listener (Odoo's hotkey service doesn't whitelist `/`).
- **In-page search** — filters the loaded page client-side against `subject` + `sender_name` + `from`.
- **Per-user settings** (gear icon, localStorage-backed):
  - Date format — relative (`aujourd'hui 14:35`, default) or absolute (`YYYY-MM-DD HH:mm`).
  - Sender display — name only, address only, or `Name <address>`.
  - Page size — 50 / 100 / 200 / 500.
  - Density — comfortable or compact (`table-sm`).
  - Bold unread rows — on/off.

The browser is read-only on the IMAP side except for opt-in actions (ingest, move, trash, archive). Connection lifecycle is one IMAP4_SSL session per RPC call — same pattern as `_cron_sync_imap` and `_cron_imap_mirror`.

### Bulk "Guess & import" (3.4+)
Server action bound to the `bf.email` list view (`Action → Deviner et importer`). For each selected IMAP-orphan row, calls `bf.email.reroute._suggest_target_reference` *per row* to pre-fill an independent target (high confidence when the contact has exactly one open task / ticket). Editable preview list with badge (high / aucune) — confirm routes N rows to N independent chatters in a single transaction, preserving Message-ID per row.

## Research grounding

The 8 heuristic signals are based on empirical email-overload research:

- **Dabbish & Kraut (2006)** — *Email Overload at Work: An Analysis of Factors Associated with Email Strain.* CSCW '06. Source for `is_question` (questions ~4× more likely to be replied to), `is_to_me` (direct-To ~3× higher response than CC), `is_action_request` (modal-verb cues correlate with perceived priority).
- **Whittaker & Sidner (1996)** — *Email Overload: Exploring Personal Information Management of Email.* CHI '96. Source for `is_short` (short emails answered fast = batch-able).
- **Whittaker (2011)** — *Personal Information Management.* Source for `is_likely_thread` (active threads benefit from batched handling).
- **Kooti et al. (2015)** — *Evolution of Conversations in the Age of Email Overload.* WWW '15. Source for `is_late_night` (off-hours skew low-urgency), `external_age_hours` (median reply <47 min, tail >24h is the real backlog), `expected_reply_minutes` (per-correspondent baseline beats global thresholds).
- **Grbovic et al. (2014)** — *How Many Folders Do You Really Need?* CIKM '14. Source for `is_bulk` (List-Unsubscribe is the strongest bulk signal in the Yahoo email taxonomy).

### Scheduled Drafts
- Cross-record list of every `mail.scheduled.message` the user can send.
- `scheduled_date` column with ascending default sort.
- Inline send-now and open-source actions.
- Editable form for subject, body, recipients, attachments.
- Inherits Odoo core's per-record post-access ACL.
- **Save as draft (11.14+)** — a button in the composer footer, next to
  "Discard". The composer is a `TransientModel`, so closing it used to lose
  everything, and keeping an unfinished text meant *scheduling* it with a
  distant date typed by hand. The button makes that gesture one click, and the
  draft lands in the mailbox's "Drafts" folder. Nothing is sent by the button.
- **`bf_is_draft` (11.14+)** — the core model knows only a send date; this flag
  says what the date cannot, namely that the row is a draft rather than a send
  someone is waiting for. It drives the sort order (drafts first, newest
  written to oldest; deferred sends after, soonest first), the displayed date
  (a draft shows when it was written, not its sentinel), and the refusal to
  auto-send: `_post_messages_cron` sets drafts aside whatever their date.

### Views
- **List** — inbox-style; rows without a linked Odoo record are highlighted in warning color with an inline "Import to chatter" button.
- **Form (11.95.1+)** — the inbox's action ribbon and a compact header (From, To, Cc, Date, Record, Contact, attachments), then the **sanitized** rendered HTML body at full width (`body_html_display`, parsed from raw RFC 2822 for IMAP-orphan rows). Technical headers, sender, recipient and enrichment details sit in the Technical tab. See *The email form takes the inbox ribbon* above.
- **Kanban** — grouped by status for visual workflow.
- **Search** — filters: To-reply / Stale > 7 days / Last 24-48h / Today / Week / Month / IMAP-only / With record / Without record / Archived. Group-by: direction, category, source, status, partner, model, thread, date.
- **Graph & Pivot** — volume analysis and cross-tabulation.

## Languages (11.90+)

The module's source language is English; French ships in `i18n/fr_CA.po`
(and `i18n/fr.po` for other French locales). Odoo never translates to
`en_US`, so an English source is what lets an English-speaking user read the
module in English. Text written by scheduled actions, the mobile API and the
automatic rules is rendered in the language of the person who will read it,
not in the language of the process that writes it. Detection patterns
(regular expressions, word lists, search operators) and technical logs stay
in their original language on purpose.

## Requirements

- Odoo 18 Community or Enterprise.
- `mail` module (included in Odoo) — provides `mail.message`, `mail.thread`, `mail.scheduled.message`.
- Python 3.10+ (uses standard library `imaplib`, `email.policy.default`, no extra pip deps).
- Optional, for Cc, Bcc, quoted replies and « Reply all »: the bridge [`bf_email_management_cc_bcc`](../bf_email_management_cc_bcc) (AGPL-3), with two modules from the Odoo Community Association that are **not shipped in this repository**. Get them from [OCA/mail](https://github.com/OCA/mail) (branch `18.0`):
  - `mail_composer_cc_bcc`: Cc and Bcc in the composer.
  - `mail_quoted_reply`: the quoted reply body.

  The bridge installs itself once both are installed. Without it, this module has no Cc and no Bcc: a copy requested from the phone or through a recipient group is refused, never silently dropped, a scheduled send that carries one is held, and the inbox « Reply all » puts the Cc recipients in « To », where the composer shows them before sending.

  ⚠️ **Upgrading from 18.0.11.77.x with both OCA modules installed**: put the bridge directory in the addons path beside this module *before* the upgrade. `auto_install` does not fire on a database where everything is already installed, so the 18.0.11.78.0 migration marks the bridge for installation in the same run, and it **refuses the upgrade** when the bridge cannot be installed, rather than leaving a database that loses copies without a word.

## Installation

1. Copy the `bf_email_management` directory to your Odoo addons path.
2. Install via the Apps menu.
3. **Configure your IMAP account(s)** under *Courriels → Configuration → Mes comptes IMAP* (each internal user manages their own list — see Security below):
   - Host — your IMAP server hostname
   - Port — typically `993` (IMAPS)
   - Login — IMAP username (usually the email address)
   - Password — IMAP password or app password
   - Click **Test the connection**, save, then optionally **Sync now**.
4. The cron `Courriels : ingestion IMAP directe` runs every 5 minutes and silently skips users with no active account, so the module is safe to install before any user configures one.
5. To backfill historical emails from an archive folder, open *Courriels → Configuration → Rattrapage IMAP (Archives)*.

## Architecture Notes

### Watermarking
- **Chatter projection cron** advances a `create_date` watermark on `mail.message` (not the sender's `Date:` header) so back-dated imports — manual scripts, forwarded threads — never fall below the watermark.
- **IMAP cron** advances a per-folder UID watermark stored on each `bf.email.account` row (`last_uid_inbox`, `last_uid_sent`). IMAP UIDs are monotonic per folder. The sent folder is the one the server flags `\Sent` (RFC 6154), whatever its name, else `Sent` (11.98+); its watermark always lives in `last_uid_sent`, and a watermark at 0 is seeded seven days back rather than replaying the whole folder.
- **Backfill wizard** does NOT touch the live UID watermarks, so re-running it on an archive folder is safe.
- **IMAP reconciliation pass (5.7+)** — `_cron_imap_reconcile` runs every 6 h, independent of the watermarks: it re-scans the last `bf_email.reconcile_days` days (default 30) of the live folders (`INBOX` + `Sent`) **read-only (EXAMINE)** and ingests any Message-ID with no `bf.email` row, closing the permanent-gap class left by forward-only watermarks. Idempotent — dedup by `message_id_header` + `user_id`. Call `_cron_imap_reconcile(days=60)` for a deeper one-shot recovery.

### Deduplication Order of Operations
- IMAP cron creates an `imap` row IF no `mail.message` with the same Message-ID exists. Otherwise it creates a `gateway`/`chatter` row directly linked to the existing `mail.message` (annotated with the IMAP UID for traceability).
- Chatter cron promotes any pre-existing `imap` orphan to `gateway`/`chatter` instead of creating a duplicate (UNIQUE constraint would reject otherwise).
- Migration `18.0.1.5.1` retroactively promoted historical orphans whose Message-IDs already existed in `mail.message`.

### Cross-origin images in the composer (11.35.2+)
- Before an email leaves any composer, Odoo redraws every `.svg` and `.webp` image on a canvas to inline it as PNG. A browser refuses to read back a canvas that received an image from another origin without CORS headers, so replying to an email that quotes such an image used to fail with `Tainted canvases may not be exported` — including an announcement from the instance's own website, when the site is served from `www.` and the backend from the bare domain.
- `static/src/js/bf_email_inline_cross_origin.js` wraps `HtmlMailField.getInlinedEditorContent`. For the duration of the pass only, `drawImage` records each canvas's source image and a refused `toDataURL` returns that image's URL instead of throwing: the image leaves as it arrived, remote, with its rendered size pinned. Same-origin images are still converted to PNG.

### Re-routing
- The wizard reads the stored RFC 2822 (kept in `raw_rfc822` Binary attachment), parses it, and posts to the target via `record.message_post(...)` preserving Message-ID, original date, author, and attachments.
- After posting, the `bf.email` row is promoted (linked to the new `mail.message`, `source` becomes `gateway`).
- **Filing posts an internal note (11.38+).** Filing a received email is not a
  send: nobody is notified. Before 11.38 the wizard posted a "Discussion" and
  the record's followers, portal included, received the whole inbound email
  thirty seconds later through the deferred cron. The phone has behaved this
  way since 11.36. Callers that genuinely want to notify pass
  `subtype_xmlid="mail.mt_comment"`.

### Record followers in the desk composer (11.38+)
- A message written from a record also goes to its followers. That is not just
  one more copy: the composer groups everyone into a single email, so every
  copy carries the same `To:` header. The supplier reads the client's address,
  and the other way around.
- The composer now lists those followers as **removable tags**, ticked by
  default (`bf_abonnes_ids`). Untouched, an email goes out exactly as before;
  whoever you remove does not receive it and drops out of the `To:` header.
  They stay subscribed to the record. Adding someone there makes them a real
  recipient, in the `To:`.
- 🔴 It is a **blocklist**, not an allowlist. Only what was removed on screen is
  cut. An allowlist would cut anyone who subscribes BETWEEN opening the
  composer and sending, and a lost recipient looks exactly like a successful
  send. `bf_abonnes_initiaux_ids` holds the list as it was at opening; the
  difference between the two is the removal.
- A follower removed but also typed into To / Cc / Bcc still receives: the
  explicit gesture wins.
- The guard travels: `kwargs` of `_notify_thread`, so the deferred cron cannot
  hand back what was just removed, and `notification_parameters`, so a
  scheduled send keeps it.

### IMAP Browser RPC surface (3.5+)
The OWL client action calls these `@api.model` methods on `bf.email`. Each opens a fresh IMAP4_SSL session, performs the operation, and logs out — no long-lived connections.

- `imap_browser_get_folders()` — `LIST` + per-folder `STATUS (MESSAGES UNSEEN)`. Returns `[{name, has_children, noselect, total_count, unread_count}]`.
- `imap_browser_get_messages(folder, offset, limit)` — `SELECT readonly` + `UID SEARCH ALL` + `fetch_headers_bulk` (one round-trip for the page). Returns `{folder, messages: [{uid, date, from, sender_name, subject, message_id, seen, already_in_bf_email}], total, offset, limit}`. Dedups against existing `bf.email` rows by Message-ID in a single SQL query.
- `imap_browser_get_body(folder, uid, load_images=False)` — full `UID FETCH RFC822` for one UID; returns `{subject, from, to, date, body_html, blocked_images, images_reason, images_refused, already_in_bf_email, bf_email_id, message_id}`. The body is sanitized, then its remote images are parked under the same rules as the inbox (11.60.5+).
- `imap_browser_ingest(folder, uid)` — fetch + `_ingest_rfc822` (dedup-safe). Returns `{bf_email_id}`.
- `imap_browser_ingest_and_reroute(folder, uid)` — ingest + return an `act_window` action opening the Reroute wizard with the new row pre-loaded.
- `imap_browser_reply(folder, uid)` / `imap_browser_reply_all` / `imap_browser_forward` — ingest if needed, then return the composer action via `action_reply` / `action_reply_all` / `action_forward` on the resulting `bf.email`.
- `imap_browser_mark_handled(folder, uid)` — ingest + `action_archive` (sets `is_handled=True` and triggers the bilateral writeback to `Archives/{YYYY}`).
- `imap_browser_move(folder, uid, dst_folder)` — `COPY uid dst_folder` + `STORE +FLAGS \Deleted` + `EXPUNGE`. Refuses empty / identical destination. Does NOT touch `bf.email`.
- `imap_browser_move_to_trash(folder, uid)` — `COPY uid Trash` + `EXPUNGE`. Refuses when source is already `Trash/*`.

### Inbox RPC surface (9.0+)
The inbox client action calls these `@api.model` methods on `bf.email`. They stay in the current user's environment — no `sudo` anywhere — so record rules remain the authority and a colleague's mailbox can never surface.

- `inbox_get_folders()` — `[{key, label, icon, parent, selectable, count, unread_count}]`. A parent (`selectable: False`) sums its children.
- `inbox_get_messages(folder, offset, limit, search)` — `{folder, messages, total, offset, limit}`, newest first, page size capped at 500. Unknown or non-selectable folder keys raise.
- `inbox_get_body(email_id, load_images=False)` — sanitized `body_html_display` with remote images parked unless the reader's preference or allowed senders say otherwise, the `images_*` keys that draw the banner, headers and attachments; flips `new` → `read` for rows the user may actually write.
- `inbox_allow_remote_images(email_id, kind)` / `inbox_forget_remote_images(email_id)` (11.60.5+) — add the message's sender (`kind='sender'`) or domain (`'domain'`) to the caller's allowed list, or remove it and every domain that covers it. The message must be readable by the caller.
- `inbox_run_action(action, email_ids)` — named actions only, through `_INBOX_ACTIONS`: the method name comes from the browser, so the server decides what is nameable. Window actions returned here get an explicit `views` key, because `call_kw` — unlike `call_button` — never runs them through `clean_action()`, and without it the web client maps over `undefined` and the dialog silently never opens.
- `inbox_compose()` / `inbox_close_compose(shell_id)` — open the composer on a fresh unattached row, then adopt or delete that row when the dialog closes.
- `_inbox_imap_folder_defs()` / `_inbox_imap_counts(defs)` (11.1+) — build the IMAP subtree from each account's cached `LIST` and count its rows in two grouped queries. Neither opens a connection; `bf.email.account.get_imap_folders(force=False)` owns the cache and the refresh.
- `_inbox_folder_domain(key)` resolves `imapf:<account>:<folder>` and `imapacct:<account>` keys **without** going through `_inbox_folder_defs` (11.1+): the domain is needed on every folder click and every page, and routing it through discovery would put a cache refresh — so, one day in two, an IMAP round-trip — behind a click. Account ownership is verified against the caller, never inferred from the key.
- `bf.email.held.held_summary()` / `held_count()` / `held_decide(account_id, folder, decision)` (11.55+) — the "To decide" batches of the current user. `held_decide` checks that the account is the caller's and active; `add` queues the batch for the background ingestion, `ignore` remembers it.
- `inbox_sync_now()` — same work as the list view's *Synchroniser maintenant*, but returns only the notification text. `action_sync_now` ends with `next: {tag: reload}`, which reloads the whole web client and would throw away the open preview and selection.
- *Synchroniser maintenant* (11.64.1+) runs the IMAP mirror after ingestion, on the caller's own accounts only (`_mirror_own_accounts`, same guard as `_sync_own_accounts`): a message archived in Thunderbird or the webmail is marked handled on the click instead of at the next 5-minute mirror pass. One savepoint per account. The per-account body of `_cron_imap_mirror` lives in `_imap_mirror_account(account)`; the cron still walks every active account.

### The mirror's UID registry (11.96+)
The five-minute mirror used to ask the server, on every pass, for the header of every INBOX message that no row tracks. A mailbox nobody archives holds tens of thousands of them: measured on one, over three minutes per pass, on the single cron thread that also sends the mail. `bf.email.imap.index` now keeps, per account and per `UIDVALIDITY`, the Message-ID of each UID once read. The next pass resolves those UIDs in the database (raw SQL, one query) and reads from the server only the UIDs it has never seen: about 1 s per pass once the registry is filled, on a simulated 60,000-message mailbox.

- **A row born after its UID was read is still anchored**: the registry keeps the Message-ID, not a mere "already seen", and the lookup joins it against the owner's rows on every pass.
- **Filling in**: a mailbox never read before is filled by chunks of at most `bf_email.mirror_max_new_uids` UIDs per pass (5,000 by default, `0` = no cap), newest first. Until it is filled, the pass concludes no exit from the inbox and skips its second step, so a message not yet read can never be taken for one that left.
- **UIDVALIDITY** is read right after the `SELECT`. A new value rereads everything, and an entry under a stale value is never used, even when its pruning failed. A server that announces none gets no registry (the headers are read, as before).
- **Failures**: a refused `SEARCH` skips the pass (it used to read as an empty INBOX and mark every row in it handled); a failed `FETCH` or registry write costs a reread next time, never the pass.
- **One pass per mailbox at a time**: an advisory lock (`pg_try_advisory_xact_lock`) keyed on the account; the cron and *Synchroniser maintenant* skip a mailbox another transaction is already mirroring.
- **Privacy**: no group reads the registry through the ORM (access line with no right at all). It is emptied when the account is deactivated, points to another server, login or authentication mode, or is deleted, and a UID that left the INBOX leaves it on the next pass; each mirror pass also sweeps what inactive accounts left behind.

### A row handed over is handled in Odoo (11.96.1+)
"Assign to" (`user_id` changed by a rule or by the out-of-office pass) hands a row to a colleague and leaves it on the account holder's `account_id`. From 11.96.1 every path that acts on the mailbox checks who holds the row (`_bf_compte_du_proprietaire()`), not whose account it sits on:

- the INBOX mirror and the per-folder reconciliation no longer move, star or mark "Handled" a handed-over row from what the account holder does with their own copy, and the reconciliation and the ingestion no longer capture the same Message-ID again as a new row of the account holder;
- unsubscribing checks `check_access("write")` on the row and leaves from the account holder's address (read as superuser, login only);
- `raw_headers` and `raw_rfc822` are refused to any non-creation `write` outside the mail fetch (`_BF_CHAMPS_BRUTS`), since they decide unsubscribe, spam and `is_bulk`;
- iMIP notices, the spam report, the pop-ups and the browser extension no longer act on, or read, the account holder's account on the colleague's behalf.

### IMAP write-back sweep (9.0+)
`_cron_imap_writeback_sweep(dry_run=False)`, hourly. `_cron_imap_reconcile` and `_cron_imap_mirror` both run server → Odoo; this one closes the other direction. It reads the Message-IDs actually sitting in INBOX, resolves each owner's row, and replays `_imap_writeback_archive` on the ones already marked handled — covering both a write-back that failed on a transient error (nothing ever retried it) and any code path that sets `is_handled` without going through `action_archive`. Rows born from the chatter carry no `account_id` and would be skipped by the write-back; since the sweep has just observed their physical copy in that account's INBOX, it binds them to it first. Bounded by INBOX size, idempotent, and `dry_run=True` turns it into a plain gap report.

### IMAP write-back UID verification (11.1+)
`_imap_writeback_archive` used to trust the row's `imap_uid` whenever `imap_folder` said INBOX. A UID only means something **inside its own mailbox**: `UID COPY` aimed at an absent UID answers **`OK`** while copying nothing (RFC 3501 — UID commands silently ignore unknown UIDs), the `STORE \Deleted` that follows marks nothing, and the row then records an archive that never happened. Odoo says handled; the mail is still sitting in the real inbox. The COPY-status guard added in 6.7.0 cannot catch this case, because the server genuinely answers `OK`.

The fast path now verifies the UID (`UID FETCH … BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]`) before using it and falls back to the header search when it does not match, leaving an `INFO` line behind — there was no signal at all before. `_imap_writeback_restore` also stops inheriting the archive folder's UID when it cannot locate the message back in INBOX (the field is cleared instead), which is what minted those stale UIDs in the first place.

### Sweep across two mailboxes (11.2+)
`_cron_imap_writeback_sweep` resolves rows by `user_id`. One person can own two `bf.email.account` rows pointing at two different mailboxes, and an address delivered to both leaves **two physical copies** while a single `bf.email` row accounts for one of them. The sweep therefore sees, in account A's INBOX, a copy whose row follows account B — and used to hand the repair to `_imap_writeback_move`, which reconnects to the *row's* mailbox (B), finds nothing there, and returns. The message stayed in A's INBOX for good, replayed hourly with no effect and no log line.

`_imap_writeback_move(folder_template, account=…)` now acts in the mailbox **where the copy was observed**, using that mailbox's archive folder. ⚠️ The row is *not* rewritten in that case: its `imap_uid` / `imap_folder` describe its own copy, in its own mailbox, and overwriting them with a UID from elsewhere would mint exactly the stale UID the 11.1 guard exists to catch. The move leaves an `INFO` line naming both accounts.

### What a renamed or deleted IMAP folder does (11.3+)
`imap_folder` is written at ingestion, on archive and on restore, and **never** reconciled against what the server actually holds. So renaming or deleting a folder server-side costs nothing in content — subject, body, attachments and chatter live here, not there — and breaks only the pointer.

- Rows keep their old folder name for ever. They stay reachable through *Tous les courriels*, the category folders, search and their own form.
- The folder rail is built from the **union** of the server's `LIST` and the folder names the user's rows still cite; the latter carry a broken-chain icon and an "absent du serveur" tooltip, so the drift is visible rather than hidden.
- A restore whose source folder is gone (or whose message is no longer in it) now calls `_imap_forget_location()`: `imap_uid` and `imap_folder` are cleared, `imap_in_inbox` stays false. Before that, the row left *Traités* and entered no working list at all.
- Archiving toward a deleted archive folder **recreates it** (`ensure_folder`). Deleting the archive folder in the webmail does not stop the write-back.
- `_cron_imap_mirror` only walks rows with `imap_folder ilike 'INBOX'`, so a row pointing at a renamed folder is outside its reach by construction.

### One definition of "inbox" (11.3+)
It used to live in six copies — folder rail, mobile SQL filter, dashboard action, list-view search filter, window action domain, and the systray badge in JavaScript (`bf_email_systray`) — each carrying a comment asking the other five to stay in step. `bf.email._inbox_domain()` is now the source. The Python copies derive from it; the two that cannot are pinned by tests — the mobile SQL is compared to the domain **over the same rows** (not over its text), and the badge's JavaScript is read off disk and checked for every leaf.

### Messages sent from another mail client (11.54+)
The copy that lands in the IMAP `Sent` folder (Thunderbird, a phone) enters the inbox under the same rule as a message sent from Odoo: `_inbox_domain` takes lines whose `imap_folder` is `Sent` (`=ilike`, no wildcard), and a copy is born handled when its thread already is. Filing that copy on the server marks it handled: the IMAP mirror runs a third pass over `Sent`, only when there are unhandled copies to follow, and looks a vanished UID up by Message-ID before concluding. **Back to inbox** never copies one of our own messages into the server INBOX, whatever folder it was filed in (11.54.1): outgoing, or filed in the account's sent folder whatever its name. It forgets the stale location instead, so the line comes back through the unknown-location branch; a message you sent to yourself comes back in Odoo's inbox only. Upgrading from a version before 11.54.0 marks the existing Sent copies handled, so the inbox does not fill with months of old messages. ⚠️ Only a folder named exactly `Sent` is followed: the copies captured from a sent folder with another name (`[Gmail]/Sent Mail`, `Sent Items`) are born handled, as before. Since 11.98 the five-minute fetch reads that folder too (by its `\Sent` flag), so Gmail sends arrive within minutes instead of at the six-hour reconciliation; they are still born handled.

### A deactivated account leaves the work lists (11.53.1+)
Deactivating an IMAP account stops fetching **and** takes its mail out of the inbox, Unread, To reply, Unfiled, Snoozed, Follow-up, the badge, the phone and the dashboard counters (`_inbox_live_account_domain`). Nothing is written: reactivating the account brings the lines back, and Handled, Sent, All and the categories keep the history. Mail born in Odoo has no account and is unaffected. No action opens a connection to a deactivated account any more (`_ouvrir_imap()` refuses it).

### Recipient groups (11.21+)

Outlook-style distribution lists, inside the composer. A `bf.recipient.group`
carries hand-picked members plus an optional domain over `res.partner`; the two
are unioned, de-duplicated, and filtered down to active contacts that actually
have an address. The domain is evaluated with the reader's own rights, never
`sudo`, so a shared group is not a way to reach contacts you cannot see.

Each group owns a `res.partner` proxy **with no email address**. That is what
lets its name be typed into "To" like a distribution list, and it is also the
safety property: an expansion that failed to happen sends to nobody rather than
to a phantom address. The proxy is filtered out of `_search_display_name`
everywhere except under the `bf_show_recipient_groups` context flag the composer
sets.

Expansion runs from four places on purpose: the `onchange` (so the members
appear on screen while you write), the `partner_ids` and `partner_cc_ids`
computes (clearing a template resets them, and `bf_recipient_group_ids` is the
uncomputed memory that survives), and `_action_send_mail` as the last net for
callers that go through no screen. A cap, `recipient_group_max` (default 50),
applies per group **and** to the union; past `recipient_group_confirm_above`
(default 10) the composer warns, because one message is sent and every recipient
reads the others' addresses. Groups are refused outright in mass-mail mode.

Groups are personal and shareable: two record rules, one for read
(`owner OR shared`) and a narrower one for write (`owner`).

The feature ships disabled. `recipient_group_enabled` is written as `0` with
`noupdate` at install; set it to `1` to turn it on, and no later upgrade will
switch it back off.

### Mobile API (6.8+)
A REST/JSON surface under `/bf_email_management/mobile/v1/`, consumed by the **Odoo Inbox** Android app (the client is not part of this repository). Full contract in [MOBILE_API.md](MOBILE_API.md); the shape in brief:

- **Auth is a captured web login.** `auth/start` runs at `auth="user"`, so the browser goes through `/web/login` — password, SSO and MFA apply without the app reimplementing any of them. Since 11.36 it no longer emits anything on the GET: it validates the request and shows a **consent page** (account, device, access requested), and only the « Allow » POST to `auth/consent`, CSRF token included and every field re-validated, emits the single-use 3-minute code. Without that step, a third-party app declaring the same URL scheme could pair a device silently in a browser where the person is already signed in. The durable bearer token is only revealed at `auth/exchange`, over HTTPS. **No password route is exposed.**
- **Conversations, not rows.** Threads fold on `thread_root_id`, with `id:<id>` for messages carrying no `References` chain. The aggregate runs in SQL and pages properly. The desktop's subject-prefix fallback is not reproduced — it would merge unrelated threads from the same correspondent.
- **Full client.** Read, search, reply / reply-all / forward, compose, archive (with the real IMAP write-back), snooze, plus the Odoo-side verbs: route into a record's chatter, spawn a task / ticket / lead / bill / invoice / expense.
- **Remote content blocked by default.** Bodies are the sanitized `body_html_display` with remote `<img src>` parked in `data-blocked-src` until the reader asks. `cid:` and `data:` sources are untouched.
- **Push over UnifiedPush (ntfy), no Google dependency.** One endpoint per device, registered against this module and `bf_sms_archive` independently; payloads are told apart by `type`. **Encrypted end to end since 11.36:** a device that hands its WebPush keys (`p256dh`, `auth`) to `register_push` receives RFC 8291 `aes128gcm` messages only, never clear text, so ntfy relays an opaque blob; a device without keys keeps the clear JSON.
- **What the phone sends goes to whom it is addressed (11.36+).** Filing a received email into a record from the phone imports it as an internal note, and a reply or new email written on the phone reaches the typed recipients (To, Cc) only, not the record's followers. Since 11.38 the desk composer files as an internal note too, and shows the record's followers as removable tags: ticked by default, so nothing changes unless you remove one.
- **Composer, second version (11.37+).** `/config` advertises `compose_api: 2`,
  the verified sending identities (`identities`, with the signature the send
  will add) and the recipient groups. `GET /reply/prepare` returns the
  recipients, subject and sending address of a reply, computed as they would be
  at send time but BEFORE writing anything, and without creating a contact
  record. `/reply` and `/compose` accept `bcc`, `subject` on a reply,
  `identity_id` and `scheduled_ms`; `GET /scheduled` lists what is queued and
  `POST /scheduled/unschedule` puts it back in drafts without losing anything.
  A reply sent without `identity_id` now leaves from the mailbox that received
  the message, as the desk does.
- **Spam reports from the phone (11.66+).** `POST /report/options` says what
  the gesture can offer on given emails (Junk folder, blocking, complaints and
  authorities by kind, phishing), and `POST /report` performs it through the
  same wizard as the desk (`bf.email.report.wizard`), with the same guards,
  replayed at the point of action. `/config` advertises `report_api: 1`.
- **Badges have their own cheap route (11.7+).** `GET /counts?grouped=` returns the mailbox counters alone, light enough to be re-read on every refresh; `grouped` (default true) also rides on `/mark_read`, `/handle` and `/snooze`. Without it the totals only came down when the screen opened, or inside the answer to a mutation made from the phone. `inbox_unread` (11.36) counts the unread of the inbox alone, which is what the tab badge shows; `counts.by_account` (11.36.1) repeats the totals per mailbox, and `config.accounts[].color` gives each mailbox its desk notification colour.
- **The heartbeat no longer fights its own route (11.77.3).** A device's
  `last_seen` is written on its own cursor, at most once a minute, AFTER the
  route and once its writes are flushed. A route that rewrote the device row
  (send quota, `/logout`, `/register_push`) holds it locked, and the heartbeat
  skips its turn instead of committing under the request's snapshot, which
  used to replay the first send after a quiet minute. Two overlapping calls
  from the same phone can still conflict, and Odoo replays the later one.
- **Push has an instance kill switch** — `ir.config_parameter` `bf_email.push_enabled`, default `"1"`. Clearing a device's `push_endpoint` does stop the push, but the app re-registers on its next launch and it all comes back; the parameter is the durable off. The in-Odoo notice has its own, separate switch — see *Arrival notice*.

`bf.email.mobile.device` holds the bearer tokens. Devices are minted only by the controller, in `sudo`, and are owner-scoped — see Security below.

### Tests (6.8+)
```bash
odoo -d <base> -u bf_email_management --test-enable --test-tags /bf_email_management
```
About 1,500 tests in `tests/`: device-token lifecycle, thread folding and filters, opening a thread, sending and its anti-duplicate guard, the four security boundaries, the routes under `HttpCase`, the inbox RPC surface (scope, action allow-list, `views` key), the IMAP write-back loop, the chatter indicator, and the arrival notice with its thirty-second cap.

⚠️ On a test bench, `--db-filter` **and** `--addons-path` are both mandatory: without the first, `HttpCase` requests land on another database; without the second (together with `ODOO_RC=/dev/null`) the module is not even found and the run reports "0 tests" with no error.

`tools/smoke_mobile_api.py <instance>` exercises a **live** instance after deployment, with an exit code. With `--token` it also checks that the contract's shape still matches what the Android app's models expect — the Kotlin tests' fixtures are frozen and would pass through a server-side drift.

## Security

### Mailbox isolation — the contract (11.2.1 spells it out in tests)
- A `bf.email` row is visible to its **owner** only (`bf_email_rule_owner`, `[('user_id','=',user.id)]`, granted to every internal user).
- Except to whoever carries **Gestion des courriels / Administrateur — tous les courriels** (`group_email_admin`), ticked on the user's own form: `bf_email_rule_admin_all` is `[(1,'=',1)]` **read-only** — `perm_write`, `perm_create` and `perm_unlink` are all False, so seeing everything is never editing or deleting anything.
- `bf.email.participant` (11.57+) follows its email: `[('email_id.user_id', '=', user.id)]` for internal users, read-all for `group_email_admin`, no write access for anyone (rows are written in SQL by `bf.email`). Without the rule, the table would tell any internal user who writes to whom in a colleague's mailbox.
- `bf.email.account` carries the IMAP password and has **no** admin rule at all — owner only, the email admin included. Do not add one.
- Owner scoping of the *screen* is separate from the record rule: the sidebar, the badge and `inbox_get_*` all pin `('user_id','=',uid)` explicitly. Without that an admin sees "99+" while sitting at inbox zero, counting everyone's mail in their own inbox.
- ⚠️ Any **public** method on `bf.email.account` is a `call_kw` door onto any account id — what protects it is what it touches, not the view it is reached from. `_get_imap_folders` / `_store_imap_folders` are private for that reason, and the latter also checks `write` access before its `sudo()`.
- **The write guards do not depend on an HTTP request (11.93.3+).** Odoo 18 serves XML-RPC and `/jsonrpc` without a request on the stack (`borrow_request` in `odoo.http.dispatch_rpc`), so a guard bounded to `request` let an external script with a user's API key through. The guard on the source message (a row may only point at a `mail.message` its user can read) and the guard on owner and record link now judge every call except the superuser and internal paths: crons run under a Python context variable (`models/chemin_interne.py`) that no RPC call can set.
- **A row only carries a mailbox of its owner (11.93.3+).** `account_id` set on create or write must belong to the row's owner, defaults included; `account_id`, `mail_message_id`, `res_model` and `res_id` take no default at all, and a missing owner is always the current user, never a default: a personal `ir.default` would otherwise reach rows created as superuser on the user's behalf. Every IMAP effect (filing on « Traité », rules, spam, restore, the star, the header reader) goes through `_bf_compte_du_proprietaire`: a row whose account is not a mailbox of its owner (a row handed over with « Confier à ») is handled in Odoo only, and nothing is written into anyone else's mailbox.



- **Per-user model (4.0+)**: each internal user manages their own `bf.email.account` rows and only sees their own `bf.email` / `bf.email.rule` records. No admin bypass — even a superuser browsing through the UI honours the per-owner `ir.rule` (raw SQL queries in the dashboard also include an explicit `user_id` predicate).
- **Account credentials** (host / login / password) live on the `bf.email.account` row. The `ir.rule` `[('user_id', '=', user.id)]` makes them readable only by the owner.
- **Menu badge** for unread count.
- Re-routing wizard **and** the *Guess & import* bulk wizard validate `check_access_rights("write")` and `check_access_rule("write")` on the target record before posting into its chatter (the bulk path posts through a `sudo` proxy, so the user-level check is explicit — 5.7+).
- **IMAP command hardening (5.7+)** — `imaplib` does not validate its arguments, so every folder name, UID and header value interpolated into an IMAP command is escaped/validated through `bf_email_imap.imap_quote_mailbox` / `imap_uid_token` / `imap_reject_crlf`. CR/LF are rejected outright, so a crafted Message-ID, folder name or UID cannot inject a second command into the authenticated session.
- **No raw email HTML rendered with active content (5.7+)** — inbound HTML is stored raw (`body_html`, only NUL-stripped) but the form Body tab renders a sanitized projection (`body_html_display` = `html_sanitize(body_html)`) and the IMAP-browser preview field is `sanitize=True`. `body_html` is kept raw only for the reply/forward builders, which `html_sanitize` at their own use sites. The OWL browser preview additionally renders inside a scriptless sandboxed `<iframe>`.
- **Mobile devices are outside the admin zone (6.8+)** — `bf.email.mobile.device` stores live bearer tokens, so `group_email_admin` gets no read-all rule on it, the same reasoning that removed `bf.email.account` from the admin zone in 6.0. `device_token` and `pending_code` additionally carry `groups="group_email_admin"` to stay out of ordinary RPC reads, and no group has create rights — only the `auth/start` controller mints devices, in `sudo`. Mobile writes also refuse rows owned by another user: the owner rule alone would not stop an admin's phone from archiving somebody else's inbox, since the admin rule grants read on every mailbox.
- **Mobile redirect allowlist (6.8+)** — `auth/start` only redirects to a scheme listed in `bf_email_management.mobile_redirect_schemes`; anything else is a flat 400. Without it the route is an open redirect handing a live exchange code to an arbitrary URL. Registered UnifiedPush endpoints are checked against private/loopback/link-local resolution **at registration and again at send time**, since DNS can be repointed after the fact.
- **Wizards are owner-only (11.68.3+).** Each of the module's transient
  models (fourteen, then fifteen with `bf.email.imip.counter` in 11.81.3) carries a global `ir.rule` `[('create_uid', '=', user.id)]` on all four
  permissions: Odoo 18 applies no implicit creator restriction to transient
  models, and their ACL opens them to every employee, so a colleague could read
  another's form, IMAP password included. The upgrade empties those tables, the
  add-mailbox wizard clears its own author's stale rows itself, and the password
  leaves the row on every path that raises. The notice drop queue
  (`bf.email.depot`, 11.67.1) follows the same owner pattern, read-only for the
  email admin.
- All SQL uses parameterized placeholders.
- `sudo()` calls are scoped to cross-model display-name lookups, partner resolution by email, and the IMAP cron loop (which fetches each active account in admin context, then runs `_ingest_rfc822` via `with_user(account.user_id)` so created rows inherit the account owner's `user_id`).
- IMAP body preview in the OWL browser renders inside `<iframe sandbox="allow-same-origin">` — no `allow-scripts`, so JS embedded in inbound mail is neutralised.
- Drag-and-drop and `Supprimer (Trash)` only touch IMAP state via parameterised `UID COPY` / `UID STORE` / `EXPUNGE`. Refuses permanent delete from `Trash/*` (user must go through the IMAP webmail).

## License

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2029-01-02, this version converts automatically to
  **LGPL-3.0-or-later**.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Support

For support, please contact Blue Fox Inc. or open an issue in the repository.

---

Authored and maintained by Blue Fox Inc. AI coding assistants were used as productivity tools during development.
