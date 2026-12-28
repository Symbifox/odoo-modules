# Automation Journal (`bf_automation`)

Odoo automation rules decline to act in **seven distinct places**, and four of
them leave no trace whatsoever. This module makes every one of them visible.

The problem is not that rules are hard to write. It is that an automation is
invisible in every direction: you cannot tell whether it ran, why it did not
run, which rules govern a given record, or who last changed them. The module
answers all four.

## The seven gates

A record travels through these checks in order and stops at the first one that
rejects it.

### Event triggers (`create`, `write`, `unlink`, recompute)

| # | Cause | Where Odoo decides | Visible without this module |
|---|---|---|---|
| 0 | Rule never considered: wrong model, wrong trigger, or **archived** | `_get_actions` (`active_test=True`) | no |
| 1 | State **before** the write does not match "Before Update Domain" | `_filter_pre` | no |
| 2 | State **after** the write does not match "Apply on" | `_filter_post_export_domain` | no |
| 3 | **The rule already ran on this record in this transaction** | `__action_done`, inside `_process` | no, by design |
| 4 | **Both domains match, but no watched field actually changed** | `_check_trigger_fields` | no |
| 5 | An action raised | the action loop in `_process` | stack trace only |

### Time triggers (cron)

| # | Cause | Where Odoo decides |
|---|---|---|
| 6 | **The date field is empty**: silent `continue` | `_check` |
| 7 | **The window has already passed**: `last_run <= record_dt + delay < now` | `_check` |

Gate 7 is the cruellest. Someone creates "remind me 3 days before the deadline",
the deadline is already in the past, and the reminder never fires. Not late:
never. And `last_run` advances per *rule*, not per record, so one late cron run
can swallow an entire batch permanently.

Gates 3, 4, 6 and 7 alone justify this module. The rest is polish.

## What the module gives you

### 1. Counters, always on

Two numbers per rule: how many times it was **considered**, and how many times
it **fired**. They cost one `INSERT ... ON CONFLICT` per evaluation and answer
the question nobody thinks to ask: has this rule ever done anything at all?

### 2. The "no effect" detector

A rule can be useless in two ways, and the counters only see one of them:

* evaluated many times, never fired: its condition never comes true;
* **no server action attached at all**: it filters, then executes nothing. Its
  fire counter looks perfectly healthy, because the empty action loop still
  counts as firing.

`base.automation.bfa_morte` crosses both signals and is searchable.

### 3. Trace sessions

Logging every evaluation permanently would grow a table at the rate of the
database's writes. So the detailed journal works like a packet capture: you
open a session by hand, bounded in time (24 hours maximum), reproduce the
problem, and read the result. Outside a session, only the counters run.

A session can target one rule, one model, or everything.

### 4. The leaf explainer

`filtered_domain` only answers yes or no. To name the guilty condition, the
module splits the domain into leaves and re-evaluates them one at a time,
reporting the first that excludes the record:

> Rejected: the rule expects `stage_id` = Done.

* Pure-AND domains cover the vast majority of real cases, and **100%** of the
  domains Odoo generates itself (`on_stage_set` and friends compute
  `filter_domain` literally as `[(field, '=', value)]`).
* For a domain containing `|` or `!`, the module does not guess. No single leaf
  is "the" reason, so it reports each leaf's truth value and lets you judge.
  Degrading honestly beats naming a culprit at random.

### 5. Dry run

"Would this rule fire on this record?" costs nothing and is completely safe,
because all four filters are **pure predicates**. The dry run stops before the
action loop: no savepoint, no side effects, no intercepted email. Simulating the
*decision* is free; simulating the *actions* would not be, and that is not what
this does.

The dry run is also the only place that sees the time gates. On the cron path a
record dropped for an empty date or a closed window never reaches the journal at
all, and "will never fire, the window closed on 12 August" is the answer that
actually helps.

Gates 3 and 4 are out of reach of a dry run, and the module says so rather than
bluffing: they only mean something during a real write.

### 6. Rule history

`base.automation` inherits `mail.thread` and `mail.activity.mixin`, so a rule
has a chatter and its own change log. Only the fields that change the rule's
**decision** are tracked: `active`, model, trigger, both domains, the watched
fields, the date field and its delay, and the attached actions. Description and
cosmetics are not, because a busy log is a log nobody reads.

That closes a real gap. On a live database, a rule sending critical tickets
to a push channel was found disabled with no record of who did it or when,
because `base.automation` inherited nothing at all.

