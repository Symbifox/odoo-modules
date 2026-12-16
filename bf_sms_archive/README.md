# SMS & Calls for Odoo 18

A two-way SMS/MMS messaging and archiving module for Odoo 18. Send and receive live SMS/MMS through VOIP.ms from a built-in chat workspace, and import Android SMS/MMS backups and call history from [SMS Backup & Restore](https://www.synctech.com.au/sms-backup-restore/). Search conversations, browse call logs, link records to project tasks, export branded PDF reports, and manage confidential threads.

## Features

### Import & Deduplication
- **XML/ZIP import** -- Upload SMS Backup & Restore exports directly via wizard
- **Auto-detection** -- Automatically detects SMS exports (`<smses>`) vs call log exports (`<calls>`) and dispatches to the right parser
- **SMS + MMS support** -- Parses both `<sms>` and `<mms>` tags, extracts text and attachments from MMS parts
- **Call log support** -- Parses `<call>` tags with type (incoming, outgoing, missed, voicemail, rejected, blocked), duration, and presentation
- **Streaming parser** -- Uses `iterparse` for memory-efficient processing of large files (200 MB+)
- **SHA-256 deduplication** -- Hash of `phone|timestamp|body` (SMS) or `phone|timestamp|duration|type` (calls) prevents duplicate imports
- **Batch processing** -- Creates records in batches of 500 for performance
- **Auto-match contacts** -- Links threads to existing Odoo contacts by phone number after import. The last ten digits are compared on both sides, so a contact saved as "418 555-0101" is found. A thread is linked only when exactly ONE active contact carries the number (or the company whose main line it is), and only if the thread's owner can read that contact
- **Multi-file ZIP** -- ZIP archives containing both `sms-*.xml` and `calls-*.xml` are processed in a single import

### Conversations & Search
- **Thread grouping** -- Messages and calls grouped by normalized E.164 phone number
- **Unified thread** -- A single thread per contact shows both SMS and calls, with separate tabs
- **Full-text search** -- Search across all message bodies from the Messages list
- **Direction filtering** -- Filter by received, sent, or draft messages
- **Chronological view** -- Messages displayed in conversation order within threads
- **Contact linking** -- Manual or automatic linking to `res.partner` records
- **Number write-back (v18.0.5.10.0+)** -- Linking a thread to a contact writes the thread's number into that contact's **Mobile** field, so the number is reachable from the contact record and not just from the messenger. Never overwrites: a number already on file (in `mobile` **or** `phone`, in any format) is left alone, and a *different* mobile on file is kept, with a chatter note on the contact recording the SMS number instead. Creating a contact from an unknown number fills `mobile` (not `phone`) for the same reason.

### Call Log
- **Call type badges** -- Colour-coded badges: green (incoming), blue (outgoing), salmon (missed), yellow (voicemail), grey (rejected/blocked)
- **Duration display** -- Human-readable format: "45s", "2m 05s", "1h 23m 10s"
- **Integrated view** -- Call history visible in the thread form alongside SMS messages
- **Calls on the contact form** (v18.0.5.27.4+) -- A **Calls** smart button on the contact form (under **More** when the button bar is full) lists the calls of the contact and its employees, following the caller's access rules
- **Recording link** (`recording_url`) -- Nextcloud internal link to the audio file for VOIP.ms-sourced calls (set by the external `sync_voipms_recordings.py` sync job). File itself stays on Nextcloud so the Odoo filestore doesn't bloat.

### Dashboard
- **OWL component** -- Custom real-time dashboard built with Odoo Web Library (OWL)
- **KPI cards** -- Clickable cards for total messages, calls, contacts, and unmatched threads
- **Monthly trends** -- Stacked progress bars for SMS (received/sent) and calls (incoming/outgoing/missed) by month
- **Top 10 contacts** -- Interactive table ranked by total interactions (SMS + calls) within the selected period
- **Call statistics** -- Average duration, total talk time, longest call, missed rate with colour-coded thresholds
- **Date range filter** -- Filter all data by period: 3 months, 6 months, 1 year, 2 years, all time, or custom date range
- **Landing page** -- Dashboard is the default home screen when opening the module

### PDF Export
- **Branded PDF reports** -- iMessage-style chat bubbles with company branding
- **Dynamic colours** -- Reads brand colours from `res.company` fields (set via `bf_lexend` or defaults to Odoo purple/dark)
- **Company logo & name** -- Header and footer use the current company's logo and name
- **Emoji support** -- Supplementary plane emoji mapped to BMP equivalents for wkhtmltopdf, with embedded NotoEmoji font
- **HEIC/WEBP images** -- MMS images auto-converted to JPEG for PDF rendering via Pillow

### CSV & XML Export
- **CSV export** -- Download conversation as CSV (Date, Direction, Contact, Body, MMS)
- **XML export** -- Re-export in SMS Backup & Restore format for portability

### Shared lines (5.9+)
- **Per-user numbers** -- Every line (DID) has an owner; conversations held on it are that owner's data by default
- **Line sharing** -- Add colleagues to a line's `user_ids` and they can send from that number and read the messages held on it, without gaining access to the owner's other lines
- **Scoped to the line, not the thread** -- A thread is keyed by (phone, owner) and can mix lines: an imported history and a business exchange on a shared number may share one thread. A shared colleague reads only what actually travelled on the shared number; the messenger says how many messages are out of reach rather than pretending the conversation is complete
- **Read-only for guests** -- A shared colleague uses the line but cannot rename it, retarget its owner or regenerate its webhook token, and cannot take ownership of a thread, move it to another line or flip its confidentiality
- **Call log never shared** -- Calls carry no line (they come from the Android journal), so sharing a number gives no access to the owner's call history
- **Dashboard stays personal** -- Statistics are the owner's; a shared reader gets no volumes on messages they cannot read
- **Notifications follow the share** -- Bus, Web Push and mobile push reach every user of the line, not just the owner

### Message origin (5.9+)
- **Per-message line badge** -- As soon as the instance has more than one number, each bubble names the line the message travelled on, in small grey type next to the timestamp
- **Sender name on shared lines** -- An outgoing message written by a colleague shows who wrote it
- **Reply-line guard** -- When the selected send number differs from the one the last exchange used, the composer says so and offers a one-click switch

### Confidentiality
- **Hidden threads** -- Mark any conversation as "Confidentiel" to exclude it from MCP searches, default list views and line sharing
- **Owner-first security** -- Record rules scope data to its owner, widened only by an explicit line share
- **Manager override** -- `group_sms_manager` can access all data for administration

### Posting onto a record
- **Post to any record (5.8+)** -- Select messages or calls and post them as one consolidated chatter note. The destination is picked through [`bf_chatter_target`](../bf_chatter_target): a single search box over every chatter-bearing model, with no project and no object type to choose first. Before 5.8 the wizard asked for a project, then a task, and could reach nothing else.
- **Thread <> Task linking** -- Many2many relationship between conversations and project tasks. Linking the conversation and relaying its later messages are task-only by construction, so those two options appear only when the chosen destination *is* a task.
- **Auto-follow, several tasks (5.13+)** -- A conversation can be pinned to as many tasks as it concerns, and every subsequent message relays to each of their chatters. An archived task is skipped without being dropped from the list.
- **One message, several records (5.13+)** -- `sms.archive.link` records where each message or call was posted. The same SMS can be attached to two tasks, a task and a ticket, or anything else carrying a chatter; each destination gets its own note, and the message keeps the trace of all of them. Reposting the same selection to the same record refreshes the existing link instead of piling up duplicates.
- **Chips and undo (5.13+)** -- Every bubble in the messenger names the records it has already been posted to, with an inline picker to add another. Removing a link removes its chatter note too, but only when no other link still points at that note: a consolidated note covering five messages survives until the fifth is detached.
- **MCP tools** -- 9 tools for searching, browsing, and linking SMS and call data programmatically


### Names from personal address books (18.0.5.28.0+)
- **Unnamed threads take a name** -- With `bf_dav_server` installed, a thread that has no Odoo contact and no name takes the name its **owner's** personal address books (CardDAV: the books they own, then the ones shared with them) give to the number. Read at thread creation, again at the next message while the thread is still unnamed, and once for the existing threads when the module is upgraded. Nothing is copied into `res.partner`. An Odoo contact always wins, a name already on the thread is never replaced (the `(Unknown)` placeholder of a phone backup is not a name), and a number that two cards file under two different names names nobody. Without `bf_dav_server` nothing changes.
- **New-message suggestions (18.0.5.30.2+)** -- The "To:" field of a new message (web Messenger and the mobile `/contacts` route) suggests Odoo contacts that carry a number **and** the cards of the user's own and shared personal address books, each number once. Numbers are always strings: a contact without a number no longer showed "false" in the mobile app.

### Local delivery between two lines of the instance (18.0.5.29.0+)
- **Why** -- VoIP.ms answers `success`, with an id, to a text sent between two DIDs of the **same account**, and never delivers it: nothing reaches the recipient DID, no webhook fires, `getSMS` stays empty on the receiving side. The sender saw a message marked *sent*.
- **What happens now** -- When the recipient's number is the DID of an **active** line of the instance (normalized numbers are compared, not what was typed), VoIP.ms is not called. The outgoing message is archived as before, and the same body is delivered as **one** incoming message on the recipient's line through the ingestion path the VoIP.ms webhook uses: thread, unread count, bus, mobile push and contact matching behave as for a text really received. MMS parts follow.
- **What local delivery does not do** -- The recipient receives nothing in the VoIP.ms app and nothing through VoIP.ms's e-mail copy: only in Odoo and in the mobile app.
- **Refusals** -- A recipient line that is not enabled for SMS (or for MMS, for a message with media) makes the message `failed`, with a reason, and nothing is sent anywhere. If the local delivery itself breaks, nothing incoming remains and the outgoing message is `failed`: never a *sent* without its incoming twin. The error shown to the sender says nothing about the recipient's thread.
- **Attachment limits (18.0.5.30.1+)** -- A locally delivered MMS follows the limits of the mobile app: at most 3 attachments, 1 MB each, 2 MB in total, none empty or unreadable. Anything else is refused with a message before anything is archived, on either side. Messages to recipients outside the instance keep VoIP.ms's own limits.
- **One number, one line (18.0.5.30.1+)** -- Two lines can no longer carry the same number written differently (`5145550150` and `15145550150`): the normalized number is unique, archived lines included. **Sync lines from VoIP.ms** finds an existing line by that normalized number, archived lines included, instead of the exact text typed. A database that already holds two lines with the same normalized number does not get the constraint (Odoo logs that it could not add it): merge or renumber those lines, then upgrade again.
- **Refusal reasons in the web Messenger (18.0.5.30.1+)** -- A refused send shows its reason (for instance *Attachment too large (max 1 MB).*) instead of *Odoo Server Error*.
- **Unchanged** -- A recipient outside the instance, or an archived line, goes through VoIP.ms exactly as before. Locally delivered messages carry a `local-...` identifier that cannot collide with a VoIP.ms id, so the `getSMS` poller never touches them.

### VoIP.ms webhook: answer in time, ignore an unfilled `{MEDIA}` (18.0.5.30.0+)
- **Why** -- VoIP.ms drops the callback after 5 seconds, counts it as failed and replays it in a batch later that evening, with `media={MEDIA}` left unreplaced. The webhook ingested the message at once, then pushed it to every device of the line's owner before answering; with a few dozen Web Push subscriptions served one after the other, that took longer than 5 seconds.
- **Push after commit, outside the request** -- Device pushes (UnifiedPush first, then Web Push) now leave after the transaction is committed, in a thread of their own with its own cursor. The webhook answers `ok` without waiting for them; the Odoo bus (web interface) stays immediate. One push per message, none for a transaction that was rolled back. If the process dies between the commit and the send, that push is lost, as it already was. Local delivery goes through the same path.
- **Unfilled template token** -- A media value of the form `{UPPERCASE}` announces nothing and is ignored: the replayed text is a plain SMS, not a "Media" message with an empty part. Any other value that is not a downloadable public URL is still kept as a text part, on purpose, so that an announced media is never lost silently.
- **Repair** -- The upgrade turns back into SMS the messages already ingested that way (webhook batch, flagged MMS, a single text part without file whose text is exactly `{MEDIA}`): the part is removed, `is_mms` reset, nothing else.
- **Not addressed here** -- Stale Web Push subscriptions still pile up per user and are still served one by one; they no longer delay the answer, only the last browsers of the list. Set `bf_sms_archive.public_base_url` to the final host (a redirect costs a round trip inside the 5 seconds), then run "Configure webhook" on each line again: VoIP.ms keeps the address it was given.

### Messaging in a panel from the systray (18.0.5.31.0+)
- **What changes** -- The SMS button of the top bar opens messaging in a panel over the current screen, which stays in place, like the Emails button of [`bf_email_systray`](../bf_email_systray). The panel is anchored top right, sized in percent of the window (40 to 100), resized by its bottom-left handle, and remembers its size per browser. Its header offers "Open full page" and, once resized, "Reset to the default size".
- **Choosing** -- The small arrow next to the button opens a menu: open in a panel, open full page, and "Always in a panel" / "Always full page". That choice, like the panel size, is kept in the browser per user (on a shared computer, the next person does not inherit it) and prevails over the database default, set in SMS settings > Systray button (mode and starting size, bounded to 40-100 % when saved; an emptied size falls back to 85). After the upgrade the button opens a panel on every database by default.
- **Escape** -- In a field (message being typed, search), the first Escape leaves the field and the second closes the panel: a new conversation's text, attachments and searches are not kept anywhere. The "Post to a record" dialog closes first; the pickers built into the messenger (task picker, link to a contact, attach a bubble) are not dialogs, so once the field is left, Escape closes the whole panel.
- **Where it does not open** -- On a phone-sized screen the button opens full page, as before; the SMS PWA keeps its own entry. When the Messaging page is already on screen, the button does nothing in panel mode (a second messenger over it would beep and notify twice). Opening a contact or a task from the panel navigates and closes the panel.
- **Drafts saved as you type** -- A thread's draft is saved on each keystroke and comes back when the thread is reopened, in the panel or full page. Until now it was saved only when switching to another thread: the messenger defined `onComposeInput` twice, and the second definition (copying the text only) replaced the one that saved it, so leaving the page lost what was being typed. Nothing is saved while another thread is loading, so a draft never moves from one thread to another. Drafts live in the browser, per user: on a shared computer, the next person does not see an unsent text of a shared line. Drafts saved before this version did not say whose they were; they are removed when the messenger opens.
- **Narrow panel** -- Under about 760 px of panel width, the thread column narrows (240 px, then 190 px under 560 px) so the conversation keeps room.
- **Not shared** -- The frame is a copy of `bf_email_systray`'s, on purpose: `bf_sms_archive` still installs without `bf_email_management`.

### Companies (18.0.5.33.0+)
- **A line belongs to a company** -- New lines take their owner's main company (in the web client, when that company is not selected, the first selected company the owner has; otherwise the form says which company to select); an SMS manager can change it on the line form. Conversations take the company of their origin line; messages take the company of the line they travelled on, MMS attachments and message links that of their message. All follow the line when it changes company. A local delivery between two lines carries the company of the line it reaches. The company of a conversation, message, attachment or link cannot be written directly outside sudo mode (code running with `sudo()`, such as the webhook, ingestion and sending, is not checked): it is changed on the line.
- **Messages without a line stay without a company** -- An imported Android archive has no line: its messages have no company and show whatever company is selected, still under the owner rules, even inside a conversation opened on a line. A conversation imported without a line gets a company when its first live text gives it a line; its older messages keep none.
- **The company switcher filters SMS like the rest of Odoo** -- Multi-company rules are global: an SMS manager, whose own rule is unrestricted, only sees the selected companies too. A conversation shows when it has no company, when its company is selected, or when one of its messages belongs to a selected company (the same contact texting two numbers of two companies); messages without a company never make a conversation of an unselected company show by themselves. Inside a conversation, each person only sees the messages they may read. Messaging, its badges, previews, hidden message notes, the systray summary, "Mark as read" and "Mark all as read" only count and touch what is visible, for the owner as for a shared user; Messaging does not list a conversation in which the reader can read nothing under the current selection, and nobody, SMS managers included, opens or marks as read by its id a conversation that the selection hides. The sending lines and the SMS dashboard follow the selection too: the dashboard counts a message only inside a visible conversation, like its conversation count and top contacts (calls carry no company and stay counted). A message arriving for an unselected company neither beeps nor pops up in Messaging (the real-time payload carries its company).
- **Sync from VoIP.ms (18.0.5.34.1+)** -- Looks for existing lines across all companies. A line of a company the manager does not see is left as it is, neither recreated nor changed, and the log counts it; before, the sync tried to recreate it and stopped on the unique number.
- **Importing a backup** -- Runs under all the companies of the user, whatever is selected: existing conversations and duplicates are found across companies.
- **Mobile app and XML-RPC** -- They send no company selection, so they see all the companies of the user, as before.
- **Who can use a line** -- The owner and the shared users must have the line's company (the form only offers them, and a constraint refuses the others); nobody sends from a line of a company they do not have, managers included. Outside sudo mode, a conversation can only be put on a line its owner can use (its company follows the line), and its line cannot be removed. Creating a line in a company the user does not have says so; a company the user has but has not selected says to select it.
- **What does not follow the switcher** -- Web Push and mobile app notifications, modules that watch SMS on the server side, the automatic relay of a conversation to a task, and the "Linked SMS" counter of a task stay global. Removing a company from a user is not guarded (the constraint lives on the line): the conversations of that company's lines then disappear from their view. The call log, which carries no line, is not touched.
- **Upgrade** -- A pre-migration fills the companies in SQL: owner's main company on every line, then conversations, messages (their line's only), attachments and links.
- **Management views follow the switcher (18.0.5.34.0+)** -- In the conversation list and form, "Unread" and "Messages" (the columns, the bold rows, the "Unread" filter and the "Messages" button) count only the messages you can read under the selected companies, like Messaging. They are computed when displayed, so these two columns no longer sort; the stored totals of the whole conversation (`unread_count`, `message_count`) remain for the code, labelled "(whole thread)".

