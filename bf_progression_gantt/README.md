# Progression: Gantt timeline (`bf_progression_gantt`)

A Gantt timeline of a project's tasks, grouped by the **progression steps** of
`bf_stepbystep_clients`. Odoo Community ships no Gantt view; this is an OWL client
action of its own, reachable from the *Progression* app, the *Project* app and a
button on the project form.

## What it shows

* **Bars, read-only**, derived from the dates tasks already carry: start =
  `date_assign` (or the creation date), end = `date_deadline` (or seven days
  after the start when there is none). Nothing is written back.
* **Fill** = progress: hours spent over hours allocated (`hr_timesheet`), or full
  once the task is done or cancelled.
* **Status colours**: done, cancelled, overdue, in progress, upcoming.
* **Dependency arrows** (`depend_on_ids`), within the project only.
* Lanes per progression step, with a trailing "Hors étape" lane for stages that
  carry no step; day / week / month zoom, a "today" line, tooltips, click to
  open the task.

## Access

The timeline follows Odoo's own project and task rights. The project list and
the tasks shown are chosen by the ORM with the reader's access rights and record
rules: a project or a task the reader cannot open in the Project app does not
appear here either, and asking for a project outside those rules is refused.

## Requirements

* `bf_stepbystep_clients` (progression steps)
* `project`, `hr_timesheet`

## Tests

```
odoo -d <db> -i bf_progression_gantt --test-enable --test-tags /bf_progression_gantt --stop-after-init
```

## Languages

The interface is written in French only, the language the module was built in.

## History

### 18.0.1.0.4

Up to 18.0.1.0.3 the two methods the timeline calls read in raw SQL with no
access check: any signed-in user could list every active project with its
client, and read the tasks, hours and assignees of any project by its id. Both
now go through the ORM with the caller's rights. The project name now follows
the reader's language instead of always reading the French one.

### 18.0.1.0.3: first release

## Licence

LGPL-3, see `LICENSE`.