Tracking a rule is not enough on its own: the body of an action lives on
`ir.actions.server`, a separate record with no chatter, so a rule can stay
identical to the letter while its effect is rewritten. The module therefore
echoes action changes onto the rule's own chatter: which settings changed, and
their values when they are short and safe. The Python code and the webhook URL
are reported as changed **without their contents**, one because it is long, the
other because it sometimes carries a token.

⚠️ The echo is silenced under `install_mode`, which `_load_records` sets for
every data-file load. Without that guard, installing or upgrading any module
that ships automation rules would fill their chatters with changes that are not
changes.

### 7. Which rules govern this record?

The dry run answers for one rule. This answers in the other direction: pick a
model and a record id, and get every rule that targets that model, archived ones
included, each with its verdict on that specific record. It is the question you
actually ask when a quotation changes stage on its own.

The record is read **with the asking user's own rights**, and nothing about it
is returned when they cannot read it. The rules themselves are read in `sudo`:
they are configuration, not data, and the journal already exposes their names to
the same audience.

### 8. Building a rule without writing one

The journal, the dry run and the governance view all answer questions about
rules someone else wrote. The catalogue lets a client write them, safely.

A rule has two cells that are weapons: `code` runs arbitrary Python as root, and
`webhook` opens an unrestricted network egress. Neither belongs in a client's
hands, and no amount of good intentions substitutes for a mechanism.

So a **template** describes what can be done and how it is asked, and it does
four jobs at once: it is the whitelist (trigger and action type come from closed
selections), the parameter schema (the two to four business questions and the
type of each answer), the source of prose (the sentence describing the
instantiated rule), and the re-editing mechanism (the answers are kept, so you
reopen the questions instead of rewriting the rule).

An **instance** holds the answers and builds the rule in `sudo`. The author
never sees a domain or a server action, and holds no write access at all on
`base.automation` or `ir.actions.server`.

🔴 **The decision that carries the rest**: a template does not store a domain
with holes to be filled by string interpolation. That would reopen the very door
being closed, because whoever controls the text of a domain controls what the
rule reads. A template stores a **structured shape**: every domain leaf and
every action value is either a constant or a reference to a typed parameter.
Instantiation replaces the references with Python values and assembles the
domain. No author's answer ever reaches an `eval`, or a domain as text.

Three barriers, none decorative:

* the action type comes from a selection that contains neither `code` nor
  `webhook`;
* the fields a template may set on its server action are filtered against a
  per-action-type whitelist, so a template tampered with directly in the
  database is refused **at build time**, not merely hidden in the interface;
* the author has no rights on the rule models, measured rather than assumed.

Deleting an instance deletes the rule it produced. An orphan rule still running
with nothing to explain where it came from is exactly the blind spot this module
exists to remove.

One example template ships, on `res.partner`. That is deliberate: catalogue
content is tenant-specific, and a genuinely useful template targets
`project.task` or `crm.lead`, whose modules this one does not depend on.
Shipping those would trade a hard dependency for content, which is the mistake
already paid for once with `calendar` in earlier tests.

## Who gets to see this

Odoo reserves `base.automation` to the Settings group, and for good reason: a
rule's name and above all its conditions describe the business ("escalate if the
customer is in arrears", "the rule expects stage = Lost"). The journal, the dry
run and the governance view make all of that readable. Leaving them on the
Employee group would have undone that decision of the core without saying so,
and an audit confirmed it did: an employee who could not read `base.automation`
at all was reading rule names and domain values through both wizards.

Hence two groups, **granted to nobody by default**. `group_lecteur` carries read
on the journal, the outcomes, the counters, the trace sessions and the
catalogue, plus full use of the two wizards. `group_auteur` adds the right to
instantiate a template, and implies the reader. Settings implies the author, so
administrators keep everything. The self-service tier the design called for is
still available, but it becomes a decision taken tenant by tenant rather than a
side effect of installing the module.

| | portal | employee | reader | author | settings |
|---|---|---|---|---|---|
| journal, outcomes, counters, traces | . | . | read | read | full |
| catalogue of templates | . | . | read | read | full |
| instances and their answers | . | . | read | full | full |
| dry run, governance | . | . | full | full | full |
| `base.automation`, server actions | . | . | . | . | full |

Measured on five roles, not asserted: the author creates instances and rules get
built, and holds nothing at all on `base.automation`.

Opening a trace session stays with Settings alone: reading is not arming, and a
session writes the detail of every evaluation in the fleet.

