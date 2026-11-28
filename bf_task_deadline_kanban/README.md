# BF Task Deadline Kanban

Drag a task to another date column of the kanban, and its deadline moves there.

## Licence

LGPL-3: see `LICENSE`.

## Why

Group the task kanban by deadline (*Group By → Deadline: Day*) and you get a
board that reads like a planner: one column per day, the tasks due that day
under it. It is the natural place to reschedule. Odoo 18 does not let you:

- **A date column refuses a dropped card.** The kanban only moves records
  between groups of a `char`, `boolean`, `integer`, `selection` or `many2one`
  field (`MOVABLE_RECORD_TYPES`). Grouped by a date, the board is read-only.
- **Where Odoo's kanban does move a record into a date column** (the CRM
  *Forecast* view does), it writes the end of that column: the last day for a
  date, the last second (23:59:59) for a datetime. On a task deadline that
  carries an hour, the hour would be gone.
- **An empty day is not a column.** Only days that already hold a task are
  drawn, so the free day you want to move a task to is exactly the one that
  is missing.

## What it does

In any task kanban grouped by **deadline** (by day, week, month, quarter or
year), a card can be dragged to another column. Its deadline moves into that
column.

- **The task keeps its local time.** Only the date changes, computed in the
  time zone of the person who drags it, daylight-saving changes included.
- **By week**, it keeps its weekday: a Wednesday stays a Wednesday.
- **By month, quarter or year**, it keeps its day of the month, bounded by the
  end of the target month (31 January → 28 February).
- **A task without a deadline**, dropped on a date, takes the last second of
  that column, the value Odoo's kanban gives a datetime column.
- **Today and the next 14 days stay visible, even empty**, so a task can be
  dropped on a free day. By week, that is 6 weeks; by month, 3 months. By quarter and by
  year, only the columns that hold tasks are drawn. Beyond the window no gap
  is filled: a single task due years from now would otherwise draw thousands
  of empty columns.
- The window starts from **the person's own today**, in their time zone.
- **A column that holds tasks is never folded because of the window.** The
  kanban opens at most 10 columns and folds the rest. Empty days only take the
  places the columns with tasks leave free, and the others arrive folded. A
  folded column still takes a dropped card.
- **No window when the filter is about the deadline** (*Late*, *Today*,
  *This week*…): the filter already decides which days are shown.
- Columns follow the order of the view, ascending or descending.

The move is refused, the card goes back to its place and a message says why:

| Case | Message |
| --- | --- |
| Dropped in the *None* column | open the task and clear the field |
| The deadline is computed (a `bf_schedule_mode` field set to `computed`) | switch it to a manual deadline first |
| The task changed in the meantime (its deadline is no longer in the source column) | reload the view |
| The person cannot write the task | Odoo's access error |

Empty columns are only added to the task **kanban**. The list, pivot and
graph views grouped by deadline receive none.

### With BF Time of Day

When [`bf_time_of_day`](../bf_time_of_day) is installed and the task carries a
time slot, that module rewrites the hour after the move, exactly as it does
after an edit in the form: it applies the slot of **the person who drags**, in
**their** time zone. Example: a task set to *Midday* by someone in Toronto, on
10 December at 12:00 EST, is dragged one day later by someone in Auckland. It
ends on 11 December at 18:00 EST — noon on 12 December in New Zealand. The
card still lands in the day that person aimed at.

## How it works

- **Server**: `project.task.bf_kanban_move_deadline(source, target, granularity)`
  receives the bounds of the two columns, as `web_read_group` returned them.
  The new deadline is computed in the person's time zone and written under
  their rights. `web_read_group` adds the empty columns when the kanban asks
  for them through the context key `bf_deadline_kanban`.
- **Client**: patches of the `project_task_kanban` view. `isMovableField`
  accepts `date_deadline`; `moveRecord` calls the server method instead of
  writing the end of the column, and puts the card back if it refuses; the
  progress bars are refreshed after a drop.
- Odoo's own gap filling (`fill_temporal`) is not used as is: with bounds and
  a time zone in the context, it compares naive and aware datetimes on a
  `Datetime` field and raises a `TypeError`. The module fills its window
  itself, and only when its context key asks for it.
- **Out of scope**: phones. Odoo turns off kanban drag and drop on small
  screens (`canUseSortable`).

## Known limits

- With a module that reschedules dependent tasks when a deadline changes,
  their cards only move when the view is reloaded. Dragging one of them before
  that is refused with *This task changed in the meantime*.
- A card being edited in quick-create is reloaded after the drop: unsaved
  input is lost.

## Dependencies

`project` only. A computed-deadline mode (`bf_schedule_mode`) and
`bf_time_of_day` are recognised when present; neither is required.

## Tests

`tests/test_deadline_kanban.py`: day, week, month, quarter and year moves,
daylight-saving change, month-end bounding, tasks without a deadline, every
refusal, access rights, the window in the person's time zone, folding, filters
on the deadline, descending order and malformed arguments. Column bounds are
always read from `web_read_group`, never rebuilt by hand, so the moves agree
with the columns Odoo actually draws.
