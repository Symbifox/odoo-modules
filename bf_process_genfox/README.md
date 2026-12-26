# Process Mapping: Gen (`bf_process_genfox`)

`bf_process` carries the prose of the deliverable: assumptions, open questions,
findings. It is written by hand, and rightly so, but re-reading a seven-level
map to check that no assumption is missing is exactly the kind of work that gets
put off.

This module adds a **Refine with Gen** button on the process map form, on the
same principle as `bf_meeting`: a wizard collects free-form instructions, the
pass runs in the background, its state shows on the form, and the result is
posted to the chatter.

## What the pass touches, and what it does not

It works on **the prose of the deliverable**: cover, assumptions, open questions,
findings, plus the document's subtitle and footer. It **never touches the
diagram**: pools, lanes, nodes, flows and messages come from the interview
transcripts and have passed quality control.

⚠️ This is not just a line in a README. The module takes a fingerprint of the
diagram before launching and checks it again when the pass returns. If it moved,
the pass is marked as failed and the chatter says so, in plain words, before
anyone regenerates a document from it. An instruction that cannot be verified is
not a guarantee.

Two sections stay out of reach on purpose: `validation` is a sign-off form that
must arrive **empty** (writing names into it would be forging signatures), and
`annexe` carries pages taken from a specific source.

## A soft dependency, at two levels

1. **Module level.** It is a separate module that depends on `bf_process` and
   `bf_ai_bridge`. Without the assistant on the instance you do not install it,
   and `bf_process` knows nothing about it (a test reads the declared
   dependencies to keep it that way).
2. **Run time.** The button only appears when the assistant bridge's socket
   answers (`bf.ai.bridge.available()`). With the bridge down, the button
   disappears instead of offering a promise nobody can keep. Launching still
   refuses, legibly: a hidden button is not enough, the RPC call stays
   reachable.

⚠️ **`auto_install` is deliberately `False`.** An `auto_install` module dropped
into an addons path installs itself as soon as its dependencies are present,
carried in by anybody's `-i` or `-u` of some other module, without anyone having
decided it and without a backup taken. A test locks this.

## What the bridge has to provide

The pass itself runs outside Odoo, behind the host-side bridge that
`bf_ai_bridge` talks to. This module posts to the bridge's `/carto-assist`
endpoint with:

| Key | Content |
|---|---|
| `process_id` | the map to refine |
| `tenant` | system parameter `bf_process_genfox.bridge_tenant`, else `bf_meeting.bridge_tenant` |
| `triggered_by` | the login of the user who launched it |
| `user_notes` | the instructions typed in the wizard (capped at 4,000 characters) |

The bridge answers `{"status": "ok" | …, "message": "…"}`. The worker that
writes the prose back to Odoo is expected to write only the allowed section
kinds and to refuse any other loudly rather than skip it.

| System parameter | Default | Role |
|---|---|---|
| `bf_process_genfox.bridge_timeout` | 600 s | how long to wait for the bridge |
| `bf_process_genfox.stale_minutes` | 20 min | a pass silent for longer is considered lost, so the button comes back |

The instructions are also posted to the chatter as an internal note (no email),
as a durable trace.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.process.refine.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a colleague's
wizard until the autovacuum cron cleared it. The rule is global, like core's own
wizard rules, so administrators do not read others' wizard rows either. Tests:
`tests/test_wizard_owner.py`.

## Tests

```
odoo -d <db> -i bf_process_genfox --test-enable --test-tags /bf_process_genfox --stop-after-init
```

The guards are tested **negatively**, and each refusal checks the **message**
it raises, which proves it was the intended guard that spoke and not another
refusal further down the method.

## Languages

The form, the wizard and the chatter messages are written in French, the
language the module was built in; there is nothing to translate into `fr_CA`.

## Licence

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