## Privacy

Nothing confidential is stored, deliberately. A journal line points at a record
the reader may not be allowed to see, so the module stores:

* the numeric id, **never the name**;
* the guilty leaf as `(field, operator, expected)`, which comes from the
  **rule's own configuration**, not from the record;
* **never** the record's actual value.

The name and the explanation sentence are resolved at read time, through the
reader's own access rights, record by record. A record outside your reach reads
as "Enregistrement 123, non accessible" and the journal stays useful without
leaking.

One exception, named rather than hidden. `erreur` holds the raw text of the
exception, which the module neither writes nor controls: a business `UserError`,
a database constraint quoting the offending value, a `ValidationError` naming a
customer. A fake IBAN dropped into a `UserError` was found in the table and
readable with nothing but the Employee group. The field is therefore restricted
to `base.group_system`, and `erreur_type` carries the exception class alone so
the journal stays readable without the message.

⚠️ Residual, stated rather than buried: that message **is stored**, so it
travels into backups. It is written by the out-of-transaction cursor, which
commits on its own account, so it also survives the rollback of the write that
produced it.

## Design notes

### Four overrides, one model

The module overrides `_filter_pre`, `_filter_post_export_domain`, `_process` and
`_check` **on `base.automation` itself**. It never patches the `create`/`write`
methods that `_register_hook` grafts onto watched models: those are rebuilt
inside closures every time a rule changes, and chasing them across dozens of
models would be a moving target. Four overrides, one model, nothing else touched.

### A failing counter must not poison the transaction

`_incrementer` writes by raw SQL upsert and swallows its exceptions, on the
grounds that a counter must never break the business write that triggered it.
Swallowing the Python exception does not achieve that. A rejected statement (a
foreign key pointing at a rule another session deleted meanwhile, a lock, a
serialisation failure) aborts the transaction at the PostgreSQL level, and
everything after it fails with `InFailedSqlTransaction`, business write
included. Measured on a foreign-key violation: the `try/except` gave the
illusion of a harmless counter and broke the transaction anyway. The statement
now runs inside `cr.savepoint(flush=False)`; `flush=False` matters, because this
runs from `_process` and an ORM flush here would re-enter the very engine being
measured.

### The failure log needs its own cursor

When an action raises, Odoo re-raises after `_add_postmortem` and the whole
transaction rolls back, **including the journal line that explains what just
happened**. The failure trace is exactly the row you would lose. So it is
written on a fresh cursor that commits on its own account.

That cursor only sees committed data. If the rule itself was created inside the
still-open transaction (a data load, a script), the foreign key does not resolve
and the insert is refused. Rather than lose the trace, the module rewrites it
without the link: the rule's name is already in the row, and a trace without a
link beats no trace at all.

⚠️ The row is also **invisible from the transaction that produced it**. That
transaction took its snapshot before the separate cursor committed, so a
`SELECT` issued from it returns nothing under READ COMMITTED. A probe that looks
for the trace without closing its own transaction first will conclude, wrongly,
that nothing was written.

### No stored counter on the rule

A stored field written on `base.automation` at every fire would be an ORM write
on a model the automation engine itself watches, and it would take a lock on the
rule's row in every transaction that touches it. The counters live in a flat
table written by raw SQL upsert instead.

Remaining caveat, stated rather than hidden: two concurrent transactions
touching the same rule serialise on its counter row. With a few dozen rules this
is immaterial. On a fleet where one rule is hit by hundreds of parallel writes,
it would need append-only rows plus aggregation. Not done, on purpose: that is
paying in advance for a problem nobody has.

### Explanation cap

Explaining a rejection costs one `filtered_domain` per leaf per record. Past
`LIMITE_EXPLICATIONS` (50) records in one evaluation, the module records the
gate without the leaf. The first fifty say everything the next five hundred
would.

### One line per engine pass

A write traverses `_filter_pre`, `_filter_post_export_domain` and `_process`:
three methods, one event, one journal line. An accumulator carried by the cursor
holds the evaluation together across the three.

Note that a single write can make the engine pass more than once, because a
stored computed field recalculation re-enters it. Each pass gets its own line,
and the second one is normally recorded as gate 3 (already done). That is not a
duplicate: it is the recursion guard becoming visible, which is the point.

## Retention

The journal is a diagnostic tool, not an archive. A daily cron purges
evaluations and finished trace sessions older than the
`bf_automation.retention_jours` system parameter (90 days by default).
Retention is a setting, not a constant: a fleet that audits keeps longer than a
fleet that debugs.

