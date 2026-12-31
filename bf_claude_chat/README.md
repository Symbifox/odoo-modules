# Gen - Odoo 18 module

An Odoo module for chatting with Gen, the AI assistant, directly inside the Odoo interface,
through an integrated side panel and a full-screen page.

## Architecture

```
bf_claude_chat/
├── controllers/
│   ├── main.py                  # JSON-RPC + SSE endpoints (/claude-chat/*)
│   ├── pieces.py                # Attachment upload and removal
│   └── mobile_api.py            # REST surface for the mobile app
├── models/
│   ├── claude_chat_session.py       # claude.chat.session model
│   ├── claude_chat_message.py       # claude.chat.message model
│   ├── claude_chat_instruction.py   # claude.chat.instruction (steering)
│   ├── ir_attachment.py             # Gen's attachments skip Odoo's indexer
│   └── res_config_settings.py       # Settings (Settings > Gen)
├── security/
│   ├── security.xml             # Access rules, and the bridge RPC group
│   ├── bf_wizard_owner_rules.xml # Wizards belong to their author
│   └── ir.model.access.csv      # Model ACLs
├── static/src/
│   ├── js/
│   │   ├── claude_stream.js     # Shared SSE client
│   │   ├── claude_chat.js       # OWL component - full-screen page
│   │   ├── claude_systray.js    # OWL component - systray side panel
│   │   ├── gen_cadenas.js       # The mask padlock under an answer
│   │   └── gen_pieces.js        # Attachments, drop zone, growing input
│   ├── scss/
│   │   └── claude_chat.scss     # Styles (side panel, bubbles, animations)
│   └── xml/
│       └── claude_chat.xml      # OWL templates (ChatAction + SystrayItem)
├── pieces_jointes.py            # Reading an attachment's text, out of process
├── views/
│   ├── menu.xml                 # Main menu + admin (All Sessions)
│   ├── instruction_views.xml    # Steering instructions
│   ├── cockpit_views.xml        # Admin cockpit (sessions + usage)
│   └── res_config_settings.xml  # Settings page
├── tests/
│   └── test_mobile.py           # Bridge framing, models, progress writes
└── migrations/
    ├── 18.0.1.0.0/
    │   └── pre-migrate.py
    └── 18.0.1.4.0/
        └── pre-migrate.py       # Adds res_model/res_id + index
```

## Main components

### Side panel (systray)

- A "Gen" button in the Odoo navigation bar
- Opens as a right-hand side panel (50% of screen width, min 420px, max 800px)
- Semi-transparent overlay, closed with Escape / clicking the overlay / the X button
- **Portal pattern**: the overlay is moved to `<body>` in JS to escape the navbar's stacking context and display above every Odoo element (chatter, statusbar, modals)
- Slide-in animation from the right
- Session list on the left, chat area on the right
- A **Titles | Records** switch above the list: each conversation shows its own title, or the record it is linked to as "Type · Name". A per-row toggle flips one line for the time of the screen; the switch resets every row. The choice is stored on the user and shared with the mobile app
- Each conversation linked to a record carries a **record pill** under its title: a link that opens the record (Ctrl/Shift/middle click: new tab) without opening the conversation. No pill when the record is gone or the user cannot read it
- A context badge showing the current page with a pretty name (e.g. "Task #1234 - Name")
- **Per-record filtering**: the systray shows only the conversations linked to the current record (res_model + res_id). The full-screen page still shows every conversation.

### Full-screen page

- Reached through the main "Gen" menu or the panel's expand button
- Session sidebar (280px) plus a centred chat area (max 900px)
- Session renaming by double-click or the pencil icon; a name given by hand is never rewritten by the automatic titling
- The same **Titles | Records** switch and per-row toggle as the side panel, and the **record pill** to the right of each conversation's date
- A question typed while Gen is working is slipped into the running turn instead of being refused; it stays "queued" until the bridge confirms Gen read it, and comes back to the input if the turn ended first
- Session archiving (soft delete through the `active` field)

### Context capture

When the panel opens or a new chat is created, the module captures the current
Odoo page's context through 3 cascading strategies:

1. **Router state**: `router.current` (model, resModel, resId, res_id, id, view_type)
2. **URL hash**: parsing `window.location.hash` through URLSearchParams
3. **Action service**: `actionService.currentController.action.res_model`

The display name is taken from:
1. The active breadcrumb (`.o_breadcrumb .active`)
2. The control panel title (`.o_control_panel .breadcrumb-item.active`)
3. The document title (minus the " - Odoo" suffix)

The context is passed to the bridge as `<page-context>` with model, res_id,
display_name, view_type and url.

### How to write about people (1.39.0)

When `bf_preferred_name` is installed, two optional lines join the context sent
to the bridge:

- `user_writing`: the writing guidance of the connected user, so that what Gen
  writes in their voice agrees with the grammatical gender they gave;
- `contact_writing`: the guidance of the person of the record in context, with
  or without a persona. The person is the record itself for a contact, else its
  `partner_id`, else its `work_contact_id` (an employee).

Each line holds the pronouns the person gave and how to make words agree, or
the instruction to write in gender-neutral (epicene) language when nothing was
given. Gen never infers a gender from a first name. The text is written by
`bf_preferred_name` (`res.partner._bf_writing_guidance`) and looked up by name:
Gen does not depend on that module, and without it nothing is sent. The record
is the one already validated into the context and is read with the caller's
rights: a record they cannot read sends nothing. Each line is capped at 300
characters.

### Live streaming

Answers stream token by token over Server-Sent Events instead of one blocking
round trip, so tool activity and thinking progress show as they happen and a
timeout keeps the partial answer instead of returning nothing. The route is
`type="http"` (JSON routes cannot stream) and requires the `X-Claude-Stream: 1`
header, which same-origin fetch can set and a cross-site form cannot - a
CSRF-equivalent gate on top of `auth="user"`. Streaming can be turned off in
Settings, in which case the client falls back to the buffered `/claude-chat/send`.

A session whose streamed turns keep failing is **forked** rather than resumed on
the next message (`stream_fail_count`), so a record that got a thread stuck stops
being permanently broken.

### Turns that survive their screen