### Recipient suggestions (18.0.5.34.1+)
- **Accents do not push a name to the end** -- When typing in "To:", contacts and address book cards are sorted without accents before the list is cut: "Éric" ranks with the E, even on a database in the C collation. Each source reads at most 500 matches, in the database's order, before sorting: past 500 matches, type a few more letters.

## Installation

### Dependencies

- Odoo 18 Community or Enterprise
- Python: `defusedxml` (required for safe XML parsing)
- Python: `pillow-heif` (optional, for HEIC image conversion in MMS)
- Odoo modules: `base`, `mail`, `project`, `bf_onboarding_base`, `bf_chatter_target`
- Optional: `bf_lexend` -- Provides Lexend font and brand colour settings. Without it, reports use system-ui font and default Odoo colours.
- Optional: [`bf_dav_server`](../bf_dav_server) -- Unnamed threads take their name from the owner's personal address books, and new-message suggestions include their cards (no manifest dependency: detected at run time). With it, the bridge [`bf_sms_dav`](../bf_sms_dav) installs by itself: names follow the cards live, and "Add to an address book" joins Messaging; [`bf_softphone_dav`](../bf_softphone_dav) does the same for the phone keypad of [`bf_softphone`](../bf_softphone).

### Install via CLI

```bash
# Stop Odoo first
docker stop my-odoo

# Install the module
docker compose run --rm my-odoo odoo -d my-database \
    -i bf_sms_archive --stop-after-init --no-http

# Restart
docker start my-odoo
```

