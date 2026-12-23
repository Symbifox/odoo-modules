# Symbifox Home

A home screen for Odoo 18 that answers "what needs me?" instead of "which app do I click?". It replaces the application grid with a short page ordered by **who is blocked**: what waits on you, what waits on somebody else, the money, the risk.

## License

`Other proprietary` — BUSL-1.1, see `LICENSE`.

## Design rules

Four rules shaped every line of this module, and each of them was earned.

**A band with nothing to say disappears.** No tile ever displays a zero. A quiet morning produces a short screen, which is the good news, not a wall of reassuring counters nobody reads after the first week.

**Every figure carries the action that resolves it.** Each row ships the model and domain that opens the underlying list, and the test suite refuses a row without one. A number you cannot click is a dead statistic and the screen has no room for those.

**Colour must stay expensive.** Amber has to mean "this one needs you", not "a record exists". A signal that fires on all of the data is a label, not a warning: two collectors shipped in exactly that state and the band they lived in was permanently red, which reads the same as switched off.

**No hard dependency on the modules it reads.** The manifest depends on `base`, `web` and `mail`. Every collector declares what it needs through `@needs` and is skipped when the tenant does not carry it, so the module installs on a tenant with three of the source modules as readily as on one with all thirteen.

## Bands

| Band | Question it answers | Collectors |
| --- | --- | --- |
| Ce qui m'attend | What is on me today | Today's meetings, overdue activities, tasks due, unread Discussion mentions, unhandled email, unsent meeting reports, yesterday's missing timesheet |
| En attente d'eux | Where the ball is in somebody else's court | The reader's tasks parked on a client or a third party, signature requests sent and unsigned, secure deposits about to expire, outreach targets due |
| L'argent | What leaks when nobody looks | Hour banks below the threshold they declare |
| Le risque | Compliance and operations | Consents expired or about to lapse, services in difficulty, detractors with an open loop |

Below the bands, three read-only panels (meetings, knowledge, hosting) carry background figures. Anything that demands an action belongs in a band above, where it can be clicked and resolved.

## The figures

Below the panels sit the figure tiles: money, operations, security. They came from `bf_dashboard`, a second screen that answered the same question from the same data under a second menu. It was absorbed here on 2026-08-30 and no longer exists as a module.

Three names were kept **verbatim** through that move, and none of them is free to change:

* the model `bf.dashboard`,
* the signature of `get_dashboard_data()`,
* the OWL template name `bf_dashboard.Dashboard`.

Five modules extend them, four of those through an xpath anchored on a literal expression inside the template. An extension xpath that no longer resolves **does not raise**: the inheriting module's tile simply stops rendering, with nothing in the log. `tests/test_dashboard.py` pins both anchors so that a template edit fails a test instead of failing a screen.

The accounting collectors moved under the same `@needs` guard as everything else, so `account` and `project` are no longer hard dependencies. The existence guard asks whether the model and its fields exist, not how the collector reads them, which is why it covers the three blocks of raw SQL as well as the ORM calls. The rights guard has to know how it reads: see "Who sees what" below.

`En attente d'eux` is the reason the module exists. No ERP surfaces the work that is technically not yours right now, and that is exactly where billable time evaporates.

### What "inbox" counts

Two rows, because the word means two things on an Odoo tenant and merging them produces a figure nobody can act on. **Discussion** counts `mail.message` needing action: mentions and followed records. **Courriels** counts real mail, read from `bf.email` — the mailbox mirror — never from IMAP, which Odoo cannot see without fetchmail. The email row asks `bf_email_management` for its own definition of "boîte de réception" rather than keeping a private copy, because the systray badge, the list action and the phone filter already had to agree on it, and it is scoped to the reader: an operator who may read everyone's mail should still get their own morning. On a tenant without `bf.email`, only the Discussion row appears.

## Proving silence

The first two design rules have an unpleasant consequence: a misspelled field name and an absent module look identical at runtime. The collector goes quiet either way, and nothing anywhere says so. **Four collectors shipped dormant before this was addressed.**

Three mechanisms close the three ways a collector can go silently wrong:

| Failure | How it hides | Guard |
| --- | --- | --- |
| Field does not exist | `_has()` returns False, band vanishes exactly as if the module were absent | `test_no_collector_is_dormant_by_typo` |
| Field exists but cannot go in a domain | `_has()` returns True, the domain raises inside `_safe()`, band vanishes | `test_declared_fields_are_searchable` |
| Field is declared and never used | Output looks correct forever on a tenant where the filter would be a no-op | `test_declared_fields_are_used` |

`@needs` publishes every requirement into `REQUIREMENTS`, so the tests can assert that a model which *is* installed carries every field the collector claims. `_diagnose()` answers the same question from a shell: for each collector, absent module, missing field, or active.

