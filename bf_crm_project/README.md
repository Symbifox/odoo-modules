# Tasks linked to opportunities (`bf_crm_project`)

A bridge between CRM and Project. It installs itself when both are installed.

Teams that follow their prospects with project tasks, not only with activities,
see an opportunity in the CRM as abandoned while its follow-up lives in a task.
This module links the two.

## What it adds

**On the task** (every project, not one in particular)

- An **Opportunity** field under the customer. When the task has a customer, it
  offers the opportunities of the customer's company only.
- Choosing an opportunity copies its customer onto a task that has none. A
  customer already on the task is never replaced.
- An optional **Opportunity** column in the task lists, and a search on it.

**Linking on its own**

A task created with a customer whose company has **exactly one open
opportunity** is linked to it, whatever created the task: the screen, an
import, an integration, provided the task's project has **no customer of its
own** (a prospecting, onboarding or internal project). A project with a customer
is a mandate for that customer: its tasks are the work, not the follow-up of a
deal, and they are left alone, as are tasks without a project. Open means
active, an opportunity (not a lead), in a stage that is not won (or no stage).
With two open opportunities or more, nothing is guessed.
An opportunity of another company than the task's is never taken. The rule runs
when the task is created, not when its customer changes later.

Integrations that must not trigger it pass `bf_crm_project_no_autolink=True` in
the context.

**Copies and merges**

- Duplicating a task, or a project with its tasks, keeps each task's
  opportunity, subtasks included, also for a project user without sales
  rights. A copy reproduces its source: the automatic link never runs on it, so
  a link removed by hand stays removed.
- Merging opportunities moves the tasks of the absorbed ones to the opportunity
  that is kept.

**On the opportunity**

- A **Tasks** button counts the open tasks (any state but done or canceled,
  waiting included) and opens them, the opportunity filled in for a new task.
- The kanban card shows the **next deadline** among the open tasks, next to the
  activities; it turns red once the date is past.
- A **No Next Action** filter in the pipeline finds the open opportunities with
  neither an activity nor an open task that has a deadline. It sits in its own
  group of the search panel, so it narrows "My Pipeline" instead of widening it.

## Access

- The Opportunity field on the task is shown to salespeople only. A project user
  without sales rights opens a linked task normally and does not see the field.
- The Tasks button, the next deadline and the filter are shown to project users
  only. A salesperson without project rights opens the opportunity normally.
- Counts and deadlines read the tasks the user can see.

## Technical

- `project.task.opportunity_id` (many2one `crm.lead`, indexed, tracked).
- `crm.lead.task_ids`, `bf_open_task_count`, `bf_next_task_deadline`,
  `bf_next_task_overdue`, `bf_no_next_action` (computed, not stored; the last one
  is searchable).
- The next deadline is the task deadline read in the user's time zone.

## License

Business Source License 1.1, see `LICENSE`.