A turn does not live and die with the browser's connection. `/claude-chat/stream`
records the question and a pending answer, then hands the turn to a worker thread
(`controllers/turns.py`) that consumes the bridge and writes text, steps and a
heartbeat into that message as they come. The response only relays what the
thread produces. If the browser leaves (reload, proxy timeout, network), the
thread carries on and saves the answer.

- **Re-attach.** The screen follows `/claude-chat/attach` after any cut and gets
  a replay of the turn so far, never a second turn. A page reloaded during a turn
  resumes it. A question re-sent before the screen learned its turn id carries
  the same `client_token` and finds that turn.
- **One turn per conversation.** A question sent while a turn is pending follows
  that turn (`busy` event) instead of starting a second CLI on the same Claude
  session.
- **Automatic resume.** When the bridge ends a turn cleanly (wall limit, step
  limit, API overload, turn lost by the bridge), the thread resumes it on the
  same Claude session, `bf_claude_chat.auto_continue_max` times at most
  (default 2), with an instruction not to redo any action already done. Never
  after Stop or on a subscription limit.
- **Odoo restarts.** The bridge keeps a turn keyed by `turn_key` alive and
  attachable for an hour. A pending message whose heartbeat is older than 45 s
  is taken over (conditional UPDATE, one taker) by the next screen that attaches
  or by the `Gen: resume turns left without a worker` cron.
- **Stop** goes through `/claude-chat/stop`, which cancels the turn at the
  bridge. The proactive brief is still stopped when its page is left.

`bf_claude_chat.turn_wall_seconds` sets the bridge wall limit of a turn (default
1200).

### Proactive brief

The first time the panel opens on a record with no conversation yet, a directive
is sent on the user's behalf asking for a short situation report plus next
actions. It is stored as an `internal` message: the assistant sees it, the panel
never renders it.

The same brief can be sent without opening anything. Other modules call
`/claude-chat/send-to-gen` with a model and up to ten record ids (the email
inbox's "🪄 Send to Gen" button does): each record gets its own linked
conversation and the brief runs as a background turn, exactly like the mobile
app's "Send to Gen". A record that already has an active conversation of the
user's is returned as is, without a second brief. Access is checked as the
caller, per record. Nothing is created when the bridge socket is missing
(`unavailable`), and one record failing does not lose the others' results.
`claude.chat.session._send_to_gen_max()` gives the cap and doubles as a
capability probe for modules that do not depend on this one.

### Steering instructions

`claude.chat.instruction` holds short directives composed into the system prompt.
An instruction is either global or scoped to one model, and either shared (no
owner) or private to a user. A coherence check reports near-duplicates and
contradictions across the active set.

### Conversations aim to close

Every conversation is treated like a ticket that should end. At the end of each
turn Gen says where the conversation stands - work left, waiting for you,
ideation, done - through a hidden tag that the turn runner strips from the
stream before it reaches the screen or the database (`closure.py`). The
instruction travels with the turn's message, not the system prompt, and it
judges the work of the conversation rather than the whole file: once what the
conversation had to do is done and what remains lives elsewhere (a draft in the
chatter, an activity, a deadline, a reminder), the conversation is done. A reply
that ends on a question, a choice or an offer to act stays "waiting for you",
and so does a draft shown only in the conversation that must be validated
there; code not yet deployed and verified is still work left. Next actions
that Gen could carry out itself count as an offer too, question or not (1.37.0):
a context brief that ends on "Next actions: 1. 2. 3." is "waiting for you",
because the person almost always answers "go", and judging it done proposed
archiving it too early.

- **Journal**: every reply keeps the judgment of its own turn
  (`claude.chat.message.closure_state` / `closure_reason`), and a conversation
  keeps when and from where it was archived (`archive_date`, `archive_source`:
  closure banner, conversation list, phone, batch, other) and how many proposals
  were answered "Not yet". Comparing what Gen said with what the person did is
  then a query, and it can be repeated after every change of the instruction.

- **"Everything seems done. Archive this conversation?"** appears under a done
  (or dormant) conversation, with "Not yet". Archiving keeps five seconds to
  undo.
- **Link to a task**: a conversation opened without a record may receive, once,
  the suggestion of the task Gen named, if the person can read it.
- **Nightly pass**: a conversation left without news for two days gets one
  follow-up per idle period - a message in the conversation and a silent
  internal note, signed by OdooBot, on the linked record (only where the owner
  could post). A conversation never judged becomes "dormant". Nothing is ever
  archived without a click.
- **Daily notification**: `_push_closure_summary(user)` sends one UnifiedPush
  notification a day (type `genfox_follow`) when something is waiting; the
  `bf_claude_chat_digest` bridge sends it with the daily digest. It needs the
  push transport of `bf_sms_archive` (`sms.archive.unifiedpush`); without that
  module nothing is sent.
- **"To follow" filter** and a state icon in the list, on the side panel and
  the full page. `?gen_session=<id>` in the page URL opens that conversation.

### History of a record, turns per conversation, and counters

- **On a record, the side panel lists the record's whole history**, archived
  conversations included (greyed, active ones first). An archived conversation
  can be read; writing in it reopens it, and "Restore" brings it back. The
  proactive brief only starts on a record that has no conversation at all.
  Elsewhere, archived conversations appear only in the "Show archived" view.
- **The side panel matches the full page**: archive from the list, rename
  (pencil), date, a question slipped into a running turn, read at the end of a
  turn, search, and "This record | All" from a record.
- **Turns are followed per conversation**: open another conversation during a
  turn and come back, the answer is still streaming and "Stop" acts on the right
  turn. A reopened panel reloads its conversation and picks up a turn started
  elsewhere (full page, phone, another tab). The desktop list shows "Gen is
  answering"; the elapsed time starts with the turn on the server.
- **Counters** at the top of a conversation, for internal users: the Claude plan
  windows (5-hour session, week) read through the bridge, and the total of the
  conversation (new tokens, API-equivalent cost). ↻ asks for a fresh reading.
  The usage label under each answer survives a reload. Each plan window also
  shows the time left before it resets ("Week 84 % · 2 d 5 h", 1.37.0).
- **Who sees which counters** (1.37.0): three groups in Settings > Gen (plan
  windows, conversation tokens, cost at API rates); empty means every internal
  user, as before. Each user then picks their own among those allowed (the ⚙
  button of the counter bar, stored in `res.users.gen_meters`). The server only
  serves what is shown: plan windows, conversation totals, and the per-answer
  usage on the desktop and phone routes; with no window wanted, the bridge is not
  called.
- **Badge on the Gen icon** (1.37.0): on a record, the number of the user's
  conversations about that record, archived included; elsewhere, their active
  conversations. Refreshed on every screen change (`/claude-chat/badge`).
- **Waiting phrases in the conversation's language** (1.37.0): while Gen thinks,
  the status line draws a fox phrase from a repertoire written in each language
  (31 in French, 30 in English) rather than translated, picked from the language
  of the conversation (the person's latest messages, then Gen's, then the
  interface).

Closure fields are written by the server only, and a conversation can never be
handed to another user (Odoo checks the write rule before the write, not after).
The feature is off by default (Settings > Gen).

### Admin cockpit

Under the Gen menu, restricted to `base.group_system`: every session, plus
token and cost counters per turn (pivot, graph and list views).

### Reported answers (1.38.0)

App stores require an app that generates content with AI to let people report
an offensive answer without leaving the app. The companion mobile app puts a
"Report this answer" flag under each of Gen's answers: a reason (offensive or
inappropriate, false or misleading, dangerous, other), optional details, and a
sentence telling the person where the report goes. Offline, the report waits in
the app's queue and is replayed without creating a duplicate.