The third guard reads executable source only, via `ast`, with the docstring and decorators stripped. A first version grepped raw text and passed happily with the bug reintroduced, because the docstring explaining the bug named the field — it was scoring prose.

`PYTHON_FILTERED` records the collectors that knowingly declare a field they cannot put in a domain and filter in Python instead. The exemption sits in the module rather than hidden inside the test, so it stays a decision on the record.

## Who sees what

**Not yours is not broken.** `@needs` asks a second question after "is the model here?": may this reader read it? A collector the reader has no right to is skipped before anything raises, and its band or tile is simply absent. The guard used to ask only the first question: an ordinary employee then hit an `AccessError` in nine collectors on every home load, each logged as a traceback, and the dashboard tiles said "data not available" about figures that were never theirs to see. An `AccessError` that still gets through (a related model no guard can predict) is treated the same way and logged at debug level, not as a failure. `failed` names real failures only.

`gate=` names the model whose read right decides when the collector calls a service model (`hosting.dashboard`, `knowledge.dashboard`), which carries no access right of its own. Credential expiry figures on the knowledge tile additionally need read access to the credential vault, and read `None` (not zero) without it.

**Raw SQL and `sudo` do not see rights.** That was the silent half of the same defect: the three raw-SQL tiles (twelve months of revenue, unpaid vendor bills, accounts to reconcile) showed to every internal user, and so did the security-advisory tile from an optional companion module not published here (read in `sudo`). Record rules that limit a salesperson to their own invoices do not reach a raw query, so these collectors also require a group through `groups=`: invoicing or read-only accounting for the ledger tiles, the companion module's own group for the advisory tile. A test refuses a raw-SQL collector that declares none.

`_diagnose()` now also gives a rights verdict (`hors des droits de <login>`) for the calling user; `with_user()` answers for somebody else.

## Thresholds belong to the source module

`_c_hour_banks` reads each bank's own `threshold_mode` and its `balance_floor` lines rather than applying a floor of its own. A bank with alerting `disabled` is left alone: somebody chose that, and a home screen is not the place to overrule it.

This matters more than it sounds. A flat ten-hour floor flagged every active bank on the reference tenant, including ones that had alerting explicitly switched off — the band was permanently red and therefore mute. Modes this row cannot render as a balance (`budget_pct`, `unbilled`) keep a default floor rather than dropping into silence, and the subtitle says which reading applied.

## Languages (v18.0.2.1.0)

The screen is written in English in the source; the French ships in `i18n/fr_CA.po`.
Each reader gets their own language: band titles, the morning sentence, the task and
backup state labels, and the names of the dashboard's actions. Times read "9:05" in
English and "9 h 05" in French, dates "10/07" and "07/10"; amounts and month names
follow the reader's locale. Bands added by other modules follow their own module's
language.

## Time zones

Datetime columns are stored and compared in UTC. Building a day window from a naive `date.today()` therefore asks for a *UTC* day, which in Montreal starts at 20:00 the previous evening. `_day_bounds()` converts the reader's calendar day through their timezone first, and `_days_since()` counts between the reader's days, not the server's.

The trap is that the display side already went through `context_timestamp`, so an 8 p.m. meeting rendered as "Aujourd'hui à 20 h 00" — on the wrong day, in plausible-looking prose.

## Landing page

`data/bf_home_data.xml` sets `res.users.action_id` as an `ir.default`, so users created after installation land here instead of the application grid. It is written as a default rather than onto existing accounts on purpose: a home action is a personal setting, and a default is undone from Settings without touching the module.

Installing the module without this only added a menu; the premise went unshipped.

## Each user's arrangement

Since 18.0.3.0.0 every block of the screen — each band, each panel, each figure tile — can be moved and hidden by the person reading it. **Customize** in the top bar opens a list: drag a block, or use its arrows, and the eye hides it.

The arrangement is applied as a style sheet, never by rebuilding the screen. Bands, panels and tiles sit in one CSS grid; each carries a `data-bfh-key`, and the client turns the saved order into `order` and `display: none` rules. The wrappers between the grid and the tiles (`.o_bf_dashboard`, its container, its Bootstrap rows) are `display: contents`, so a tile can land anywhere on the page while the template keeps its structure. That is the point: satellite modules extend `bf_dashboard.Dashboard` by xpath on literal expressions, and a structure change would silence their tiles without an error.

| Source | Applies when | Set by |
| --- | --- | --- |
| The user's own layout | the user saved one | the user, from **Customize** |
| The default layout | the user has none | an administrator, « Make this the default for everyone » |
| The module's order | neither exists | `_home_catalogue()` |

A block the saved layout does not name — a module installed since, a new tile — is never lost: it appears, visible, after the blocks that were arranged. A key the reader cannot see today is kept, because it may belong to a satellite they will see tomorrow.