⚠️ A value that cannot be understood falls back to the default, never to the
widest possible purge. The first version clamped with `max(1, int(value))`,
which turned `-5` or `0` into a one-day retention and silently destroyed the
journal. Anything non-positive or unparseable now returns to 90 days and logs a
warning.

## Testing

106 tests, and **63 mutations all caught** in one pass: 36 against the journal,
the trace sessions, the explainer and the dry run, 15 against the history,
governance and the audit fixes, 12 against the catalogue.

⚠️ The first 36 were run because "10 mutations all caught" was a **handoff
claim**, inherited from a note rather than measured here. Two survived, and both
were real coverage gaps: nothing proved that a trace scoped to one rule does not
log the whole fleet, and nothing proved that a forbidden record in a batch does
not erase the names of the readable ones next to it. Both now have a test.

Beyond the unit suite, the module is checked by invariants rather than journeys:

* **static**: no duplicate definition, no unmotivated broad `except`, every
  `_()` format string actually formatted, `Markup` placeholders matching their
  arguments, every data file declared in the manifest, every model covered by an
  access rule;
* **dynamic, on a live bench**: every view composes, every menu points at a live
  action, the purge cron runs, a hostile retention value falls back, the counter
  invariant holds, no record name reaches any text column of the journal, trace
  bounds are inclusive and "stop now" really stops, the 24 h cap holds, gates 1
  to 4 each produce their motive, gates 6 and 7 show up in the dry run, "no
  effect" partitions the active rules exactly, purge cascades, deleting a rule
  leaves the journal standing, the explainer names a leaf on pure-AND and
  refuses on OR, disabling a rule leaves a tracked value, and the action echo
  speaks except under `install_mode`;
* **security, by role**: an access matrix for portal, employee, reader and
  settings across every model, every public (therefore RPC-dispatchable) method called from both
  roles, HTML payloads pushed through rule names and domain values into both
  `sanitize=False` sinks, and the journal read by an employee holding no rights
  at all on the watched model.

⚠️ A check that examined nothing is reported as a **harness failure**, not as a
pass. Three real defects in this module were found only because a probe that
looked green was forced to say how many things it had actually looked at. Durability of the out-of-transaction
failure log is proven by a probe run outside the test suite, because it cannot
be proven inside it: `registry.cursor()` returns a genuinely separate cursor
outside test mode, whose rows would be committed for real and pollute the
database, while in test mode `TestCursor.close()` issues a `ROLLBACK TO
SAVEPOINT` that erases them. Neither proves anything useful. The unit test
verifies the contract; the probe verifies the durability.

⚠️ Creating a `base.automation` record in a test grafts `create`, `write` and
`_compute_field_value` onto the watched model's class, and those survive the
rollback. Tests must call `self.env['base.automation']._unregister_hook()` in
`tearDown`, exactly as Odoo does for its own `base_automation` tests.

## Dependencies

`base_automation` and `mail`. The second arrives with the rule chatter; it is
installed on every tenant, so it restricts nothing.

⚠️ The two mail mixins go together or not at all. `mail.thread` alone still
lets an activity be created on the model, invisibly, and a single one is enough
to bring down the whole `mail_activity_board` activity view.


## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.automation.essai`
- `bf.automation.gouvernance`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Who may apply, suspend, resume or reload (18.0.3.0.2, 18.0.3.0.3)

*Apply*, *Suspend* and *Resume* write the rule as superuser, since an Author
holds no right on `base.automation`. Up to 18.0.3.0.1 nothing checked the caller
first, and the buttons carry no group: a **Reader** could suspend or resume any
rule (fixed in 18.0.3.0.2) or apply an instance (fixed in 18.0.3.0.3), from the
form or over RPC. These gestures now require the caller's write right on the
instance (Author and above). The rule an instance acts on (`automation_id`, and
the `applique` flag) is set by *Apply* alone: since 18.0.3.0.3 an Author can no
longer point an instance at another rule over RPC, which would have let them
suspend, rewrite or delete that rule as superuser. Reloading the template
catalogue (`charger_le_catalogue`), also public and also run as superuser, is
now reserved to administrators; install and migration run as superuser and are
unaffected. Tests: `tests/test_droits_des_gestes.py`.

## License

Business Source License 1.1, converting to LGPL-3.0-or-later on 2028-12-26.
See `LICENSE`.