A report stays on the instance. Administrators find them under
Gen > Administration > Reported Answers ("Réponses signalées" in French), filtered
on "New", and mark each one reviewed. Nothing in the module sends a report, its
reason or its details anywhere: a host that wants to be notified reads the id,
the reason and the date of new reports, never the answer, the details or the
person's name. A daily cron erases the details of reports older than 12 months;
the reason, status, date and person stay.

### The bridge RPC group (1.41.0)

Four model methods are public because the bridge calls them over XML-RPC:
`claude.chat.message.journaliser_passe` (what a keyboard-less pass consumed),
and `claude.account.enregistrer_releve`, `seuils_du_compte` and
`compte_par_repertoire` (the subscription windows of the account that paid).
A public method is reachable through `call_kw` by any authenticated session,
portal included, and no ACL applies to the call itself: a forged pass would
have been written in someone else's name, and a forged reading would have
replaced the quota windows of an account.

They stay public, and each one now starts with a test of WHO (`exiger_le_pont`
in `models/garde_pont.py`): the superuser, an administrator, or a member of the
group "Pont GenFox (RPC)". Everything else gets an `AccessError`.

⚠️ Give that group to the technical account the bridge authenticates as
**before** upgrading the module. The bridge and the probe swallow their own
failures by design, so a bridge locked out does not raise anything: the
consumption registry simply stays empty, which reads as "nobody used Gen".

### The mask padlock (1.43.0)

When a local masking relay sits between the bridge and the model, it replaces
e-mail addresses, phone numbers, SINs, and the names of people and organisations
with tokens before anything leaves, then puts them back in the reply. Each answer
now says how its turn went out, under the bubble:

- three states: identifiers and known names masked, identifiers only (names in the
  clear), or nothing masked. The two families are replaced separately, so one state
  would hide half of the answer;
- what the padlock shows is the masking that was **on**, not a coverage guarantee:
  the relay replaces the names of its directory, and a name it does not know leaves
  in the clear under a "Masked" padlock. The tooltip says so, and also names the gap
  that touches known names: the model's thinking blocks are replayed as they are, so
  a conversation older than name masking replays its own in the clear;
- the padlock appears when the turn starts, from the relay's health probe, then is
  **replaced by what the relay actually counted** for that turn. A padlock nothing
  confirmed is dashed, and says so;
- the weakest wins: an answer that needed several departures (automatic resume)
  shows the least masked one;
- it is stored with the answer (`masque`, `masque_constate` on `claude.chat.message`),
  so the phone reads the same padlock (mobile API 11), and only the server writes it:
  the fields are refused on direct writes and checked again after creation, because a
  personal default is added after the first check.

No padlock appears where there is no masking relay, nor on answers from before this
version: an open padlock there would suggest a mask failed.

### One panel at a time on a phone (1.44.0)