Layouts live in `bf.home.layout`, one row per user and one default row with no user. Users read their own row and the default, and write only through `bf.home` (`save_home_layout`, `reset_home_layout`, `save_default_home_layout`), which writes to the caller's row and nowhere else. Keys are checked against `^[a-z0-9_.-]{1,64}$` on both sides, because a key ends up inside a CSS selector.

A satellite that adds a tile names it with `data-bfh-key` and `data-bfh-label` on the tile's root element, and lists it in `_home_catalogue()` so the editor can name it when it has nothing to show. Without a key, the tile still renders, after the arranged blocks.

## Widgets

Since 18.0.3.1.0 four widgets sit in the same grid, arranged and hidden like any other block. **They arrive hidden**, in every layout including the module's order, so nobody's home changes overnight: each person adds the ones they want from **Customize**, and an administrator can put them in the default layout.

| Widget | Reads | Offered when |
| --- | --- | --- |
| My week | the reader's timesheet lines this week, per day and top three projects; the week starts on the language's first day | `account.analytic.line` exists |
| Upcoming meetings | the next six events of the next 14 days that the reader attends | `calendar.event` exists |
| Pipeline | open opportunities (won stages excluded) of the reader's sales team, per stage; all readable ones when the reader has no team | `crm.lead` exists |
| Shortcuts and notes | the reader's menu shortcuts, and their five latest `bf.note` when the notepad is installed | always |

Each widget goes through the same guard as the bands (`_readable`, then `_safe`): a reader without the right sees nothing, and a widget that fails costs its own block.

**The pipeline is the team's** because one database can hold unrelated pipelines (sales, recruiting): adding their stages together would mean nothing.

**Notes stay notes.** The widget lists `bf.note` records and creates real ones, under the reader's own rights; a notepad private to the home screen would have been a second silo nobody processes. The title is set from the first line as plain text: before `bf_bloc_notes` 18.0.4.6.6, the notepad's own computation read it from the HTML without decoding entities.

Shortcuts live in `bf.home.shortcut`, one row per menu. A global rule keeps each person to their own rows, administrators included; writes go through `bf.home` (`add_home_shortcut`, `remove_home_shortcut`), which accepts only a menu the caller can see. The client hides a shortcut whose menu is no longer visible to the reader.

The links read « View all », not « Open »: the web client merges the JavaScript translations of every module, and about ten modules translate « Open » as an adjective (« Ouvert », « Ouvertes »). Labels built server-side (the pipeline count) use Python translations, which belong to the module.

## Failure behaviour

- One broken collector costs its band, never the page. Each is wrapped in `_safe()`, which logs and yields nothing rather than raising into the client action.
- `bf.home` is an `AbstractModel`, so it has no table and carries no `ir.model.access` row. Every collector reads through the calling user, and its guard checks the read right before reading, so a user without rights on a model simply gets that band omitted, with nothing in the log.
- When the RPC call itself fails, the screen says so and offers a retry instead of rendering a blank page that looks like a quiet morning. The message is read from `e.data.message`, which is where `makeErrorFromResponse()` puts the server's sentence — `e.message` is the envelope string `"Odoo Server Error"`.

## Performance

`get_home_data` runs in roughly 0.3 s on a tenant carrying 258 meeting records, 43 monitored services and a 300-task backlog. Availability is read from the stored verdict on each service, never by aggregating `hosting.health.check`: that table carries over a million rows and this screen loads on every login.

## Every row asks for something (18.0.3.2)

A row the reader cannot act on is noise, and the screen has room for little else than its first few lines. Since 18.0.3.2.0 each band only offers what the reader can do today:

- **Waiting is not my late work.** A task waiting on the client or on a third party lives in « En attente d'eux » and nowhere else; it used to sit in both bands at once. Since 18.0.3.2.1 a task blocked by another task leaves « Ce qui m'attend » too: it waits on other work.
- **« En attente d'eux » is the reader's own.** It lists the tasks assigned to the reader, not every waiting task of the database. A task that already has its next step planned (an activity due today or later, or one of the reader's own, which shows in « Ce qui m'attend ») is counted in the summary line, not offered for a follow-up again. A colleague's overdue activity plans nothing, so it hides nothing.
- **The age is the wait.** It runs from the tracked change *into* the current state, not from the last edit: `write_date` moves on any write, a bulk script included. The state's label is matched in every installed language, since the tracking stores it in the writer's language.
- **Only real meetings ask for an agenda.** All-day events, events marked free and events with nobody but the reader are reminders or work blocks: they no longer offer « Préparer ».
- **Expired consents have their own row**, red, apart from those due within 30 days. Only consents somebody can still renew are counted: a refusal, a draft or a consent already renewed asks for nothing, which is also what `privacy_consent`'s `action_renew` and expiry reminder go by.
- **The sentence at the top starts with the reader's work.** It names the most severe row of « Ce qui m'attend », unless that row is calm and an amber or red row elsewhere needs the reader; a wait leads only when nothing else is on. A record's own name (a meeting, a task) keeps its capital.