### Post-Install

1. Go to **Settings > Users** and assign the **Archive SMS & Appels > Utilisateur SMS** or **Gestionnaire SMS** group
2. The **Archive SMS & Appels** app appears in the main menu
3. (Optional) Install `bf_lexend` for Lexend font and custom brand colours in PDF reports

## Usage

### Importing SMS

1. Export from **SMS Backup & Restore** on Android (XML or ZIP format)
2. Open **Archive SMS & Appels > Importer**
3. Upload the file and click **Importer**
4. Results show: messages processed, created, duplicates skipped, threads, contacts matched

Re-importing the same file is safe -- duplicates are detected by hash and skipped.

### Importing Call Logs

1. Export call history from **SMS Backup & Restore** on Android (`calls-*.xml`)
2. Open **Archive SMS & Appels > Importer**
3. Upload the file -- the wizard auto-detects the call log format
4. Results show: calls processed, created, duplicates skipped, threads, contacts matched

ZIP files containing both SMS and call log XML files are imported in a single pass.

### Managing Conversations

- **Archive SMS & Appels > Conversations** -- Browse all threads, sorted by last message date
- Click a thread to see all messages and calls in separate tabs
- Use the **Lier au contact Odoo** button to match a thread to a contact
- Toggle **Confidentiel** to hide a thread from MCP searches

### Browsing Call Logs

- **Archive SMS & Appels > Journal d'appels** -- Browse all calls with type badges and duration
- Filter by type (incoming, outgoing, missed, voicemail), date range, or contact
- Graph and pivot views show call volume trends by month and type

### Exporting

- **PDF** -- Click **Imprimer** on a thread for a branded PDF with chat bubbles
- **CSV** -- Click **Exporter CSV** for a spreadsheet-friendly format
- **XML** -- Click **Exporter XML** for SMS Backup & Restore compatible format

### Posting onto a record

**From a thread:**
- Open the **Taches liees** tab and add project tasks

**From messages or calls:**
- Select them in the list and use **Action -> Poster sur une fiche**. Search the destination by name, by number, by a shorthand (`task:22299`) or by pasting an Odoo URL; the wizard previews the note before it is posted.
- Linking the conversation and relaying later messages are offered only when the destination is a task. Ticking "follow" ADDS that task to the list rather than replacing what was there.

**From a single bubble (5.13+):**
- In the messenger, the chips under a message name where it has already gone. The **+** beside them opens a picker over every chatter-bearing model; the **x** on a chip undoes that attachment.
- A task's form shows an "SMS rattaches" counter beside "Conversations". The two answer different questions: the first counts messages posted on that task, the second the conversations attached to it, and they rarely agree.
- The conversation form gains a "Rattachements" tab listing which message went where, and the app gains a "Rattachements" menu over the whole registry.

### MCP Tools

When `HAS_SMS_ARCHIVE=true` is set in the org `.env`, 9 tools are available:

| Tool | Description |
|------|-------------|
| `sms_list_threads` | List conversation threads (excludes hidden by default) |
| `sms_get_thread` | View full conversation with optional date range filter |
| `sms_get_thread_by_phone` | Find a thread by phone number |
| `sms_search_messages` | Full-text search with phone, direction, date filters |
| `sms_import_backup` | Import XML/ZIP from server filesystem path (auto-detects SMS vs calls) |
| `sms_link_thread_to_task` | Link a thread to a project task |
| `call_list_calls` | List call log entries with phone, type, and date filters |
| `call_get_calls_for_thread` | View call history for a conversation thread |
| `call_search_calls` | Search calls by contact, type, minimum duration, date range |

## Data Model

### Core Models

| Model | Description |
|-------|-------------|
| `sms.archive.thread` | Conversation thread (one per phone number per owner) -- shared by SMS and calls |
| `sms.archive.message` | Individual SMS/MMS message |
| `sms.archive.mms.part` | MMS attachment (image, video, audio) linked to a message |
| `call.archive.call` | Individual call log entry |
| `sms.archive.link` | Where a message or call was posted (destination + the chatter note it produced) |
| `sms.archive.dashboard` | Dashboard data aggregation (no table, SQL queries) |
| `sms.archive.import.wizard` | TransientModel for file upload and import |

### sms.archive.thread

| Field | Type | Description |
|-------|------|-------------|
| `phone_normalized` | Char (indexed, unique with owner) | E.164 normalized phone number |
| `phone_raw` | Char | Original number from XML |
| `contact_name` | Char | Last known name from backup |
| `partner_id` | Many2one (`res.partner`) | Linked Odoo contact |
| `owner_id` | Many2one (`res.users`) | Data owner (current user) |
| `line_id` | Many2one (`sms.archive.line`, indexed) | Line the conversation opened on -- drives sharing |
| `is_hidden` | Boolean | Exclude from MCP searches |
| `task_ids` | Many2many (`project.task`) | Linked project tasks |
| `message_count` | Integer (computed, stored) | Number of messages |
| `last_message_date` | Datetime (computed, stored) | Most recent message timestamp |
| `last_message_preview` | Char (computed, stored) | First 100 chars of last message |
| `call_count` | Integer (computed, stored) | Number of calls |
| `last_call_date` | Datetime (computed, stored) | Most recent call timestamp |

### sms.archive.message

| Field | Type | Description |
|-------|------|-------------|
| `thread_id` | Many2one (`sms.archive.thread`) | Parent conversation |
| `message_hash` | Char(64) (indexed, unique) | SHA-256 dedup key |
| `direction` | Selection (`in`/`out`/`draft`) | Message direction |
| `body` | Text | Message content |
| `date_sent` | Datetime (indexed) | Send/receive timestamp |
| `date_sent_ms` | Char | Raw millisecond timestamp from XML |
| `is_mms` | Boolean | Whether this was an MMS |
| `contact_name` | Char | Contact name from backup |
| `owner_id` | Many2one (related, stored) | Owner via thread |
| `line_id` | Many2one (`sms.archive.line`) | Line the message travelled on (live messages) |
| `sent_by_id` | Many2one (`res.users`) | Who actually wrote an outgoing message (shared lines) |
| `import_batch_id` | Char | Backup set identifier |
| `mms_part_ids` | One2many (`sms.archive.mms.part`) | MMS attachments |

### call.archive.call

| Field | Type | Description |
|-------|------|-------------|
| `thread_id` | Many2one (`sms.archive.thread`) | Parent conversation |
| `call_hash` | Char(64) (indexed, unique) | SHA-256 dedup key |
| `call_type` | Selection | `incoming`, `outgoing`, `missed`, `voicemail`, `rejected`, `blocked` |
| `date` | Datetime (indexed) | Call timestamp |
| `date_ms` | Char | Raw millisecond timestamp from XML |
| `duration` | Integer | Call duration in seconds |
| `duration_display` | Char (computed, stored) | Human-readable duration |
| `contact_name` | Char | Contact name from backup |
| `owner_id` | Many2one (related, stored) | Owner via thread |
| `import_batch_id` | Char | Backup set identifier |
| `presentation` | Selection | `allowed`, `restricted`, `unknown`, `payphone` |
| `recording_url` | Char | Nextcloud internal link to audio file (VOIP.ms sync) |

### sms.archive.mms.part

| Field | Type | Description |
|-------|------|-------------|
| `message_id` | Many2one (`sms.archive.message`) | Parent message |
| `content_type` | Char | MIME type (image/jpeg, image/heic, etc.) |
| `filename` | Char | Original filename |
| `is_image` | Boolean (computed) | Whether this part is an image |
| `attachment_id` | Many2one (`ir.attachment`) | Stored binary data |

## Branding

The PDF report reads brand colours from `res.company`:

| Field | Default | Description |
|-------|---------|-------------|
| `report_brand_primary` | `#714B67` (Odoo purple) | Accent colour (banner label, sent bubbles, accent bar) |
| `report_brand_dark` | `#212529` (Bootstrap dark) | Dark background (banner) |

These fields are provided by the `bf_lexend` module. If `bf_lexend` is not installed, the defaults above are used. The Lexend font CSS is also conditionally loaded only when `bf_lexend` is present -- otherwise the report falls back to `system-ui, sans-serif`.

## Security

### Groups

| Group | Access |
|-------|--------|
| **Utilisateur SMS** (`group_sms_user`) | Read/write/create own data only. No delete. |
| **Gestionnaire SMS** (`group_sms_manager`) | Full CRUD on all data. Inherits user group. |

### Record Rules

For the user group:

| Model | User rule |
|-------|-----------|
| `sms.archive.thread` | `owner_id = user.id`, or the thread's `line_id` is shared with the reader and the thread is not confidential |
| `sms.archive.message` | `owner_id = user.id`, or **the message's own `line_id`** is shared with the reader and its thread is not confidential |
| `sms.archive.mms.part` | Follows its message's line |
| `call.archive.call` | `owner_id = user.id` only -- calls carry no line |
| `sms.archive.line` | Readable by owner and shared users; writable, creatable and deletable by the owner alone (two rules split by permission) |

Message access is deliberately scoped by the **message's** line rather than the thread's. Scoping by thread would hand a colleague the owner's whole imported history the moment an archived contact texted the shared number. `sms.archive.thread.write()` additionally refuses `owner_id`, `line_id` and `is_hidden` changes from anyone but the owner (or a manager), so a shared reader cannot promote themselves. Manager group has `[(1, '=', 1)]` (unrestricted).

Since 18.0.5.33.0, a **global** multi-company rule (`company_id` empty or in the selected companies) applies on top of these to lines, conversations, messages, MMS attachments and message links, for every group, managers included. The conversation rule also opens a conversation that holds a message of a selected company; a partial index on `sms_archive_message (company_id, thread_id)` serves that sub-query. Since 18.0.5.34.0 the rule reads that through `message_company_ids`, a non-stored field (system group only) whose search is the former `message_ids.company_id` sub-query and whose value is one query per batch of conversations: written on `message_ids.company_id`, Odoo evaluated the rule in Python, message by message, each time a conversation was read (from tenths of a second to several seconds per list page on large volumes). Same meaning, nothing stored, nothing to keep in sync.

### Privacy Considerations

- All data is scoped per-user via `owner_id`; the only cross-user path is a line share, which is deliberate, visible on the line form and limited to non-confidential threads
- Sharing a line shares the messages held **on that line**, including those that predate the share -- the line form says so before you save. It does not share the rest of the thread, the call log, or the dashboard
- Residual boundary: on a mixed thread, the backend thread list still shows owner-scoped aggregates (`message_count`, `last_message_date`) to a shared reader. The messenger recomputes preview and unread counts per reader; the backend list does not. No message body is exposed there
- Phone numbers are PII -- acceptable risk for self-hosted personal instance
- No SMS or call content is written to Odoo logs (only IDs and counts)
- VOIP.ms API credentials are read from `ir.config_parameter` (never hardcoded) and
  redacted from any error message; the method whitelist blocks anything outside
  read + messaging + callback-config calls
- Data is included in standard Odoo backups (DB + filestore)
- Names from personal address books: a personal book is only ever read for the thread's **owner** (their own books and the ones shared with them), and the name is only written on a thread that its owner alone reads. A thread that the co-users of a shared line can read is left unnamed (a confidential thread stays hidden from them, so it is named), opening a conversation on someone else's line never triggers the lookup, and neither does creating a thread on someone else's behalf: otherwise a colleague could read another person's address book one number at a time. Residual boundary: the name is stored on the thread, so an SMS manager, who reads every thread, reads it too, and it stays on the thread if the line is shared later (sharing a line shares its history, names included). The same holds when a thread named while only its owner read it becomes readable by others: a thread imported without a line that a first incoming text puts on a shared line, or a confidential thread whose owner clears the flag; its co-users then read the name, never the messages of the owner's other lines (the name taken from a phone backup already behaved this way)

### Public HTTP endpoints

Everything the phone talks to is declared `auth="public"` — bar `…/auth/start` and
`…/auth/consent`, which are `auth="user"` on purpose — because none of it rides an Odoo session.
That is the routing declaration, not the access model: each request carries its
own secret and is refused without it.

| Endpoint | Auth | Purpose |
|----------|------|---------|
| `POST /bf_sms_archive/api/ingest` | `Authorization: Bearer <device token>` | Live push from the Android companion app (`sms.archive.device`) |
| `GET/POST /bf_sms_archive/api/voipms/sms` | `?token=<per-line webhook token>` | VOIP.ms SMS/MMS URL Callback (inbound messages) |
| `/bf_sms_archive/mobile/v1/*` (the whole mobile API: threads, conversation, send, contacts, push registration…) | `Authorization: Bearer <device token>` | The companion app's read/write surface |

Three routes of that mobile API are the pairing path and therefore carry no
token yet: `GET …/ping` returns liveness and no data; `POST …/login` is the
legacy password path, capped per IP and per login, answering with a **uniform**
failure so it cannot be used as a credential oracle, and refusing outright any
account that `/web/login` would ask for a second factor (TOTP app, emailed code
required by policy, protected account), with the same 401 as a wrong
password; `POST …/auth/exchange` trades a one-time pairing code for a device
token and requires the PKCE verifier. The recommended path is
`…/auth/start`, which delegates to `/web/login` and therefore inherits SSO and
the second factor.

Three more routes are public metadata the platform must read while signed out:
`/bf_sms_archive/push-sw.js` and `/bf_sms_archive/manifest.webmanifest` (Web
Push service worker and PWA manifest), and `/.well-known/assetlinks.json`
(Android Digital Asset Links, so the app can claim its own HTTPS links).

The webhook callback URL embeds the line's secret token (VOIP.ms offers no signature),
so the URL must be treated as a secret and kept out of access logs. Inbound MMS media
URLs are fetched only when they resolve to **public** hosts (private/loopback/link-local
and cloud-metadata addresses are blocked — anti-SSRF), with no redirects and a streamed
size cap. Outbound calls go only to `https://voip.ms/api/v1/rest.php`.

### Outbound network calls

- VOIP.ms REST API (`sendSMS`/`sendMMS`/`getSMS`/`getDIDsInfo`/`setSMS`) for live messaging
- Inbound MMS media downloads from public hosts only (SSRF-guarded)

## Menu Structure

```
Archive SMS & Appels
|-- Tableau de bord       (OWL dashboard with KPIs, trends, top contacts, date filter)
|-- Conversations         (thread list, "Visibles" filter active by default)
|-- Journal d'appels      (call log list with type badges and duration)
|-- Rechercher            (all messages, full-text search)
+-- Importer              (upload XML/ZIP wizard, auto-detects SMS vs calls)
```

## Phone Normalization

The import wizard normalizes phone numbers for consistent thread grouping:

| Input | Normalized |
|-------|-----------|
| `+15555555555` | `+15555555555` (unchanged) |
| `5555555555` | `+15555555555` (10-digit NA -> +1 prefix) |
| `15555555555` | `+15555555555` (11-digit starting with 1) |
| `864674` | `+864674` (short codes preserved) |

## Live Sync (continuous import)

Beyond the manual wizard, the module can ingest backups continuously through two
scheduled crons. **Both ship inactive by default** — they run against
deployment-specific paths and credentials, so the operator must configure them
first, then activate the crons under **Settings > Technical > Scheduled Actions**.

### Nextcloud folder watcher (`ir_cron_sms_nc_watch`, every 15 min)

Polls a Nextcloud folder over WebDAV for new `*.xml` / `*.zip` exports, imports
them, then files each processed source into a `done/`, `failed/`, or
`too_large/` subfolder. Files larger than 200 MB are stream-downloaded and
auto-split into ~80 MB chunks before per-chunk import (resume-safe; hash dedup
keeps it idempotent).

Nextcloud credentials are read from the environment:
`NC_SMS_WATCH_URL`, `NC_SMS_WATCH_USER`, `NC_SMS_WATCH_PASSWORD`, falling back to
`NC_URL`, `NC_USER`, `NC_PASSWORD`.

### Disk inbox import (`ir_cron_sms_disk_import`, every 10 min)

Imports `*.xml` / `*.zip` files dropped into an on-host bind-mount inbox
(set by `ir.config_parameter` `bf_sms_archive.disk_inbox_path`, default
`/mnt/sms-inbox`, mapped via your `docker-compose` volume). This path
bypasses the 1 GB form-upload limit — copy large exports in via `scp`. Processed
files are moved to `done/` (success) or `failed/` (errors).

### Configuration parameters

| Key | Default | Role |
|-----|---------|------|
| `bf_sms_archive.nc_watch_path` | *(empty placeholder)* | Nextcloud folder to watch (e.g. `/Backups/SMS/Live`). **Must be set** before activating the watch cron; an empty value makes the cron a no-op. |
| `bf_sms_archive.nc_watch_user_id` | `1` (placeholder) | Odoo user ID that will own messages imported by the watch cron. Set to the intended internal user. |