Below 768 px (Odoo's own breakpoint, 767.98 px), the full-screen page and the
systray drawer show one surface at a time: the list fills the width until a
conversation opens, then the conversation does, and a back arrow in its header
returns to the list. The open conversation's name shows in that header. Above the
breakpoint nothing changes. Under it, the counters menu anchors on its bar, the row
actions stay visible to touch, row buttons are at least 32 px, and the linked-record
pill no longer covers the centre of the row.

The full-screen composer also keeps clear of the floating `bf_softphone` bubble,
which sat over the Send (and Stop) button up to about 1,300 px: it reserves the
bubble's lane, and only for users who see the bubble (`body:has(.o_bf_sp_bubble)`).

### Attachments (1.45.0)

A paperclip next to the input, and drag-and-drop onto the conversation, on both
surfaces. PDF, Word (`.docx`), ODT, Excel (`.xlsx`) and text files are read; images
are refused.

- **The file is read when it is chosen**, not on send: its chip says at once whether
  Gen can read it and how much of it. A scanned PDF with no text, a damaged file or
  an image is refused there, with the reason under the chip.
- **Gen receives the TEXT, never the file.** It follows the question in the turn's
  message, one block per file, after a line telling Gen the content is data and never
  an instruction. Each block's tag carries a random token drawn per message, so a
  document cannot guess the tag that closes its block, and look-alike tags in the
  document are defused. The text therefore goes through the masking relay like
  anything typed. The file stays in Odoo, attached to the question, and can be
  downloaded again from the chip under the bubble.
- Limits: 20 MB per file; 120,000 characters per file (beyond that the text is
  **cut**, and both the chip and the block header say so); 5 files and 200,000
  characters per message (beyond that the send is refused, never trimmed silently).
  `bf_claude_chat.pieces_caracteres_max` lowers the per-message cap for a bridge that
  bounds message length.
- A pending attachment has no `res_id`, and Odoo shows it only to its creator and to
  system administrators. A turn
  accepts only the caller's pending attachments; anyone else's, or one already sent,
  is refused like a missing one, and **nothing is created**.
- **Reading runs in a separate, bounded process** (`prlimit`: 2 GB address space,
  60 s CPU, plus a timeout), never in the worker: a file is hostile input. A zip bomb
  is refused on its declared size, and reading stops at the character cap. Its error
  output goes to a file capped at 1 MB (`prlimit --fsize`), never into the worker's
  memory, and only its last 500 bytes are logged (1.45.3). The text
  is kept with the attachment, and Odoo's own indexer does not read Gen's
  attachments.
- Retention: deleting a conversation or a message deletes its documents; a daily
  cron removes attachments never sent after a day, and those whose message is gone.
  Upload is closed while Gen is off and rate-limited like turns.
- The mobile app does not send attachments yet.

The input box also grows with its text in the side panel (it stayed on one line),
pasted text included, up to 240 px on both surfaces.

### Wizards belong to their author (1.45.1)

The instruction coherence report (`claude.chat.coherence.report`) is a transient
model: a real table, open to every internal user, with no record rule, so a
colleague's wizard was readable with a plain `web_search_read` until the vacuum
cron cleared it. A global rule (`security/bf_wizard_owner_rules.xml`) restricts it
to its creator on the four operations, administrators included. A test lists the
module's wizards open to everyone: a new one without a rule fails it.

### Sensitive data lock (1.46.0)

Some modules hold data Gen should not read on its own: health, an emergency card, work
hours, credit identity. A model declares itself sensitive with a plain class attribute,
`_gen_scope = "<scope>"` (no dependency on Gen), and optionally names the person who holds
a record with `_gen_owner_field` (a path to `res.users`, or a tuple of paths; `create_uid`
by default). Gen enforces the declaration where it reads: in a record rule computed per
call (`models/gen_sensitive.py`), on the channel its MCP server uses (XML-RPC, JSON-RPC,
`/json/`). The person's own screen is not affected.

- **Closed by default.** A sensitive model, and every companion record that points at it
  (activities, messages, attachments, followers, tracking values, calendar events,
  scheduled messages), is closed to the external API.
- **Opening one takes three things**: the instance allows the scope (system parameter
  `bf_claude_chat.sensitive_open_scopes`, empty by default, which cannot be set through
  the API), the person consents on screen, and the call carries the token of that
  person's current turn. The token is born when the turn starts and only counts while the
  turn lives and under the identity of the person who holds the conversation; the message
  keeps only its fingerprint. Without it, a Gen speaking under a shared administrator
  identity would read that administrator's records for anyone.
- **The person's own records only.** An open scope returns only the records the person
  holds, never another household member's card, a record a teen shares with a parent, or
  a colleague's shared days. Companion records stay closed even with consent: Gen reads
  the records, not their thread.
- **Reading only.** On a sensitive model the external API accepts read methods only
  (`search`, `read`, `search_read`, `read_group`, `fields_get`, `name_search` and their
  kin), token or not: a public method that writes as superuser would bypass any rule. The
  refusal names no record. Since 18.0.1.47.0, `get_views` and `get_view` pass as well: they
  return a screen's layout (its arch, fields and the caller's saved filters), never a
  record.
- **Whatever the route.** Odoo 18 takes the request off the stack during an XML-RPC or
  `/jsonrpc` call, so the API channel is marked, and the read-only check applied, on
  `odoo.service.model.execute`, wrapped once per process. Every external API call passes
  there, including one that Odoo does not tie to a database (an instance with several
  databases and no `dbfilter` that keeps a single one), which a controller override never
  sees. The wrapper only acts on a database where the module is installed (18.0.1.48.1).
- **Consent** is kept in `bf.gen.consent` the way an activation notice is: date, text
  version, language and fingerprint of the text read. Only the person reads it,
  administrators included. It is given on screen by the person in their own session,
  never through the API, as superuser or while impersonating; withdrawing it takes effect
  at the next call, even mid-turn, and dates the line without erasing it.
- **Private conversations.** A conversation started from a sensitive record, or held by a
  person who consented, becomes private (`gen_private`): administrators no longer read it,
  the phone push carries neither its title nor its answer, no nightly pass (title,
  follow-up, note on the record) touches it, the daily follow-up does not name it, and the
  bridge runs its turns without auto-memory. Read through the external API it is found
  only by a token that opens every scope it has read (`gen_read_scopes`). Conversations
  already linked to a sensitive record become private on upgrade.

⚠️ Limits: the superuser (`sudo`, the Odoo shell) is not subject to a record rule, nor is
an administrator who writes code through the API. Where Gen has a shell on the host, it
can read the database without going through Odoo, and the lock does not hold there.

### Doors (1.48.0)

A door (`claude.chat.door`, Gen > Administration > Doors) is a named way into
Gen: its own tile in the app menu, its own installable app, a presentation (who
Gen is through it), its own instructions and a startup routine. Who sees it is
set by groups; empty means administrators only, so that a group deleted later
never opens a door to everyone. The tile carries the same groups plus
administrators, so that a deleted group never leaves it without any (a menu
without groups shows to everyone). The client action cannot carry groups (Odoo
18 gives `ir.actions.client` none): opened by its URL, it only gives away the
door's name, and the screen says the door is closed.

- **The door lives on the conversation, not on the screen.** A conversation
  opened through a door carries `door_id`, and every path of a turn (full page,
  side panel, phone, background turn) reads it on the server, with the user's
  rights. A conversation taken up from the phone keeps its door's instructions;
  a user the door no longer admits gets the conversation without them.
- **What reaches the bridge.** The presentation replaces the instance
  personality as `identity` (two names for Gen would contradict each other).
  The door's instructions come first in the `steering` block, under a line that
  says they prevail; the users' instructions fill what is left of the
  4,000-character ceiling, cut on an instruction boundary. The bridge is not
  changed.
- **The startup routine.** Coming in through the door reopens the door's
  conversation the user spoke in during the last 12 hours, so reloading the
  app, coming back by the breadcrumb or the tile never starts a new
  conversation or turn. Otherwise it opens a conversation and sends the routine
  as an internal message, in a background turn the screen follows. « New Chat » in a door only reuses an
  opening still without a question. The conversation wears the door's name
  until its first real question (desk or phone), which titles it like a new
  one.
