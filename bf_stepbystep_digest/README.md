# bf_stepbystep_digest — Mandates without movement in the daily digest

Installs itself when `bf_stepbystep_clients` and `daily_todo_digest` are both
installed.

Adds a **Mandates without movement** section to the daily digest: the running
mandates past their own threshold of days without movement, the one that never
moved first, then the longest still. For each: the mandate (a link to it), the
client, how long it has been still, its threshold, and the last movement with
who made it.

What it lists is exactly what the progression dashboard marks *Slowing* or
*Inactive* for the recipient, read with the recipient's rights: nobody reads in
their email a mandate they could not see on the dashboard, and a user who is not
a project user gets no section. Paused and complete mandates, and those kept off
the dashboard, are never listed.

The threshold and what counts as a movement are set in `bf_stepbystep_clients`
(see its README, *Days without movement, mandate by mandate*).

The section shows only when there is something to list. **Include mandates
without movement**, in the *Tasks* group of the digest template's *Widgets*
tab, turns it off (v18.0.1.0.1: until then the box was on no form).

## Requirements

```bash
odoo -d <database> -i bf_stepbystep_digest --stop-after-init
```

Odoo dependencies: `bf_stepbystep_clients`, `daily_todo_digest`. It installs by
itself once both are there, but only on an install: on an upgrade (`-u`), name
it with `-i` in the same run.

⚠️ **It needs `bf_stepbystep_clients` 18.0.2.15.0 or later** (the threshold per
mandate and the flag it reads): upgrade both in the same run. `depends` cannot
carry a version floor.

## Languages

The module's labels are written in English, with a French catalogue
(`i18n/fr_CA.po`): the section, its columns and the switch on the digest
template read in French for a French-speaking recipient.

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2028-12-20, this version converts automatically to
  **LGPL-3.0-or-later**.