## Live Android sync (v18.0.2.0.0+)

The companion app **bf-sms-relay** (separate repo) pushes SMS, MMS, and call log entries to this module continuously, replacing manual XML import.

### Endpoint

```
POST <odoo_base_url>/bf_sms_archive/api/ingest
Authorization: Bearer <device_token>
Content-Type: application/json
```

Limits: `entries: <= 1000`, payload `<= 50 MB`.

### Authentication

Each Android device is represented by a `sms.archive.device` record (manager-only). The record carries:

- `name` — human label (e.g. "Pixel 8")
- `owner_id` — the `res.users` to whom received entries are imputed
- `api_token` — opaque 32-byte urlsafe secret; regenerated via the "Régénérer le token" button (immediately invalidates the previous one)
- `last_sync_at`, `last_sync_count`, `total_received` — server-side stats

The token is stored on a field with `groups="bf_sms_archive.group_sms_manager"` so only managers can read it.

### Payload format

```json
{
  "device_id": "pixel-8",
  "entries": [
    {
      "kind": "sms",
      "phone": "+15145551234",
      "direction": "in",
      "body": "Hello",
      "date_ms": "1731234567890",
      "contact_name": "Marc Lemay",
      "is_mms": false
    },
    {
      "kind": "sms",
      "phone": "+15145551234",
      "direction": "out",
      "body": "Photo!",
      "date_ms": "1731234600000",
      "is_mms": true,
      "parts": [
        {"content_type": "image/jpeg", "filename": "IMG_001.jpg", "data_b64": "/9j/4AAQ..."},
        {"content_type": "text/plain", "text": "Photo!"}
      ]
    },
    {
      "kind": "call",
      "phone": "+15145551234",
      "call_type": "outgoing",
      "duration": 125,
      "date_ms": "1731234999000",
      "presentation": "allowed"
    }
  ]
}
```

`kind` accepts `sms` or `call`. SMS `direction` is `in`/`out`/`draft`. Call `call_type` is one of `incoming`, `outgoing`, `missed`, `voicemail`, `rejected`, `blocked`.

### Response

```json
{
  "created": 7,
  "duplicates": 2,
  "errors": 0,
  "error_details": []
}
```

Status codes: `200` on success (even if some entries failed — see `errors`), `400` on malformed payload, `401` on bad token, `413` on oversize payload.

### Dedup

The same SHA-256 hashing used by the XML import is applied — re-posting the same entry is safe and counts as a duplicate. The hash key is:

- SMS: `phone_normalized | date_ms | body`
- Call: `phone_normalized | date_ms | duration | call_type`

### Smoke test

```bash
TOKEN=...
curl -X POST https://odoo.example.com/bf_sms_archive/api/ingest \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"entries":[{"kind":"sms","phone":"+15145551234","direction":"in","body":"smoke test","date_ms":"1731234567890"}]}'
```

### Companion Android app

`bf-sms-relay` (LGPL-3, F-Droid-friendly): foreground service when charging (30s tick), WorkManager when on battery (15 min tick), BroadcastReceiver for incoming SMS (real-time). Distribution: signed APK direct, not Play Store (READ_SMS / READ_CALL_LOG are blocked by Play policy).

## Languages (18.0.5.27.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. Each text is written in the language of whoever will read it. A chatter note left by a user's action (SMS, calls, a number written back to a contact) follows that user; a note relayed without a session (webhook, poller) follows the owner of the line, not the process that relays it. Push notifications (UnifiedPush, FCM, Web Push) follow the user who receives them, and a paired device is named in its owner's language. Errors, action names, the CSV export and the import summary follow the user who acts. The token-authenticated mobile API answers in the language of the device's owner, whatever language the phone announces.

### Interface language (18.0.5.27.1)

The web app manifest (`/bf_sms_archive/manifest.webmanifest`) gives its name, description and `lang` in the language of the request, so a user set to English installs the app as "*company name* SMS messaging" rather than under the French name. Errors raised by the VOIP.ms transport (method not allowed, missing API credentials, failed call, unexpected status) follow the user who calls. `i18n/fr.po`, which users set to another French, such as French (France), read instead of `fr_CA.po`, held only a handful of terms; it is now regenerated from `fr_CA.po`.

## Changelog

### Version 18.0.5.34.1

- Recipient suggestions are cut after their accent-insensitive sort, contacts and address book
  cards alike: on a database in the C collation, "Éric" was cut after "Zoé". The VoIP.ms line
  sync looks for lines outside the record rules and leaves a line of a company the manager does
  not see as it is, instead of stopping on `UNIQUE(did)`. A thread name taken from address books
  no longer depends on the physical order of the table.

### Version 18.0.5.34.0

- "Unread" and "Messages" in the conversation list and form follow the company switcher, like
  Messaging; these two columns no longer sort. The conversation multi-company rule keeps its
  meaning and reads `message_company_ids` instead of `message_ids.company_id`, which Odoo
  evaluated in Python message by message on every read. The upgrade installs the optional
  softphone address-book bridge [`bf_softphone_dav`](../bf_softphone_dav) where `bf_softphone`
  and `bf_dav_server` are installed and the addons path carries the bridge; when both are
  installed and the bridge is missing, a warning says so once.

### Version 18.0.5.33.0

- **Companies.** A line belongs to a company, and its conversations, messages, MMS attachments and
  message links follow it; global multi-company rules make the company switcher filter Messaging,
  the dashboard and the systray, SMS managers included. Messages without a line (imported archives)
  stay without a company. A pre-migration fills the companies in SQL. See the "Companies" section.

### Version 18.0.5.32.0

- The upgrade installs the optional address-book bridge [`bf_sms_dav`](../bf_sms_dav) where
  `bf_dav_server` is installed and the addons path carries the bridge. Without it, nothing
  happens.

### Version 18.0.5.31.0

- The SMS button of the systray opens messaging in a resizable panel (or full page, per user and
  per browser; database default in SMS settings). A thread's draft is saved as you type, per user;
  drafts saved before, which did not say whose they were, are removed. See "Messaging in a panel
  from the systray".

### Version 18.0.5.30.2

- New-message suggestions include the cards of the user's personal address books, each number
  once, and contacts without a number no longer take the place of those that have one; the mobile
  `/contacts` route always returns numbers as strings.

### Version 18.0.5.30.1

- A locally delivered MMS follows the mobile app's attachment limits and is refused before
  anything is archived; two lines can no longer carry the same normalized number, and "Sync lines
  from VoIP.ms" finds lines by that number; the web Messenger shows why a send was refused.

### Version 18.0.5.30.0

- The VoIP.ms webhook answers without waiting for device pushes, which leave after the commit in a
  thread of their own; an unfilled `{MEDIA}` token is no longer taken for a media, and the upgrade
  repairs the messages already ingested that way. See "VoIP.ms webhook".

### Version 18.0.5.29.0

- A text between two lines of the instance is delivered locally instead of through VoIP.ms, which
  answered `success` and never delivered it. See "Local delivery between two lines of the instance".

### Version 18.0.5.28.0

- Threads without a contact take their name from the owner's personal address books
  (`bf_dav_server`, optional). See "Names from personal address books".

### Version 18.0.5.27.9

- **Change:** each wizard is readable by its author only. See the
  "Wizards are owner-scoped" section.

### Version 18.0.5.27.6

- Importing MMS works again for a SMS user who is not a SMS manager. Since Odoo 18.0.20261124 the
  core checks write access on the target record when only an attachment's `res_id` changes; the
  wizard pointed each MMS attachment at its part after creating both, and that step was refused
  and swallowed, leaving the image detached. The wizard now attaches it with elevated rights, on
  a part the user has just created with their own; it grants no write access on MMS parts.
- An MMS part that fails no longer leaves an orphan attachment behind, and the import summary
  counts it as not imported.

### Version 18.0.5.27.3

- **Fix:** in the Messenger, the search box of a message's "Link to a record"
  picker no longer clears itself while you type. Below two characters it
  reset the typed text along with the suggestions, so only a paste of two or
  more characters ever reached the search. A slow search answer no longer
  overwrites the results of a more recent one.

### Version 18.0.5.27.1

- The web app manifest and the VOIP.ms transport errors follow the reader's language, and `i18n/fr.po` is regenerated from `fr_CA.po`. See the Languages section.

### Version 18.0.5.27.0

- **Source language.** Labels and messages are written in English; the French ships in `i18n/fr_CA.po`. Notes, push notifications and mobile API errors are written in their reader's language. See the Languages section.

### Version 18.0.5.26.1

- The SMS button of the systray no longer holds the web client back: the
  group check and the unread count run after the first paint instead of inside
  `onWillStart`, and the bus subscriptions are released in `onWillDestroy`,
  also when the component is destroyed before being mounted.

### Version 18.0.5.26.0

- **SECURITY:** an archived SMS no longer changes outside the superuser. The
  write rule opens a shared line's messages to its co-users so they can mark
  them read; a co-user could also rewrite a message's body. Content fields
  (body, direction, dates, hash, line, owner, sender, delivery state) are now
  frozen; `is_read` and the contact name stay writable.