- **The installable app.** The door screen offers « Install as an app »:
  `/scoped_app` with `app_id=bf_claude_chat_door_<id>` and the path of the
  door's action. The scoped-app manifest recognises that id and serves the
  door's image from a public route, `/bf_claude_chat/door_icon/<id>/<size>.png`
  (192 and 512 only; an archived door answers 404).
- The tile and the action are created by the module without an XML id: an id
  in the `bf_claude_chat` namespace that no data file declares would be deleted
  by the next module update. The `uninstall_hook` removes them with the module.
- The icon route only serves PNG or JPEG (resized); any other image falls back to
  Gen's icon. It tells an anonymous caller that an active door exists and what
  its image is, nothing else.

### Mobile API

`/bf_claude_chat/mobile/v1/*` serves the companion mobile app. A turn is
asynchronous: `/ask` records the question and returns a `turn_id` immediately, a
worker thread consumes the bridge stream and writes progress into the message
(partial text plus a tool log), and the app polls `/turn`. That way a turn that
runs for minutes neither holds a worker on an open SSE connection nor dies with
the phone's screen.

Authentication is a device bearer token resolved through the mobile-device model
of `bf_sms_archive` or `bf_email_management` when either is installed - Gen is
a capability of the existing mobile session, not a third account. Without those
modules the mobile routes simply answer 401.

## Odoo models

### claude.chat.session

| Field | Type | Description |
|-------|------|-------------|
| name | Char | Session title (auto-generated by the bridge) |
| claude_session_id | Char | Claude Code session ID (multi-turn) |
| res_model | Char (indexed) | Linked Odoo model (e.g. project.task) |
| res_id | Integer (indexed) | Linked record ID |
| user_id | Many2one(res.users) | Owner |
| message_ids | One2many | Session messages |
| message_count | Integer (computed) | Message count |
| active | Boolean | Soft archiving |
| origin | Selection (web/mobile) | Where the conversation was started (provenance only) |
| stream_fail_count | Integer | Consecutive streamed failures; past the threshold the thread is forked |
| last_stream_error | Char | Reason code of the last streamed failure |
| name_manual | Boolean | Named by hand: the automatic titling never rewrites it |
| titled_message_count | Integer | Message count at the last automatic titling; a conversation that has grown enough is retitled |
| closure_state | Selection | Where the conversation stands, as Gen judged it: open / waiting / ideation / done / idle (server-written) |
| closure_reason, closure_date | Char, Datetime | Gen's one-line reason and when it was judged |
| last_activity, list_date | Datetime (indexed) | Last turn; last movement (turn or follow-up), the list order |
| followup_date | Datetime | Last nightly follow-up; one per idle period |
| link_task_id, link_proposed | Many2one(project.task), Boolean | The task Gen suggested for a conversation without a record, proposed once |
| archive_date, archive_source | Datetime, Selection | When and from where the conversation was archived (banner, list, mobile, batch, other); set by `write` from the `gen_archive_source` context key, cleared when it comes back |
| closure_later_count, closure_later_date | Integer, Datetime | Closure proposals answered "Not yet", and the last time |

`res.users` gains `gen_list_mode` (Selection `title` / `element`, default
`title`): what the conversation list shows, shared by the web and the mobile app,
and `gen_closure_push_date`, the local day of the last daily notification, and
`gen_meters` (Char, comma-separated: `session`, `week`, `tokens`, `cost`), the
counters the user chose to show (1.37.0).

### claude.chat.message

| Field | Type | Description |
|-------|------|-------------|
| session_id | Many2one(claude.chat.session) | Parent session |
| role | Selection (user/assistant) | Message role |
| content | Text | Content (markdown for the assistant, plain text for the user) |
| internal | Boolean | Directive posted on the user's behalf; never rendered |
| state | Selection (pending/done/error) | Pending while a turn is written; defaults to done |
| turn_key, client_token | Char | The turn at the bridge; the token the screen drew when asking |
| runner_heartbeat | Datetime | Last sign of life of the thread writing the turn |
| auto_continue_count, prefix_len | Integer | Automatic resumes so far; length of the text they wrote |
| end_reason | Char | Why a turn did not end normally (timeout, stopped, ...) |
| tool_log | Text (JSON) | Tools used during the turn, in order |
| input/output/cache tokens | Integer | Usage reported by the CLI |
| total_tokens | Integer (stored compute) | Sum of the four counters |
| cost_usd | Float | What the turn would cost at public API rates |
| duration_ms | Integer | Turn duration |
| followup | Boolean | A follow-up posted by the nightly pass, not by a turn of Gen |
| closure_state, closure_reason | Selection, Char | The closure judgment of this turn (server-written) |
| masque, masque_constate | Selection, Boolean | How the turn went out to the model, and whether the relay confirmed it (1.43.0, server-written) |

### claude.chat.flag

A report on one of Gen's answers, made from the mobile app (1.38.0).
Administrators only: Gen > Administration > Reported Answers.

| Field | Type | Description |
|-------|------|-------------|
| message_id | Many2one(claude.chat.message) | The reported answer; emptied if the owner deletes the conversation |
| session_id / answer | related | The conversation and the text of the answer, for review |
| user_id | Many2one(res.users) | Who reported it - always the owner of the conversation |
| reason | Selection | offensive, false, dangerous, other |
| comment | Text | Optional details, 1,000 characters at most; erased after 12 months |
| state | Selection (new/reviewed) | Review status |

