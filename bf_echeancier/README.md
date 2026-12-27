# Schedule ahead (`bf_echeancier`)

What is coming up: routines and maintenance for the weeks ahead, on a single
timeline.

## Why

A hosting maintenance schedule only knows its **next** due date, and a
recurring task exists as **one** occurrence: Odoo creates the next one when
this one is closed. So no screen can say how many deadlines will fall next
week, or which of the coming weeks will be the heaviest.

## What it does

* A **What's coming up** screen under **Project › Schedule**, which projects
  hosting maintenance and recurring tasks over 4, 8 or 12 weeks, with the load
  of each week. A separate bridge can add a second entry under the hosting
  maintenance menu.
* Filters: work or personal, hosting or routines, only mine.
* Overdue items first, in their own section.
* A **What's coming up** band on the Symbifox home screen (`bf_home`): the
  deadlines of the next seven days and the heaviest week.

Occurrences are computed with the same rule that will create them, and the two
sources do not recompute alike:

* a hosting maintenance restarts from the day it is **done**: an overdue
  maintenance done today comes back at today + frequency;
* a recurring task restarts from its **deadline** (deadline + interval),
  whatever day it is closed, exactly as Odoo does, including the UTC date it
  compares to "repeat until" and the month-end drift (a monthly task started on
  August 31 falls on September 30, then October 30).

A routine is personal when it has no project, or when its project carries the
**Personal project** box. The project's name decides nothing.

## Who sees what

Everything is read with the reader's own rights: tasks and maintenance
schedules the reader cannot open are not projected. Only the recurrence
settings of a task the reader already sees are read with elevated rights
(interval and end date), because an internal user without the Project group can
read their tasks but not `project.task.recurrence`.

## What it does not do

It writes nothing. A "planned" occurrence does not exist in the database yet:
it will be created when the previous one is done. It does not move a deadline
to smooth the load.

## Requirements

`project` and `bf_home`. Hosting maintenance (`hosting_management`) is read
when it is installed, never required.

## Languages

The module is written in French; there is nothing to translate into `fr_CA`.

## Licence

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