- **SECURITY:** outside the superuser, a message is only created in one's own
  conversations (the import of one's own backup). A co-user of a shared line
  could create a complete, back-dated "received" SMS in the owner's thread.
  MMS parts follow: users can no longer edit a part, and only add one to their
  own messages.
- **SECURITY:** a Web Push subscription is no longer taken over by its
  endpoint alone. Moving it to another user requires the same keys (the case
  of a shared browser switching sessions), and `push_subscribe` now tells the
  client when it was refused. A deactivated subscription can be reactivated
  (the endpoint's unique constraint used to refuse it).
- **Fix:** the deduplication hash is unique per conversation
  (`UNIQUE(thread_id, message_hash)`), no longer per database. The same SMS
  received by two people was swallowed for the second one, who got the first
  one's message back, and the Android import failed with a UniqueViolation.
  A replayed duplicate neither creates nor unarchives a conversation.

### Version 18.0.5.24.1

- **PRIVACY:** three log lines no longer carry a correspondent's phone number:
  the two lines written when copying a thread's number onto its contact is
  skipped (insufficient rights) or fails, and the debug line written when the
  automatic contact match fails. They name the thread ID instead.

### Version 18.0.5.24.0

- **NEW:** `GET /mobile/v1/config` returns `org_tz`, the organisation's time
  zone, so Symbifox Mobile can show the organisation's time when the phone is
  in another zone. It is read from `bf_timezone.default_tz` (as a plain
  parameter, without a dependency on that module), falling back to the
  company's contact time zone; a name pytz does not know returns `""`, and the
  app then shows nothing rather than a wrong time.

### Version 18.0.5.27.4

- A call thread is linked to its contact even when the contact form carries a formatted number
  ("418 555-0101"); the previous `ilike` on ten digits never found it.
- Linking requires exactly one active contact for the number (or the company whose main line it
  is). Archived contacts are ignored, ambiguity is judged on all contacts (not only those the
  caller sees), and a contact the thread's owner cannot read is never linked. The import wizard
  follows the same rule.
- **Calls** smart button on the contact form; the count is computed per user.
- The upgrade links the threads left without a contact, keeping the name the thread already had.

### Version 18.0.5.23.2

- **SECURITY:** the Android relay bearer token (`sms.archive.device`) is checked
  against its owner at every use: it is refused while the owner is archived or
  is a portal/share user. Token storage is unchanged; reactivating the owner as
  an internal user makes the same token valid again.

### Version 18.0.5.23.1

- **SECURITY:** the legacy mobile password login (`POST /mobile/v1/login`) is
  refused whenever `/web/login` would require a second factor
  (`res.users._mfa_url()`: TOTP app, emailed code enforced by
  `auth_totp.policy`, API key of a protected account). The refusal is the same
  401 `invalid_credentials` as a wrong password (a TOTP refusal used to answer
  403, which confirmed the password), with `auth_start` pointing to pairing
  through `/web/login`.

### Version 18.0.5.23.0

- **NEW:** offline replay on `POST /mobile/v1/send`. The optional JSON key
  `client_uuid` (one per message, resent on every retry by the app's offline
  queue) makes the send idempotent: the call that creates the message records a
  receipt (`sms.archive.mobile.receipt`, unique per user and identifier) in the
  same transaction, and a retry returns the original answer as is, plus
  `"replay": true`, without calling VOIP.ms again. A failed delivery is a
  result (200, receipt recorded); 400/404 errors record nothing; a value that
  is not a UUID answers 400 `invalid_client_uuid`. Concurrent retries wait for
  the first call; receipts are purged after 30 days. `/ping` announces
  `"idempotency": 1`. Without `client_uuid`, nothing changes.

### Version 18.0.5.22.0

- **SECURITY:** `action_send` on someone else's line follows the same rule as
  `start_conversation`: the caller never reaches, unarchives nor attaches
  another person's thread. When the owner's thread for that number exists but
  the caller cannot read it (private line, import, confidential), the caller
  gets their own thread for that number on that line, created if needed.
  `start_conversation` now returns that thread instead of refusing, so nothing
  about the other thread is exposed. A normal send on a shared thread is
  unchanged.

### Version 18.0.5.21.0

- **SECURITY:** a message is only created in a thread the user can write, on a
  line the user can read, and never changes thread outside superuser. No module
  path moves a message.
- **SECURITY:** `start_conversation` on someone else's line only reaches
  threads the caller can already read; it never unarchives nor attaches
  another person's thread.
- **SECURITY:** `last_message_preview` is computed per reader and no longer
  stored: it shows the last message the reader is allowed to read.

### Version 18.0.5.20.0

- **SECURITY:** a notification (bus, WebPush, UnifiedPush, FCM) follows the
  line the *message* travelled on, not the line of the thread. A thread is
  unique per (number, owner) and can mix a private and a shared line; the
  boundary is now the same as the read rule `sms_message_rule_user`.
- **SECURITY:** a push subscription cannot be reassigned to another user
  outside superuser.
- **SECURITY:** a message can only be moved to a thread the user can write to.
- **SECURITY:** CSV/XML exports are no longer attached to the thread: they
  carry everything their author can see, private lines included. The download
  itself is unchanged.
- **SECURITY:** `sms.archive.line.action_regenerate_token` checks for the line
  owner or an SMS manager; `sms.archive.device` token regeneration checks
  write access.
- Tests: `tests/test_isolation_menage.py`, `tests/test_isolation_adverse.py`.

### Version 18.0.5.18.0

Off-boarding kill switch for Symbifox Mobile.

- **NEW:** archiving a user sends a silent `wake` push to their paired phones.
  The push carries no wipe order: it only asks the app to call the server,
  whose 401 answer (the device token of an archived user is refused) makes the
  app erase what it stores. A forged push can therefore never wipe a phone.
- **NEW:** local expiry. `/ping` announces `wipe_after_days` (system parameter
  `bf_mobile.wipe_after_days`, default 30, `0` disables it; a missing or
  invalid value falls back to the default). The app erases its data on its own
  after that many days without a successful authenticated call, which covers a
  phone that stays offline.
- The wake push goes through the same guards as any other push (endpoint
  check, encryption).
- Tests: `tests/test_coupe_circuit.py`.

### Version 18.0.5.17.0 (catch-up entry covering 18.0.5.14.0 – 18.0.5.17.0)

Follow-up of the 2026-09-08 audit of the mobile app; pairs with Symbifox Mobile
2.42.0, older apps keep working.

- **SECURITY:** pairing goes through a consent page. `GET /auth/start` used to issue the
  pairing code and bounce straight back to the app's scheme, so a third-party app on
  the phone declaring that scheme could pair a device in a browser where the person is
  already signed in, without them seeing anything. The GET now validates the request
  and shows what is asked (account, device, access); only the "Allow" POST of
  `/auth/consent`, CSRF token included, issues the code, after revalidating everything.
  "Deny" returns `error=access_denied` to the app.
- **SECURITY:** device tokens are kept as SHA-256 fingerprints only. The clear token is
  handed to the app once and then sealed, so a database dump no longer yields a usable
  token; a migration fingerprints existing tokens without any re-pairing. Tokens expire
  after a long idle period, an archived user's phone is refused, a manager can no
  longer create a device or set a token for someone else, and the ntfy publishing
  token is only attached to endpoints on the configured ntfy host. `_resolve`
  also refuses a **share (portal) account**: a phone paired by someone who is
  not an internal user stops working after this upgrade, leaving only a line in
  the log.
- **SECURITY:** the push endpoint is checked against the anti-SSRF guard at
  every send, not only at registration, and the POST no longer follows
  redirects — a 30x could otherwise carry it, publishing token included, to a
  host that was never checked.
- **NEW:** encrypted push. `/register_push` accepts the WebPush subscription keys
  (`p256dh`, `auth`); a device that sent them gets its pushes encrypted (RFC 8291,
  `aes128gcm`, one ephemeral key per message) and never plaintext again. The answer
  states what the server encrypts (`webpush`, `webpush_types`), which `bf_softphone`
  extends with `call`. Two new fields on `sms.archive.mobile.device`, protected like
  the token and cleared with the endpoint. Without keys, the JSON leaves in clear as
  before.
- **CHANGED:** a call is not a conversation. A thread that only exists to carry a
  call's number is created archived, a call never brings an archived thread back to
  the inbox (only a message does), and the messenger no longer lists call-only
  threads. The call-log import now also matches archived threads, which the
  `UNIQUE(phone_normalized, owner_id)` constraint covers.
- **FIX:** `push_enabled` is read leniently (`1`, `true`, `yes`…). Saving the
  settings form writes `True`/`False`, which an exact comparison against `"1"`
  read as off, so push stopped without a word.
- **FIX:** `/logout` now clears the push endpoint too.

### Version 18.0.5.13.0

- **NEW:** `sms.archive.link` -- a per-message registry of where each SMS or call has
  been posted. A message can be attached to several records at once (two tasks, a task
  and a ticket, any model carrying a chatter), and the registry keeps the posted
  `mail.message` so an attachment can be undone. Before this, posting was a one-way
  copy: the note landed in the chatter and nothing on the message recorded where it
  went, so the same SMS on two tasks produced two notes that knew nothing of each other.
- **NEW:** Per-bubble chips and an inline picker in the messenger, searching across
  every chatter-bearing model through `bf_chatter_target` (a pasted Odoo URL,
  `task:22299`, `INV/2026/00017`). The selection-mode picker searches the same set
  instead of tasks only.
- **NEW:** "Undo" removes the chatter note along with the link, but only when no other
  link still points at that note. It needs write access on the destination; without it
  the link goes, the note stays, and the messenger says so.
- **NEW:** `project.task.sms_link_count` stat button, an `sms.archive.link` list and
  search view, a "Rattachements" tab on the conversation form and a menu entry.
- **CHANGE:** `sms.archive.thread.auto_post_task_id` (Many2one) becomes
  `auto_post_task_ids` (Many2many): a conversation relays its new messages to *every*
  listed task. The wizard's "follow" checkbox adds to that list instead of replacing it,
  so pinning a second file no longer silently unpins the first.
- **CHANGE:** `sms.archive.message._post_to_task()` becomes `_post_to_record()`, which
  takes any chatter-bearing record; the old name stays as a thin alias.
- **NEW RPC:** `messenger_post_to_target`, `messenger_search_targets`,
  `messenger_unlink_message`. `messenger_post_to_task` delegates to the first and keeps
  its old return shape, so a browser still holding a cached bundle keeps working.
- **FIX:** RPC returns key their link maps by *string* message id. Integer dictionary
  keys survive JSON-RPC but make XML-RPC fail at serialisation, and these entry points
  are called from both.
- **FIX (dark mode):** `.text-muted` inside the destination picker was Bootstrap's
  light-mode grey, measured at 1.23:1 against the raised dark background -- the group
  labels and the context line under each result were effectively invisible. Now 4.91:1.
  `!important` is required, because Bootstrap 5.3 declares `.text-muted` with it.
- **MIGRATION:** `post-migrate` copies each thread's former `auto_post_task_id` into the
  new relation and drops the old column. The link registry itself starts empty: nothing
  in the history says which message produced which chatter note, and inventing links
  from the existing notes would produce data nobody could check.

### Version 18.0.5.12.1

- **FIX:** archiving several conversations from the phone no longer loses some
  of them. Every authenticated mobile call rewrote the device's "last seen"
  inside the request transaction; two simultaneous calls from the same phone
  (archiving a selection is one request per thread) made PostgreSQL refuse the
  second one (`could not serialize access due to concurrent update`), which
  came back as a 500 and an undone gesture. The heartbeat now runs in its own
  cursor, at most once a minute, and a write conflict elsewhere in the request
  is handed back to Odoo, which replays the request.

### Version 18.0.5.12.0

- **SECURITY:** Device pairing now requires **PKCE** (`code_challenge` +
  `code_challenge_method=S256` on `/auth/start`, `code_verifier` on the
  exchange). A custom app scheme is not exclusive on Android: another
  application can declare the same scheme and receive the pairing code instead
  of yours. Without PKCE that intercepted code would be exchanged for a bearer
  token — that is, for someone's whole SMS mailbox. With it, a code intercepted
  from someone else's pairing is worth nothing: the exchange demands a verifier
  that never left the app that started that pairing, and the pending row is
  destroyed on a wrong one rather than left open to a second try.
  The redirect-scheme allowlist does not cover this: it closes the open
  redirect **server-side**, not the local interception of the code on the
  device. No grace period, deliberately: already-paired devices keep their
  token and never go through the exchange again, so only a *new* pairing
  started from an older APK breaks — loudly, with a readable reason.
- **FIX:** Every VOIP.ms API call now sends an explicit `User-Agent`. The
  provider answers `403` to `requests`' default one **before** checking
  credentials, so the same 403 comes back with a bogus password and with a
  user that does not exist. Without the header every call failed and the
  archive stopped in silence — it did, for seven weeks, before anyone noticed.
- **NEW:** `bf_sms_archive.push_enabled` (default `1`) switches native push
  off without uninstalling anything, mirroring the email side's own switch.
- **NEW:** `bf_assetlinks.extra_statements` carries additional Android
  Digital Asset Links statements as raw JSON. Only one route in an Odoo
  installation can serve `/.well-known/assetlinks.json`, so a second app has
  to go through this one; a setting beats a deployment. The content is checked
  for shape before being served — it must parse, and be an object or a list of
  objects — and anything else is logged and dropped rather than left to make
  the whole file unreadable to Android, which would silently cost the
  **existing** app its link verification. The check is structural, not
  semantic: a well-formed object that is not a valid statement still reaches
  the file.

### Version 18.0.5.11.1

- **NEW:** `POST /send` on the mobile API accepts `media` -- a list of `{filename, content_type, data_b64}` -- and hands it to `action_send`, which already knew how to turn it into a `sendMMS` call. Outbound MMS was reachable from the web messenger and from nowhere else; the phone could only send text. This is what lets the Android app receive a photo from the system share sheet and send it on as an MMS.
- **GUARD:** Attachments are validated before `action_send` sees them: at most three parts (the provider exposes `media1`..`media3`, and a fourth would be dropped **silently** -- message created, marked sent, one photo missing at the other end), 1 MB per part, 2 MB in total, base64 that actually decodes, a MIME type matching `type/subtype` before it reaches a `data:` URI, and a filename stripped of path separators.
- **GUARD:** An MMS on a line with `mms_enabled = False` is refused with a 400 before anything is created. `action_send` does ask the question, but inside its own `try`, so the `UserError` was caught, the message created anyway in `failed` state, and the route answered `ok` -- the caller would move on to the thread with a photo that looks sent and never left the device.
- **CHANGE:** A send with neither body nor attachment is refused (`empty_message`) instead of dispatching an empty SMS. A send with an attachment and no body is fine: a photo on its own is a whole message.
- **TESTS:** Nine unit tests on the attachment guard, six HTTP tests covering the send path end to end.

### Version 18.0.5.10.0

- **NEW:** Linking a conversation to a contact now writes the thread's number into that contact's **Mobile** field. Until now the link only taught the messenger a name: the number itself stayed unknown to the contact record, so it could not be found from anywhere else in Odoo and the next thread opened on it did not match on its own.
- **NEW:** A number already on file is recognised whatever its formatting -- `(514) 555-0101`, `514-555-0101` and `+15145550101` compare equal on their last ten digits, in `mobile` and in `phone` alike -- so an existing number is never duplicated.
- **NEW:** A contact whose Mobile already holds a *different* number keeps it. The thread's number goes to the contact's chatter as a note instead, for a human to arbitrate.
- **NEW:** Every write-back leaves a note in the contact's chatter, and the messenger raises a toast when it happens -- writing into someone's contact record should not be silent.
- **CHANGE:** Creating a contact from an unknown number fills `mobile` instead of `phone`: a number that exchanges text messages is a mobile.
- **CHANGE:** The write-back is a service, never a condition. It runs inside a savepoint and is skipped -- link intact, one log line -- when the user lacks write access to contacts or another module refuses the write.
- **FIX:** `views/project_task_views.xml` is declared in the manifest. The file shipped from 18.0.5.8.0 but was never loaded, so the **Conversations** stat button was missing from the task form.

### Version 18.0.5.9.0

- **NEW:** Shared lines -- `sms.archive.line.user_ids` lets several staff work one number. Shared users send from it and read the messages held on it; record rules on threads, messages and MMS parts were widened accordingly, and line write access stays with the owner.
- **NEW:** `sms.archive.thread.line_id` records the line a conversation opened on. It decides who the thread is shared with, and never switches on its own when a reply goes out on another line.
- **NEW:** Message origin in the messenger -- each bubble names its line (and, on a shared line, the colleague who wrote it) as soon as the instance has more than one number. New `sms.archive.message.sent_by_id` records who composed an outgoing message.
- **NEW:** Reply-line guard in the composer -- warns when the selected send number is not the one the last exchange used, with a one-click switch.
- **SEC:** Message access is scoped by the message's own line, not by its thread. A thread mixes lines, so thread-level scoping would have handed a colleague the owner's whole imported history the first time an archived contact texted the shared number. The call log stays owner-only for the same reason, and the dashboard remains the owner's view.
- **SEC:** `sms.archive.thread.write()` refuses `owner_id`, `line_id` and `is_hidden` from a shared reader -- write access on a shared thread is for marking read, pinning and archiving, not for taking it over.
- **CHANGE:** The messenger recomputes preview and unread counts under the reader's own rules, and tells a shared reader how many messages of the thread are held elsewhere. A shared line never becomes someone else's default send number.
- **MIGRATION:** `post-migrate` backfills `thread.line_id` from the most recent message carrying a line. Threads with no live message (imported archives) stay unlinked and owner-only.

### Version 18.0.5.5.5 (catch-up entry covering 18.0.5.5.3 – 18.0.5.5.5)

- **FIX:** GSM-7 segments are now budgeted in **UTF-8 bytes**, not characters. The VOIP.ms `sendSMS` length check counts bytes, so GSM-7 accented letters (`é è à ù ì ò ä ö ñ ü`…) cost 2 even though they fit in a single septet — a full 160-character segment containing a single accent (161 bytes) was rejected with `sms_toolong`, failing the whole message while shorter UCS-2 messages went through. Each character now costs `max(GSM-7 septets, UTF-8 bytes)`; pure-ASCII segments keep the full 160-character budget, and messages with accents split slightly earlier instead of being refused.
- **SEC:** The push-subscription endpoint registered from the mobile client is now validated with the module's anti-SSRF guard (public scheme + public address) before the server ever POSTs to it, and outbound media fetches pin the connection to a single resolved public IP, closing the DNS-rebind window between the safety check and the actual request.

### Version 18.0.3.7.0

- **FIX:** Outbound SMS no longer fail with the VOIP.ms `sms_toolong` error on messages that contain non-GSM-7 characters. Segmentation is now encoding-aware: 160 septets per SMS for GSM-7 text (the extension characters `^{}\[~]|€` counted as two), and 70 characters per SMS as soon as the body contains any character that forces UCS-2 encoding (lowercase `ç`, `œ`, curly quotes, `…`, accented capitals, emoji…). Every segment now fits inside a single SMS envelope, so long or accented messages are delivered instead of rejected.
- **NEW:** Smart MMS escalation — a message that would need more than one SMS is sent as a single MMS (on MMS-enabled lines) instead of several fragmented texts, with automatic fallback to segmented SMS if the MMS is refused. The threshold is configurable via the system parameter `bf_sms_archive.mms_escalation_min_segments` (default `2`; set below `2` to always split into SMS instead).
- **NEW:** The composer character counter is encoding-aware — it flags Unicode bodies (70 chars/SMS) and shows whether the message will go out as one MMS or as N SMS.
- **FIX:** The "Messagerie" chat workspace now honours the optional Symbifox dark mode (`bf_dark_mode`) — the conversation canvas, sidebar, message bubbles, composer and attachment chips adopt the dark palette instead of remaining light.

### Version 18.0.3.6.3

- **FIX:** The VOIP.ms transport enable flag (`bf_sms_archive.voipms_enabled`) is now read tolerantly (`1`/`true`/`yes`/`on`). A Boolean settings toggle is stored by Odoo as `"True"`/`"False"`, so the previous strict `== "1"` check silently disabled the transport whenever the Settings form was saved.

### Version 18.0.3.6.1

- **NEW (3.0+):** Live two-way SMS/MMS messaging over VOIP.ms — a built-in OWL "Messagerie" chat workspace (thread list + conversation), a systray unread badge, an autonomous VOIP.ms transport (`sms.archive.voipms`), a per-line inbound webhook (`/bf_sms_archive/api/voipms/sms?token=`), and a safety-net poll cron.
- **NEW:** Per-line DID inventory (`sms.archive.line`) with owner mapping, SMS/MMS capability flags and a regenerable webhook token; outbound send with MMS attachments, character/segment counter and per-thread draft persistence.
- **NEW:** Simple/Advanced display toggle in the messenger — a decluttered default (overflow `⋯` menus) or the full legacy toolbars.
- **NEW:** Settings field for the VOIP.ms account timezone (`bf_sms_archive.voipms_tz`, US/Eastern by default).
- **FIX:** Inbound/outbound timestamps now interpret VOIP.ms times in the account timezone (DST-aware) instead of UTC, so message times are correct in every viewer's timezone.
- **FIX:** Opening a conversation scrolls to the latest message; the systray badge clears in real time when messages are read.
- **CHANGE:** App renamed from "Archive SMS & Appels" to "SMS & Calls".

### Version 18.0.2.2.1

- **CHANGE:** Live-sync crons (`ir_cron_sms_nc_watch`, `ir_cron_sms_disk_import`) now ship **inactive** — activate them after configuring paths and credentials
- **CHANGE:** `nc_watch_path` and `nc_watch_user_id` reset to placeholder defaults; the operator must set them before use
- **DOC:** Documented the live-sync crons, their configuration parameters, and the `requests` Python dependency; added a `LICENSE` file

### Version 18.0.2.0.0

- **NEW:** Public REST endpoint `/bf_sms_archive/api/ingest` for live SMS/MMS/call ingestion from the companion Android app `bf-sms-relay`
- **NEW:** `sms.archive.device` model with per-device Bearer tokens (manager-only field, regenerable)
- **NEW:** `sms.archive.thread._get_or_create()`, `sms.archive.message._ingest_one()`, `sms.archive.mms.part._ingest_parts()`, `call.archive.call._ingest_one()` helper methods reusable by future ingestion sources
- **NEW:** Configuration > Appareils Android menu (manager group only)
- **NEW:** Nextcloud folder watcher ("live sync") -- `_cron_nc_watch_import` polls a configured Nextcloud folder over WebDAV and imports new XML/ZIP exports automatically, sorting processed sources into `done/`, `failed/`, and `too_large/`
- **NEW:** Nextcloud credentials read from the environment (`NC_SMS_WATCH_URL/USER/PASSWORD`, falling back to `NC_URL/USER/PASSWORD`)
- **NEW:** Config parameters `bf_sms_archive.nc_watch_path` and `bf_sms_archive.nc_watch_user_id`
- **NEW:** `requests` added to `external_dependencies`

### Version 18.0.1.5.0

- **NEW:** Disk-import cron (`ir_cron_sms_disk_import`) -- polls an on-host bind-mount inbox (`/mnt/sms-inbox`) every 10 minutes and imports XML/ZIP dropped there via `scp`, bypassing the 1 GB form-upload limit; new import button in the wizard
- **NEW:** Auto-split of oversized XML -- files larger than 200 MB are stream-downloaded and split into ~80 MB chunks (one complete `<smses>`/`<calls>` document each), imported chunk by chunk with per-chunk commit (resume-safe); hash dedup keeps it idempotent

### Version 18.0.1.3.1

- **CHANGE:** Threads ordered by `last_message_date desc nulls last, id desc` so threads with no recorded last-message date sort to the bottom of the list

### Version 18.0.1.3.0

- **NEW:** `recording_url` field on `call.archive.call` -- Nextcloud internal link to audio file for calls sourced from the VOIP.ms daily sync (from the VOIP.ms daily recording sync)
- **NEW:** Recording link shown in the call tree view (optional column) and on the call form
- **CHANGE:** Call records imported by VOIP.ms sync use `import_batch_id` prefixed with `voipms-` to distinguish from SMS Backup & Restore imports

### Version 18.0.1.2.0

- **NEW:** Call log import -- parses `calls-*.xml` from SMS Backup & Restore
- **NEW:** `call.archive.call` model with type, duration, presentation fields
- **NEW:** Auto-detection of SMS vs call log XML format in the import wizard
- **NEW:** Multi-file ZIP support -- import both SMS and call logs from a single ZIP
- **NEW:** Journal d'appels menu with list, form, search, graph, and pivot views
- **NEW:** Calls tab in thread form view with colour-coded type badges
- **NEW:** Call stat button (`fa-phone`) on thread form
- **NEW:** 3 MCP tools: `call_list_calls`, `call_get_calls_for_thread`, `call_search_calls`
- **NEW:** Chunked import script supports `calls-*.xml` files
- **NEW:** OWL dashboard with KPIs, monthly trends, top 10 contacts, call statistics
- **NEW:** Date range filter on dashboard (3m, 6m, 1y, 2y, all, custom)
- **NEW:** Dashboard as module landing page (sequence 1)
- **CHANGE:** App renamed from "Archive SMS" to "Archive SMS & Appels"
- **CHANGE:** `sms_import_backup` MCP tool now auto-detects and handles call logs

### Version 18.0.1.1.0

- **NEW:** PDF export with branded chat bubbles, company logo and name
- **NEW:** MMS support -- `sms.archive.mms.part` model for image/media attachments
- **NEW:** HEIC/WEBP -> JPEG conversion for PDF rendering (via Pillow)
- **NEW:** Emoji BMP mapping for wkhtmltopdf compatibility
- **NEW:** CSV and XML export actions
- **CHANGE:** Brand colours read from `res.company` (bf_lexend soft dependency)
- **CHANGE:** `bf_lexend` moved from hard to soft dependency

### Version 18.0.1.0.0

- **NEW:** Initial release -- Phase 1 MVP
- SMS + MMS import from SMS Backup & Restore XML/ZIP
- Thread and message models with owner-only security
- Confidential thread hiding (`is_hidden`)
- Auto-match contacts by phone number
- Post messages and calls onto any chatter-bearing record
- 6 MCP tools for search, browse, import, and task linking
- Full deduplication via SHA-256 hashing


## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `sms.archive.import.wizard`
- `sms.archive.post.to.task.wizard`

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
- **Change Date**: on 2028-12-14, this version converts automatically to
  **LGPL-3.0-or-later**.

---

<sub>Authored and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as productivity tools during development.</sub>

## Third-party assets

`static/fonts/NotoEmoji-Regular.ttf` is Noto Emoji, Copyright 2013 Google LLC, under the SIL Open Font License 1.1. See [`THIRD-PARTY.md`](THIRD-PARTY.md) for the full notice, including the fact that this is a static instance of the upstream variable font.