The home screen also follows `bf_dark_mode` when it is installed, without depending on it: its own colours are redeclared only under the dark-mode class, on the same charcoal palette, with the accent text at 5:1 or better and severity tints turned into translucent backgrounds with light ink.

## Tests

```bash
odoo -d <db> -u bf_home --test-enable --test-tags /bf_home --stop-after-init
```

The suite asserts the contract the client action relies on, not the figures, which depend on the tenant and on what happened yesterday: the call succeeds, the shape is stable, empty bands are absent rather than zeroed, every row can be opened, and one broken collector cannot take the screen down. `tests/test_access.py` plays the home screen and the figure tiles as an ordinary employee, an employee with Documents access and a manager: outside their rights, no section, no `failed`, nothing in the log; inside them, the section is there and a real failure is still reported.

## Changelog

### 18.0.3.2.2

- A count of one reads in the singular: « Un autre élément attend », « Une autre tâche en attente », « Une tâche dont l'échéance est passée », « Une cible à relancer », « 1 ouverte » in the pipeline widget, and an activity or email from yesterday says so instead of « 1 jours ».
- Tests only: the « My week » widget tests skip when `hr_timesheet` is absent. With `project` installed alone, `account.analytic.line` exists without `project_id`, the widget is not computed, and the tests used to error.

### 18.0.3.2.1

- A task blocked by another task (state « Waiting on another task ») leaves « Ce qui m'attend »: it is not the reader's to move today.

### 18.0.3.2.0

- Every row asks for something the reader can do: waiting tasks leave « Ce qui m'attend »; « En attente d'eux » is scoped to the reader, stays quiet on tasks whose follow-up is already planned and dates the wait from the state change; only real meetings ask for an agenda; expired consents get their own red row, renewable ones only; the sentence at the top starts with the reader's own work. See « Every row asks for something ».
- Dark mode: the home screen follows `bf_dark_mode`.

### 18.0.3.1.2

- Tests only: the tests that read a model from another module (tasks, calendar, Documents, accounting) skip when that module is absent, instead of failing on a database where `bf_home` is installed alone. The test that proves one broken figure cannot take the others down now checks the activity figure, which every database has. Nothing changes in the served code.

### 18.0.3.1.1

- Tests only: the test that wants every key of the widget catalogue carried by the screen also recognises the widgets a satellite module adds (such as `bf_work_hours_home`). Nothing changes in the served code.

### 18.0.3.1.0

- Four widgets — My week, Upcoming meetings, Pipeline, Shortcuts and notes — arranged like any other block and **hidden at first**, in every layout; a hidden widget is not computed (see « Widgets »).
- New model `bf.home.shortcut`, one row per user and menu, readable and writable only by its owner.
- The security tile counts the components to upgrade, not the advisories behind them (a few components can carry hundreds of advisories); it falls back to the advisory count with an older `bf_devops`.

### 18.0.3.0.0

- Each user arranges the home screen: **Customize** moves and hides every band, panel and figure tile, and an administrator can save a default layout for everyone (see « Each user's arrangement »).
- New model `bf.home.layout`, with its access rights and record rule.

### 18.0.2.2.0

- The hosting band counts as monitored only the services a probe actually measures: a service nothing probes, or whose host agent went quiet (`unknown`), no longer enters the availability figure, which used to drop with no outage behind it. On a database whose Hosting Management predates the coverage field, the band stays hidden instead of failing silently.

### 18.0.2.1.1

- No more empty horizontal scrollbar under "The figures" where the figures container scrolls (demo tenants): it gets back its half gutter, so Bootstrap rows fit inside it instead of overflowing it.
- The "Modules" band no longer shows its heading alone when no installed module brings a tile (tiles added by other modules through xpath count).

### 18.0.2.1.0

- Labels, messages and templates are written in English in the source; French ships in `i18n/fr_CA.po`. Meeting times, dates, amounts and months follow the reader's language and locale.

### 18.0.2.0.1

- A section the reader has no right to read is absent, not "unavailable", and no longer writes an `AccessError` traceback to the log on every home load.
- The raw-SQL accounting tiles and the optional security-advisory tile (read in `sudo`) require a group, since record rules do not apply to them.
- The knowledge tile reads credential expiry only with access to the credential vault, and keeps its review figures otherwise.
- The figure-tiles test that targeted the absorbed `bf_dashboard` action now targets `bf_home`'s own.