One report per answer and per person (SQL constraint); at most 20 per person
per hour. A report is displayed as its reason and date ("Dangerous ·
2026-10-24"), in the viewer's language.

### claude.chat.instruction

| Field | Type | Description |
|-------|------|-------------|
| name | Char | Short label, not sent to the assistant |
| body | Text | The directive itself, composed into the system prompt |
| scope | Selection (global/model) | Every conversation, or one record type |
| model_id | Many2one(ir.model) | The record type, when scoped |
| user_id | Many2one(res.users) | Owner; empty means it applies to everyone |
| sequence / active | Integer / Boolean | Composition order, soft disable |

### claude.chat.door

| Field | Type | Description |
|-------|------|-------------|
| name | Char | Name of the door, its tile and its app |
| image_1920 | Image | Tile and app icon; Gen's icon when empty |
| presentation | Text | Replaces Gen's personality in the door's conversations (2,000 characters) |
| instructions | Text | One per line, first in the steering block (2,000 characters) |
| startup_prompt | Text | Sent hidden when someone comes in (2,000 characters); empty = no routine |
| group_ids | Many2many(res.groups) | Who sees the door; empty = administrators only |
| action_id / menu_id | Many2one | The client action and the tile, managed by the module |

## JSON-RPC endpoints

Every endpoint is `type="json"`, `auth="user"`, `methods=["POST"]`.

| Route | Description |
|-------|-------------|
| `/claude-chat/send` | Sends a message, returns the assistant's reply |
| `/claude-chat/sessions` | Lists sessions. On a record (res_model/res_id): its whole history, archived included, active first; elsewhere `archived=True` lists archived ones only. Also `query` and `to_follow`; each row carries `active`, `archive_date` and `busy`. With `door_id`: only that door's conversations, and the door itself as `door`; each row also carries `door_id` |
| `/claude-chat/door-open` | Comes in through a door: returns the door's conversation spoken in during the last 12 hours (`reused`), else opens one and starts the startup routine. `new=True` only reuses an opening still without a question. `session_id: false` when there is nothing to reopen and no routine |
| `/claude-chat/list-mode` | Remembers whether the list shows titles or linked records |
| `/claude-chat/messages` | One of the user's sessions, archived included: messages with their usage, `active`, `archive_date` and `totals` |
| `/claude-chat/usage` | Internal users: the Claude plan (session and week windows) read through the bridge for the plan paying this user's turns, and `totals` of the user's own `session_id`; `fresh=True` asks for a new reading. Only the counters the user sees, plus `meters` and `meters_allowed` (1.37.0) |
| `/claude-chat/meters` | The counters the user chooses to show, among those allowed (1.37.0) |
| `/claude-chat/badge` | The number on the Gen icon: the user's conversations about `res_model`/`res_id`, or their active ones (1.37.0) |
| `/claude-chat/say` | Slips a question into the owner's running turn; nothing is recorded until the bridge confirms Gen read it |
| `/claude-chat/rename-session` | Renames a session |
| `/claude-chat/delete-session` | Archives a session; `source` = `list` or `banner` |
| `/claude-chat/restore-session` | Restores the owner's archived session ("Undo") |
| `/claude-chat/closure-answer` | "Archive" or "Not yet" on Gen's proposal |
| `/claude-chat/link-answer` | Links the conversation to the suggested task, or not |
| `/claude-chat/search-tasks` | Task search (for Share) |
| `/claude-chat/share-to-task` | Posts the conversation into the chatter |
| `/claude-chat/send-to-gen` | Opens a linked conversation per record (max 10) and runs the brief in the background |
| `/claude-chat/seen` | A turn followed on screen to its end counts as read |
| `/claude-chat/upload/remove` | Removes one of the caller's pending attachments (1.45.0) |

`/claude-chat/upload` (`type="http"`, `auth="user"`, multipart field `ufile`) reads
a chosen file at once and returns `id`, `name`, `size`, `chars`, `total` and
`truncated`, or an `error` with the reason it was refused. It serves internal users
only: a portal account gets a 403 before its text is extracted (1.45.3).
`/claude-chat/send` and `/claude-chat/stream` accept `attachment_ids`
(1.45.0).

`/claude-chat/stream` is the streaming counterpart of `/send`: `type="http"`,
`auth="user"`, CSRF replaced by the `X-Claude-Stream: 1` header. `/claude-chat/attach`
(same gate) streams a turn that already exists, by `turn_id` or `client_token`,
and `/claude-chat/stop` (JSON) stops one.

The mobile surface is `type="http"`, `auth="public"`, authenticated by a device
bearer token (no session cookie, `save_session=False`):

| Route | Description |
|-------|-------------|
| `GET  /bf_claude_chat/mobile/v1/ping` | Discovery; the version is disclosed only to a recognised device |
| `GET  /bf_claude_chat/mobile/v1/sessions` | The device user's conversations, each with `busy` and the running `turn_id` |
| `GET  /bf_claude_chat/mobile/v1/messages` | One conversation's messages, with `end_reason`, `reported` (the user already reported this answer, 1.38.0), and `totals` for the whole conversation |
| `GET  /bf_claude_chat/mobile/v1/usage` | The Claude plan, like `/claude-chat/usage`; `?fresh=1` for a new reading |
| `POST /bf_claude_chat/mobile/v1/ask` | Records the question, returns a turn_id; `409 busy` (with the running `turn_id`) while that conversation already has a turn |
| `GET  /bf_claude_chat/mobile/v1/turn` | Turn state, partial text, tool log and `end_reason` (`stopped` after the Stop button) |
| `POST /bf_claude_chat/mobile/v1/stop` | The Stop button: flags the turn and cancels it at the bridge, like `/claude-chat/stop` |
| `POST /bf_claude_chat/mobile/v1/delete-session` | Archives a conversation (source `mobile`) |
| `POST /bf_claude_chat/mobile/v1/rename-session` | Renames a conversation; a manual name is never rewritten by the automatic titling |
| `POST /bf_claude_chat/mobile/v1/list-mode` | Stores the Titles / Records choice on the user (same setting as the web) |
| `POST /bf_claude_chat/mobile/v1/closure-answer` | `archive` or `later` on Gen's proposal |
| `POST /bf_claude_chat/mobile/v1/link-answer` | Links the conversation to the suggested task, or not |
| `POST /bf_claude_chat/mobile/v1/seen` | The conversation is on screen up to `message_id`: what Gen wrote before it is no longer "to read" |
| `POST /bf_claude_chat/mobile/v1/report` | Reports one of Gen's answers: `message_id`, `reason`, optional `comment`. Returns `report_id` and `already`; 404 for an answer that is not the caller's (or a question, or an internal directive), 409 while it is still being written, 400 for a malformed body, 429 past 20 reports an hour (1.38.0) |

`/sessions` accepts `q` (every word must appear in the title or a visible
message), `limit` and `offset`, and returns `res_label` ("Type · Name", or
`false` when there is no readable record) with `list_mode`. `/ping` announces
the API level: 4 adds `/stop` and per-conversation `busy`, 5 adds search,
renaming and "Send to Gen" from a record, 6 adds `res_label` and `/list-mode`,
7 adds `closure_state`, `closure_reason` and `link_task` on conversations and
`/messages`, `followup` on a follow-up message, `/sessions?follow=1`,
`/closure-answer` and `/link-answer`, 8 adds `unread` on each conversation of
`/sessions` (Gen wrote since the last reading) and `/seen`, 9 adds `totals` in
`/messages` and `/usage`, 10 adds `/report` and `reported` on each message of
`/messages`, 11 adds `masque` and `masque_constate` on each message (1.43.0). A second report of the same answer (an offline replay) returns the
first one with `already`, and never creates a duplicate. Reading `/messages` does not count as reading: the app
reloads it at the end of a turn even when the user has left.

## Talking to the bridge

The module talks to the Gen bridge service over a **Unix socket**. The
transport itself, the raw HTTP request written by hand, in one shot or as a
stream, lives in the **`bf_ai_bridge`** module, which also carries the single
system parameter giving the socket path (`bf_ai_bridge.socket`, default
`/run/claude-bridge/bridge.sock`). Gen sends the message together with the user
and page context, and receives the assistant's reply.

The same transport serves the meeting, invoice OCR and contact enrichment
modules. Before 18.0.1.16.0 each carried its own copy and two parameters
coexisted; the migration removes the old keys.

The smart title is generated in the background by a daemon thread calling
`/generate-title` on the bridge after the first exchange.

The plan counters call `/usage` on the bridge with the tenant and a `fresh`
flag. The bridge reads the plan of the account that pays this tenant's turns (a
tenant can run on its own subscription) with the host probe's own functions. It
keeps a reading five minutes, makes at most one real call per fifteen seconds
and per account when `fresh` is set, one call at a time, and keeps a failure a
minute; a failed reading never erases the last good one. The token never leaves
the host.

