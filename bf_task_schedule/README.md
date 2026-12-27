# Relative task scheduling (`bf_task_schedule`)

A deadline that is computed from another task, and a dependency network that
finally says when it cannot be met.

## Why

Odoo 18 Community draws three things from a task dependency: the successor goes
to "Waiting" (`_compute_state`), a cycle is refused
(`_check_no_cyclic_dependencies`), and copying a project remaps the links. None
of them touches a date. On real project trees this shows up as successors due
*before* their predecessors, predecessors with no deadline at all, sub-tasks due
after their parent, and deadlines moved by hand thousands of times a year
without a single successor following.

## What the module adds

* **On the task**: a scheduling mode (manual by default), a source, an offset, a
  unit, the rule spelled out in words, and the network slack with the reason for
  any tension.
* **On the project**: an anchor date, an "armed" switch, the **Plan the
  network** wizard (preview, then write) and the **Network tension** report.
* **Everywhere**: the filters "Impossible deadline", "No slack" and "Linked,
  no deadline", and a menu entry under the project's reporting.

## Design decisions

* **The rule lives on the TASK, not on the link.** `task_dependencies_rel` only
  carries `task_id` and `depends_on_id`: neither a link type nor an offset can
  live there. It is also OpenProject's shape, which runs all its scheduling on a
  single relation type.
* **Manual is the default**, as in OpenProject since 15.4. A project is armed
  in one gesture, with a preview.
* **The time zone is the company's working calendar**, never the reader's:
  otherwise "+1 day" would give a different date depending on whether the person
  reads Odoo from Auckland or from Montréal.
* **The local time of day survives the shift.** The date moves, then the
  original time is re-applied, so a daylight-saving change does not move the
  deadline.
* **Writes are not tracked.** `date_deadline` is a tracked field: re-dating a
  thousand tasks would post a thousand messages. One summary message is posted
  per project instead.

## Confidentiality

Odoo 18 lets an internal user link their task to a task they cannot read, and it
renders a many2one's target name as superuser. Without care, "Tension due to"
would name someone else's private or HR task and the slack would reveal its
deadline. The module therefore holds to these rules:

* **A dependency or parent can only target a task the user can read**
  (`depend_on_ids`, `dependent_ids` and `parent_id`, on create and write, in
  every command form, context defaults included). Existing links are never
  removed; a copy drops an unreadable link or parent instead of failing.
* **A "parent", "sub-tasks" or "milestone" rule never crosses a project
  boundary**, for anyone, the nightly scheduler included.
* **A written date only comes from a source every reader of the computed task
  can read too**: a task of an open project (not "followers only"), with no
  company or the same company, readable by whoever triggers the computation.
  Nothing propagates *into* a "followers only" project.
* **The stored tension** (`bf_schedule_slack`, `bf_schedule_tension`,
  `bf_schedule_tension_label`, `bf_schedule_tension_source_id`) counts the whole
  network and **is restricted to administrators**.
* **What the views show** (`bf_schedule_visible_*`, "Computed from", filters,
  project count, report, preview) **is computed for the reader, over the tasks
  they can read only**.
* The module's computed fields and the wizards' many2one fields cannot be written
  by hand.
* An archived predecessor never counts in the visible tension, and neither does a
  parent from another project.

⚠️ As in Odoo's core, an `onchange` can still render the name of a record placed
in a wizard's many2one: nothing worse than an ordinary many2one, and nothing is
saved. The nightly scheduler runs as superuser and sees the whole network.

## Armed projects and floor dates

* **A project member can change a deadline in an armed project.** The
  bookkeeping writes that follow (the project's re-planning time and its summary
  message) run as superuser; the message is still signed by the person, and the
  deadlines themselves are written under their rights, on the tasks they can
  read. The rest of the project (arming, anchor, name) stays closed to them.
* **The summary message only names what every reader of the project can read**:
  tasks with no company or of the project's company.
* **"Never earlier"** (`bf_schedule_never_earlier`) and **"Not before"**
  (`bf_schedule_floor`): on a computed task, the rule never goes below the floor
  date. This is Microsoft Project's "start no earlier than", for a date outside
  your control (a tax filing, an annual meeting, a statutory delay). The floor is
  set from the current deadline when the box is ticked and only moves when you
  change it. A late predecessor pushes the deadline; once it is back, the
  deadline returns to the floor. A copy sets its own floor from its deadline, and
  a recurrence shifts it by the same interval as the deadline.
* **A task left unnamed in the project message keeps a trace**: it receives a
  note on its own thread.
* ⚠️ **Known limit**: in a project that is both shared on the portal and armed, a
  portal collaborator cannot change a deadline.

## What it does not do

No resource levelling, no global automatic scheduling, no task types or
effort-driven planning, no baselines, and no invented critical path: without a
planned start on every task of the network, the report says why it cannot
compute one.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.task.schedule.tension`
- `bf.task.schedule.wizard`
- `bf.task.schedule.wizard.line`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. Tests: `tests/test_wizard_owner.py`.

## Tests

```
odoo -d <db> --test-enable --test-tags /bf_task_schedule --stop-after-init
```

## Requirements

`project`, `resource`.

## Languages

The source strings are French: the module reads in French as shipped.

## Licence

Business Source License 1.1, see `LICENSE`.