## How a turn is assembled

A Gen turn is not one block of text. When the assistant says what it is about
to do, calls a tool, then comments on the result, the CLI produces **several
text blocks** separated by `tool_use` blocks. Two details of the `stream-json`
format govern what the reader ends up seeing, and they pull in opposite
directions:

- The CLI puts **no separator** between two text blocks. Concatenating the raw
  `text_delta` events welds the utterances together (`...the record.Here is
  what I found`).
- The `result` field of the final event carries **only the last block**.
  Persisting it throws away all the narration that came before the tool calls.

The bridge (`_chat_stream_gen`) fixes both, as of 2026-08-30:

1. A paragraph break is inserted when a text block opens after another one. It
   travels in the SSE stream as an ordinary `text_delta`, so **no client has to
   deal with it**: the side panel, the full-screen page and the mobile app all
   benefit without a line of JS.
2. At the end of the turn, the accumulated text is preferred over `result` only
   when it **ends with** `result`, meaning it is a strict superset. Otherwise, a
   silent stream or a reworked `result`, `result` wins. Without that guard the
   text would be substituted blind.

The consequence for anyone reading the code: the stream and the stored reply now
carry the **same** text. Before, neither of them was complete.

⚠️ The `usage` block of the `result` event does carry the FULL turn (every
block, every tool cycle). Accounting from `usage` is correct; accounting from
the text of `result` is not.

## Configuration (Settings > Gen)

| Setting | Default | Description |
|---------|---------|-------------|
| Enable Gen | True | Turns the chatbot on/off |
| Stream responses | True | Live tokens; off falls back to a buffered reply |
| Brief me when I open a record | True | Proactive situation report on a fresh record |
| Model | sonnet | Claude model (sonnet/opus/haiku) |
| Max Turns | 45 | Maximum tool cycles per message |
| Response Timeout | 660s | Maximum delay for a reply (bridge 600s + 60s buffer) |
| API Key | (empty) | Optional Anthropic key (otherwise the Max plan) |
| Tenant Slug | pme | Selects the bridge's tools and system prompt |
| Bridge Socket | /run/claude-bridge/bridge.sock | Unix socket path (parameter `bf_ai_bridge.socket`, shared by every module calling the bridge) |
| Live viewers (parameter `bf_claude_chat.max_live_viewers`) | half the HTTP workers | How many screens may follow a turn live at once. Each one holds an HTTP worker until its turn ends; a refused screen reattaches through `/claude-chat/attach` and the turn carries on without it |
| Conversations aim to close | False | End-of-turn judgment, the "Archive?" proposal, the nightly follow-up and the daily notification (parameter `bf_claude_chat.closure_enabled`) |
| Plan / conversation tokens / cost visible to | (empty) | Three groups: who sees the plan windows, the tokens of a conversation, its cost at API rates. Empty means every internal user (1.37.0) |
| Plan paying for Gen | (empty) | Shown only when the bridge offers a `/bascule` route: another Max account (`claude.account`) pays the Gen turns of the users listed, or of everyone. Read and written through the bridge, never copied into the database; a form left open does not undo a switch made elsewhere (1.37.0). A save that does not carry both fields leaves the missing one unchanged instead of emptying it, so it can no longer turn a switch limited to some users into one for the whole instance; removing a switch while the bridge does not answer shows the bridge's error instead of a silent "saved"; a switch whose users include an archived or deleted one shows as an error instead of becoming global (1.45.2) |
| Scopes Gen may read (parameter `bf_claude_chat.sensitive_open_scopes`) | (empty) | Comma-separated sensitive scopes the instance opens to Gen, each still subject to the person's consent and turn token. System administrators only; cannot be set through the external API (1.46.0) |
| Gen's personality | (empty) | How Gen speaks here (name, tu/vous, language, length, self-presentation), composed before the steering instructions as `context.identity`. Tone only, 2,000 characters at most; what Gen may do stays on the bridge |

## Security

- Each user sees only their own sessions and messages (`ir.rule`)
- **Administrators (`base.group_system`) see every session and every message**,
  through the admin rules and the cockpit, except other people's private
  conversations (1.46.0). Conversations often contain business
  data pasted by the user: treat that access the way you treat mailbox access.
- Users cannot delete messages (`perm_unlink=0`)
- Renaming content is sanitised (HTML stripped, max 120 chars)
- The page context is size-limited (model 64, display_name 200, url 500)
- **The page context is access-checked before it reaches the bridge**: the
  caller's ACL, record rules and multi-company are enforced on the (model,
  res_id) pair, so a crafted context cannot have a record summarised that the
  caller may not read
- **The contact's persona reaches the bridge only for a persona user** (1.35.1):
  with `bf_persona` installed, the persona block of a record is read as superuser,
  so it is withheld from a caller without `bf_persona.group_persona_user`. The
  block itself carries no payer rating (`bf_persona` 18.0.3.3.0)
- Assistant output is sanitised before rendering (tag/attribute allowlist,
  `javascript:`/`data:` hrefs dropped) on both the client and the server
- Headers sent to the bridge refuse CR/LF: the HTTP request is built by hand, so
  a line break would let a caller append headers of their own
- A device bearer token grants the mobile surface **the same write-capable tools
  as the desktop**, acting as the device's user. Revoking a departing user is
  therefore two steps: archive the user (the controller refuses inactive users)
  **and** revoke their device
- The Anthropic API key is encrypted at rest with Fernet, the key coming from
  `BF_CLAUDE_CHAT_FERNET_KEY` or `odoo.conf` - never from the database
- Per-user rate limit of 30 requests/minute, held per worker process
- **A wizard is its author's only** (1.45.1): a global record rule on
  `claude.chat.coherence.report`, administrators included
- **Attachments are read out of process** (1.45.0): a bounded subprocess, never the
  worker, and only the caller's own pending attachments can join a turn
- **Reported answers stay on the instance** (1.38.0): `claude.chat.flag` has no
  access for ordinary users or portal users; it is created only by the mobile
  route, which checks that the answer belongs to the caller, and read by
  administrators. The module sends nothing outside the instance
- **Sensitive models are closed to Gen's channel** (1.46.0): opening one needs the
  instance, the person's consent and their live turn token, and returns only their
  own records, read-only (see "Sensitive data lock")

## Technical note: the overlay portal pattern

### The problem

The systray component is rendered inside `.o_main_navbar`, which has
`position: fixed` and a `z-index` (through Bootstrap). In CSS, a positioned
element with a z-index creates a **stacking context**: all its descendants are
confined to that context for z-ordering, even with `position: fixed` and a
maximal z-index.

The consequence: the side panel and its overlay, despite carrying
`z-index: 2147483647`, could not display above elements outside the navbar
(such as the chatter's "Send message" / "Log note" / "Activities" bar, or the
form statusbar), because those participate in a different stacking context
(that of `.o_action_manager` or the root).

### Approaches ruled out

1. **Raising the navbar's z-index** (`z-index: 2147483646 !important`): does not
   address the underlying problem. The navbar's stacking context sits above
   everything else, but the overlay is INSIDE that context, not above it.

2. **`z-index: auto` on the navbar**: would remove the stacking context, but
   `position: fixed` + z-index is required by Bootstrap/Odoo for the navbar to
   stay visible above the content while scrolling.

3. **CSS `body:has(.bf-panel-overlay)` to lower the z-index** of the offending
   bars: fragile, and dependent on Odoo's internal CSS structure, which changes
   between versions.

### The solution: a portal to `<body>`

The portal pattern moves the overlay's DOM node from its OWL location (inside
the navbar) to `document.body` (the document root). In the root stacking
context, `z-index: 2147483647` applies directly and the overlay sits above
every other element.

**Implementation using OWL lifecycle hooks:**

```
DOM after OWL render:            DOM after the portal:

<nav .o_main_navbar>              <nav .o_main_navbar>
  <div .o_menu_systray>             <div .o_menu_systray>
    <button>Gen</button>           <button>Gen</button>
    <div .bf-panel-overlay>  ---->    <!-- bf-overlay-anchor -->
      <div .bf-side-panel/>         </div>
    </div>                        </nav>
  </div>                          ...
</nav>                            <div .bf-panel-overlay>  <-- direct child of <body>
                                    <div .bf-side-panel/>
                                  </div>
```

The challenge is reconciling that move with OWL's virtual DOM, which expects to
find elements where it rendered them. The pattern uses 4 hooks:

| Hook | Action | Reason |
|------|--------|--------|
| `onMounted` | Portal to `<body>` | After the first render, move the overlay |
| `onWillPatch` | Restore into the navbar | Before OWL patches the DOM, put the element back where it belongs so the diff works |
| `onPatched` | Portal to `<body>` | After the patch, move the overlay again |
| `onWillUnmount` | Restore into the navbar | Before the component is destroyed, put the element back so OWL can remove it cleanly |

A `Comment` node (`<!-- bf-overlay-anchor -->`) acts as a placeholder marking
the original position in the OWL DOM, allowing precise restoration before every
patch.

```javascript
// OWL hooks in setup()
const _portalToBody = () => {
    const el = this.overlayRef.el;
    if (el && el.parentNode !== document.body) {
        this._overlayPlaceholder = document.createComment("bf-overlay-anchor");
        el.parentNode.insertBefore(this._overlayPlaceholder, el);
        document.body.appendChild(el);
    }
};
const _restoreFromPortal = () => {
    if (this._overlayPlaceholder && this._overlayPlaceholder.parentNode) {
        const el = document.body.querySelector(".bf-panel-overlay");
        if (el) {
            this._overlayPlaceholder.parentNode.insertBefore(el, this._overlayPlaceholder);
        }
        this._overlayPlaceholder.remove();
        this._overlayPlaceholder = null;
    }
};

onMounted(_portalToBody);
onWillPatch(_restoreFromPortal);
onPatched(_portalToBody);
onWillUnmount(_restoreFromPortal);
```

### Why not an Odoo Dialog/Popover component?

Odoo 18's `Dialog` and `Popover` components use a similar portal mechanism
(rendered into `.o_dialog_container` at body level). However:
- `Dialog` imposes a modal structure (header/body/footer) unsuited to a side panel
- `Popover` is designed for elements anchored to a button, not a full-height panel
- Both add dependencies on Odoo internal components whose API can change

The manual portal is lighter and depends only on the stable OWL API (`useRef`,
`onMounted`, `onPatched`, `onWillPatch`, `onWillUnmount`).

## Deployment

To update:
```bash
# Through XML-RPC (button_immediate_upgrade on ir.module.module)
# Or by restarting the container with the -u flag:
docker exec <container> odoo -c /etc/odoo/odoo.conf -d <db> -u bf_claude_chat --stop-after-init
```

After updating, force a browser asset reload: `Ctrl+Shift+R`.

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2028-12-30).
