# BF Timesheet Timer

A modern, OWL 2-based global timesheet timer for Odoo 18 Community & Enterprise. Provides a navbar systray widget with live counters, multi-timer support, quick task selection, and a smart stop dialog with automatic rounding.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.timer.stop.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## License

LGPL-3 — see [LICENSE](#license-text) below.

## Features

### Global Systray Timer
- Live-updating timer displayed directly in the Odoo navbar, visible from any screen
- Hourglass icon when idle; pulsing green dot + task name + elapsed time when active
- Orange static dot when all timers are paused
- Click anywhere on the widget to open the dropdown (including when a timer is active)
- Timer counter is computed client-side from the start time (no RPC per second)

### Pause / Resume
- Pause a running timer without stopping it — elapsed time freezes
- Resume picks up where it left off (accumulated seconds preserved across multiple pause/resume cycles)
- Pause button (orange) and Resume button (green) next to each timer in the dropdown
- "Pause" badge displayed on paused timers in the dropdown and navbar

### Multi-Timer Support
- Track time on multiple tasks simultaneously
- Badge counter shows the number of active timers
- Optional confirmation dialog when starting a second timer (dismissable with "Don't ask again")
- **Delete the closed ones** (1.15.0): when at least one of your running or paused
  timers is on a completed or cancelled task, a button next to "Stop the red ones" deletes
  those timers without a timesheet, after a confirmation (their time is not recorded).
  Only your own timers; a timer waiting in its stop dialog is left alone. Those timers'
  lines are struck through in the menu.

### Recent Tasks (Top 10)
- Dropdown shows your 10 most recently used tasks based on timesheet history
- One-click Play button to start a timer; switches to Stop if a timer is already active for that task
- All task names are clickable for navigation to the task form

### Smart Stop Dialog
- When stopping a timer from the **systray dropdown**, an OWL dialog appears instantly in the current window
- When stopping from a **task form or kanban**, an Odoo wizard dialog opens instantly (no polling delay)
- Both dialogs show:
  - Project and task info
  - Raw elapsed time
  - Editable hours and minutes (pre-rounded based on configurable rounding settings)
  - Clickable **description presets** (configurable chips)
  - Pre-filled description (task name)
- Three actions:
  - **Confirm**: creates a standard `account.analytic.line` timesheet entry
  - **Discard**: deletes the timer without creating a timesheet
  - **Cancel**: re-activates the timer so it continues counting, without losing the time already counted
- **The elapsed time is frozen when you stop**, not when you confirm: a dialog left open for an hour still proposes the duration at the moment of stopping, and a timer paused before stopping is not counted twice
- The timesheet line is dated **the day the timer first started, in the user's time zone** (UTC when the user has none), not the day of the last resume
- The `claimed_at` mechanism ensures only one window opens the dialog: a timer whose dialog is already open elsewhere is not offered again for 5 minutes, but it stays listed with its frozen duration

### Description Presets
- Quick-fill chips above the description field in both stop dialogs
- Default presets: Developpement, Reunion, Support, Revision
- Configurable via **Timesheets > Description Presets** menu (managers can add/edit/remove)
- Clicking a preset replaces the description; the field remains freely editable

### Pinned Tasks
- Star icon on each task in the recent tasks list to pin/unpin favorites
- A task the user can no longer read is refused when pinning, and silently left out of the list if it becomes unreadable later (it used to break the systray for that user)
- Pinned tasks always appear first in the dropdown, regardless of recent activity
- Per-user: each user manages their own pinned tasks
- Pinned tasks that have no recent timesheets are still shown (fetched via ORM)

### Form & Kanban Buttons
- **Start** (green play) / **Stop** (red stop) buttons on the task form header
- **Start** / **Stop** buttons on each kanban card in the pipeline view
- Buttons appear conditionally based on whether a timer is active for the current user on that task
- Starting a duplicate timer on the same task is blocked with a clear error message

### Visual Indicators
- Pulsing green dot when a timer is active
- Progressive color coding: normal (< 1h), orange (1-2h), red (> 2h)
- Today's and week's total hours displayed in the dropdown footer
- Closed/cancelled tasks shown with strikethrough and reduced opacity
- Browser tab title remains unchanged (no timer overlay on `document.title`)

### Keyboard Shortcut
- `Ctrl+Shift+T` to toggle start/stop the most recent timer

## Requirements

- Odoo 18.0 (Community or Enterprise)
- Modules: `hr_timesheet`, `project`, `base_setup`, `bf_onboarding_base`

## Installation

1. Copy or clone the `bf_timesheet_timer` directory into your Odoo addons path.

2. Update the module list:
   ```
   Settings > Technical > Update Apps List
   ```

3. Install the module:
   ```bash
   odoo -d YOUR_DATABASE -i bf_timesheet_timer --stop-after-init
   ```

4. Restart Odoo and hard-refresh your browser (`Ctrl+Shift+R`).

## Configuration

No configuration is required. The module works out of the box for any user in the **Timesheets / User** group (`hr_timesheet.group_hr_timesheet_user`).

The module automatically resolves the employee record using the same logic as Odoo's native timesheet creation: it first checks `self.env.user.employee_id`, then searches across all companies the user has access to (`self.env.companies`). No manual employee configuration is needed beyond what Odoo already requires for timesheets.

### Rounding Settings

Configurable via **Settings > Feuilles de temps** (visible to Timesheets managers):

| Setting | Options | Default | Description |
|---------|---------|---------|-------------|
| **Mode d'arrondi** | Aucun / Arrondir toujours / Arrondir sous un seuil | Arrondir toujours | Controls when rounding is applied |
| **Increment d'arrondi** | 1 / 5 / 10 / 15 minutes | 5 minutes | Rounding granularity |
| **Seuil d'arrondi** | Integer (minutes) | 30 | Only visible in "Arrondir sous un seuil" mode; durations above this threshold are not rounded |

### Description Presets

Managers (Timesheets / Approver) can add, edit, or remove description presets via **Timesheets > Description Presets**. Regular users can see the presets but cannot modify them.

## Usage

### Starting a Timer

**From the systray dropdown:**
1. Click the hourglass icon in the navbar
2. Find your task in the "Recent Tasks" list
3. Click the green Play button

**From a task form:**
1. Open any task with timesheets enabled
2. Click the **Commencer** button in the header

**From the kanban pipeline:**
1. Find your task card
2. Click the green Play button in the card footer

**Via keyboard:**
- Press `Ctrl+Shift+T` to start a timer on your most recent task

### Stopping a Timer

**From the systray dropdown:**
1. Click the systray widget in the navbar to open the dropdown
2. Click the red Stop button next to the timer

**From a task form or kanban:**
1. Click the **Arrêter** button (the wizard dialog appears instantly)

**Via keyboard:**
- Press `Ctrl+Shift+T` to stop the currently active timer

### The Stop Dialog

When you stop a timer, a dialog appears with:
- The raw elapsed time
- Pre-rounded duration (editable)
- Description field (pre-filled with the task name)

Choose one of:
- **Confirmer** — Saves the timesheet entry and deletes the timer
- **Supprimer** — Deletes the timer without saving anything
- **Annuler** — Closes the dialog and re-activates the timer

## Data Model

### `bf.timer`

Temporary records tracking active and pending timers. Records are deleted after confirmation or discard.

| Field | Type | Description |
|-------|------|-------------|
| `user_id` | Many2one (res.users) | Timer owner, indexed |
| `employee_id` | Many2one (hr.employee) | Associated employee |
| `project_id` | Many2one (project.project) | Task's project |
| `task_id` | Many2one (project.task) | Task being timed |
| `start_time` | Datetime | UTC start time |
| `is_active` | Boolean | `True` = running, `False` = stopped/pending |
| `is_paused` | Boolean | `True` = paused (elapsed frozen), `False` = running |
| `accumulated_seconds` | Float | Total elapsed seconds from previous run segments (before current start_time) |
| `description` | Char | Pre-filled with task name |
| `claimed_at` | Datetime | Set when a wizard claims the timer; prevents multi-window dialogs |

### `bf.timer.description.preset`

Configurable presets for quick-fill description chips.

| Field | Type | Description |
|-------|------|-------------|
| `name` | Char | Display label on the chip |
| `text` | Char | Text injected into the description field |
| `sequence` | Integer | Display order |
| `active` | Boolean | Soft-delete support |

### `bf.timer.pinned.task`

Per-user pinned task favorites. Unique constraint on `(user_id, task_id)`.

| Field | Type | Description |
|-------|------|-------------|
| `user_id` | Many2one (res.users) | Owner, indexed |
| `task_id` | Many2one (project.task) | Pinned task, cascade delete |
| `sequence` | Integer | Display order |

### `bf.timer.stop.wizard` (TransientModel)

Wizard for the instant stop dialog from form/kanban buttons.

| Field | Type | Description |
|-------|------|-------------|
| `timer_id` | Many2one (bf.timer) | Timer being stopped |
| `project_name` | Char | Read-only display |
| `task_name` | Char | Read-only display |
| `elapsed_display` | Char | Formatted raw elapsed time |
| `hours` / `minutes` | Integer | Suggested duration (editable) |
| `description` | Char | Pre-filled, editable |
| `preset_id` | Many2one (bf.timer.description.preset) | Onchange populates description |

### `project.task` (inherited)

| Field | Type | Description |
|-------|------|-------------|
| `bf_has_active_timer` | Boolean (computed) | Whether the current user has an active timer on this task |

### Output

Timesheets are created as standard `account.analytic.line` records — fully compatible with Odoo's native timesheet reports, invoicing, and all third-party modules.

## API Reference

All methods are `@api.model` on `bf.timer` and can be called via RPC:

```python
# Get active timers for the current user
env["bf.timer"].get_active_timers()
# Returns: [{"id", "project_name", "task_name", "task_id", "start_time_iso", "elapsed_seconds", ...}]

# Get top 10 recent tasks (pinned first, then recent, with is_closed/is_pinned flags)
env["bf.timer"].get_recent_tasks(10)
# Returns: [{"task_id", "task_name", "project_id", "project_name", "is_closed", "is_pinned", ...}]

# Start a timer (raises UserError if duplicate on same task)
env["bf.timer"].start_timer(task_id)

# Stop a timer (returns data for confirmation dialog, sets claimed_at)
env["bf.timer"].stop_timer(timer_id)

# Pause a running timer (freezes elapsed, accumulates seconds)
env["bf.timer"].pause_timer(timer_id)

# Resume a paused timer (resets start_time to now, keeps accumulated_seconds)
env["bf.timer"].resume_timer(timer_id)

# Get rounding configuration
env["bf.timer"].get_rounding_settings()
# Returns: {"mode": "round_all", "increment": 5, "threshold": 30}

# Confirm and create timesheet
env["bf.timer"].confirm_timesheet(timer_id, duration_hours, description)

# Discard without creating timesheet
env["bf.timer"].discard_timer(timer_id)

# Re-activate a stopped timer (clears claimed_at)
env["bf.timer"].reactivate_timer(timer_id)

# Get today's / this week's total hours
env["bf.timer"].get_today_total()
env["bf.timer"].get_week_total()

# Get active description presets
env["bf.timer"].get_description_presets()
# Returns: [{"id", "name", "text"}]

# Pin/unpin a task as favorite
env["bf.timer"].pin_task(task_id)
env["bf.timer"].unpin_task(task_id)
```

## Customization

### Changing Rounding Behavior

Rounding is now configurable via **Settings > Feuilles de temps** (no code changes needed). See [Rounding Settings](#rounding-settings) above.

### Changing the Number of Recent Tasks

Edit `static/src/js/bf_timer_service.js`:

```javascript
async function getRecentTasks() {
    return orm.call("bf.timer", "get_recent_tasks", [10]); // Change 10 to desired limit
}
```

### Changing Color Thresholds

Edit `static/src/js/bf_timer_systray.js`:

```javascript
getTimerClass(timer) {
    const elapsed = this.getElapsed(timer);
    if (elapsed >= 7200) return "bf-timer-danger";   // > 2h → red
    if (elapsed >= 3600) return "bf-timer-warning";   // > 1h → orange
    return "bf-timer-normal";
}
```

### Coexisting with another timer

This module adds its buttons to the standard `project.view_task_form2` and
`project.view_task_kanban` views only, so it never fights another module for the
same node. If a third-party timer already sits on those views, its buttons stay
visible next to ours until you hide them, with a view override of your own:

```xml
<record id="hide_other_timer_buttons" model="ir.ui.view">
    <field name="name">project.task.form.hide.other.timer</field>
    <field name="model">project.task</field>
    <field name="inherit_id" ref="THEIR_MODULE.their_task_form_view"/>
    <field name="arch" type="xml">
        <xpath expr="//button[@name='their_start_action']" position="attributes">
            <attribute name="invisible">1</attribute>
        </xpath>
    </field>
</record>
```

Keep that override in a separate small module that depends on both, rather than
adding it here: a dependency on a commercial third-party module would make this
timer impossible to install on databases that don't own it.

## Technical Notes

### Odoo 18 Compatibility
- Uses OWL 2 (`@odoo/owl`) component architecture
- Handles JSONB `name` fields (multi-language) in raw SQL queries
- Uses `Dropdown` component with `beforeOpen.bind` for lazy loading
- Registers systray with `force: true` to override existing entries

### Performance
- Timer counter is computed client-side from `start_time` (no RPC per tick)
- Service polls every 5 seconds (4 lightweight RPC calls) for pending timer detection
- Fallback poll every 60 seconds from the service layer
- `get_recent_tasks` uses a single aggregated SQL query + pinned task merge
- `_compute_bf_has_active_timer` uses a single SQL query with `ANY(%s)` for batch computation
- Description presets are cached client-side after the first load

### Security
- All RPC methods verify `user_id == current user` before any operation
- Only users in `hr_timesheet.group_hr_timesheet_user` can access `bf.timer`
- No `sudo()` calls — all operations run under the current user's permissions

## File Structure

```
bf_timesheet_timer/
├── __init__.py
├── __manifest__.py
├── README.md
├── data/
│   └── bf_timer_preset_data.xml         # Seed description presets
├── models/
│   ├── __init__.py
│   ├── bf_timer.py                      # bf.timer model + project.task extension
│   ├── bf_timer_description_preset.py   # Description preset model
│   ├── bf_timer_pinned_task.py          # Pinned task model
│   └── res_config_settings.py           # Rounding settings
├── wizard/
│   ├── __init__.py
│   ├── bf_timer_stop_wizard.py          # Stop wizard TransientModel
│   └── bf_timer_stop_wizard_views.xml   # Wizard form view
├── security/
│   └── ir.model.access.csv             # ACLs for all models
├── static/
│   └── src/
│       ├── js/
│       │   ├── bf_timer_service.js      # Reactive OWL service
│       │   ├── bf_timer_systray.js      # Systray component
│       │   └── bf_timer_stop_dialog.js  # Stop confirmation dialog
│       ├── xml/
│       │   ├── bf_timer_systray.xml     # Systray template
│       │   └── bf_timer_stop_dialog.xml # Dialog template
│       └── scss/
│           └── bf_timer.scss            # Animations, colors, layout
├── views/
│   ├── project_task_views.xml           # Form + kanban buttons
│   ├── bf_timer_description_preset_views.xml  # Preset management views
│   └── res_config_settings_views.xml    # Rounding settings UI
└── docs/
    ├── SERVICE_NOTE_2026-02-12.md       # Initial release note
    ├── SERVICE_NOTE_2026-02-13.md       # v1.3.0 release note
    └── SERVICE_NOTE_2026-02-14.md       # v1.4.0 — titlebar removal
```

## Changelog

### 18.0.1.14.1

- Each wizard is readable by its author only (see « Wizards are owner-scoped »).

### 18.0.1.14.0
- **Much lighter on the server.** The systray and the timer page each refreshed every 5 seconds, in every tab, visible or not. One 30-second rhythm now serves both; it pauses while the tab is in the background and catches up when the tab comes back. A timer stopped elsewhere (another tab, the phone) can take up to 30 seconds to show.

### 18.0.1.13.0
- **English source strings, French in `i18n/fr_CA.po`.** Odoo never translates into `en_US`, the source language: while the strings were written in French, an English-speaking user read this module in French.
- **Error messages are translatable.** They were plain French strings: an English-speaking user read "Tâche introuvable." They now go through the catalogue, as do the stop dialog's title and the pin/unpin tooltips.
- The "last used" label of a recent task (today, yesterday, N days ago) follows the user's language.
- Upgrading reloads the French catalogue; the onboarding panel, shipped as `noupdate` data, switches to English only where it still carries the shipped text.

### 18.0.1.12.0 (2026-09-14)
- **A stopped timer no longer grows.** Stopping used to leave the elapsed time to be recomputed from the start time at every read: a timer stopped at 10:00 and confirmed at 14:00 proposed four extra hours, and a timer paused before stopping was counted twice. The elapsed time is now folded into `accumulated_seconds` at stop, pending timers read that value, and **Cancel** restarts from now without losing what was counted. A migration freezes the timers already stopped at upgrade, once (guarded by a parameter, so a replayed upgrade does not freeze twice).
- **The timesheet date is the user's day.** Lines were dated with the UTC date of the last resume, so a timer started in the evening in Eastern time landed on the next day. They now take the day of the first start (`first_start`, new field) in the user's time zone.
- **Gestures check the timer's state**: pausing or resuming a stopped timer is refused, cancelling a running timer does nothing, stopping twice does not freeze twice.
- **Pins survive lost access**: pinning an unreadable task is refused, and pinned tasks that became unreadable are skipped instead of raising an `AccessError` in the systray. Project names are read the way Odoo displays a many2one, so a readable task in an unreadable project no longer breaks the list.
- **Multi-company**: starting a timer picks the employee of the task's company first.
- **One rounding rule everywhere**: `_duration_hours` is shared by the stop dialog, the wizard and the mobile API (25 minutes are written as 0.42 h).
- `get_pending_timers` now returns every pending timer with a `claimed` flag; the systray skips the claimed ones itself.
- Used by the new [`bf_timesheet_timer_mobile`](../bf_timesheet_timer_mobile) module, which serves the Symbifox Chronomètre Android app.

### 18.0.1.11.0
- **Full-page timer**: an app tile opens the timer as a page sized for a phone left on the desk, with a keep-screen-on toggle and browser full screen.

### 18.0.1.10.0 (2026-08-16)
- **Installs on its own, for good**: `sh_task_time_adv` (Softhealer, proprietary) is gone from `depends`, and so are the two `view_task_*_hide_sh_timer` overrides that were its only reason to be there. The 18.0.1.9.0 release had reintroduced both, which made the module impossible to install on a database that does not own that commercial module. Those overrides now belong to a separate bridge module kept outside this repository, so the timer stays self-contained here.
- Added a [Coexisting with another timer](#coexisting-with-another-timer) section showing how to hide another module's buttons from your own module.
- Dropped a stale `# MIT` comment next to the `license` key. The licence is LGPL-3, as `LICENSE` and this README always said.

### 18.0.1.8.1
- **Dropped the `sh_task_time_adv` (Softhealer) dependency**: the module no longer depends on the proprietary Softhealer timer. Removed the two `view_task_*_hide_sh_timer` inherited views (their only purpose was to hide Softhealer's Start/End buttons). The native OWL timer is self-contained and needs neither. Fixed the `license` metadata comment (LGPL-3, not MIT).

### 18.0.1.8.0
- **Systray bulk stop**: "stop-all" and "stop-red" buttons added to the systray dropdown to stop every running timer (or only the over-threshold red ones) at once.

### 18.0.1.7.0
- **Onboarding panel**: added a `bf_onboarding_base` onboarding step for the timer; now depends on `bf_onboarding_base`.

### 18.0.1.6.0 (2026-03-04)
- **Pause / Resume**: Pause a running timer without stopping it; elapsed time freezes and resumes from where it left off. Pause/resume buttons in the systray dropdown, orange dot indicator when all timers paused.
- **Configurable rounding**: Settings > Feuilles de temps lets managers choose rounding increment (1/5/10/15 min) and mode (none / round all / round below threshold).
- **Selective rounding**: "Round below threshold" mode only rounds durations shorter than a configurable threshold (default 30 min); longer durations pass through unrounded.
- **Dynamic stop dialog**: Minimum rounding message now reflects the configured increment instead of hardcoded 5 minutes.

### 18.0.1.5.0 (2026-02-18)
- **Employee lookup fix**: Aligned employee resolution with Odoo's native timesheet logic. Now uses `self.env.user.employee_id` first, then falls back to searching across all accessible companies (`self.env.companies.ids`) instead of only the current company. Fixes "Aucun employe associe" error for users whose employee record is in a different company.

### 18.0.1.4.0 (2026-02-14)
- **Removed titlebar timer**: The browser tab title no longer displays the elapsed time (`[00:12:34] Page Title`). The tab title stays at the default Odoo value at all times.

### 18.0.1.3.0 (2026-02-13)
- **Instant stop dialog**: Stopping from form/kanban now opens a wizard dialog instantly in the current window only (no more polling delay or multi-window duplicates)
- **Description presets**: Clickable chips (Developpement, Reunion, Support, Revision) above the description field in both stop dialogs; configurable via menu
- **Pinned tasks**: Star icon to pin/unpin favorite tasks that always appear first in the dropdown
- **Comma truncation fix**: Changed `t-on-change` to `t-on-input` on description/hours/minutes fields to prevent value loss during re-renders
- **Closed task styling**: Tasks with state `1_done` or `1_canceled` shown with strikethrough and 50% opacity
- **Duplicate prevention**: Starting a second timer on the same task raises an error
- **`claimed_at` mechanism**: Prevents other browser windows from picking up a timer that's already being handled by a wizard (5-minute timeout for abandoned wizards)
- New models: `bf.timer.description.preset`, `bf.timer.pinned.task`, `bf.timer.stop.wizard`

### 18.0.1.2.0 (2026-02-12)
- Systray widget now always opens the dropdown on click, even when a timer is active
- Previously, clicking the task name in the navbar navigated to the task form instead of opening the dropdown

### 18.0.1.1.0 (2026-02-12)
- Added week total display alongside today's total in the dropdown footer
- Added task search/filter in the recent tasks list
- Added task stage badge and project color dot in recent tasks
- Added relative date labels for recent tasks

### 18.0.1.0.0 (2026-02-12)
- Initial release
- `bf.timer` model with full lifecycle (start → stop → confirm/discard/cancel)
- OWL 2 systray component with live counter, dropdown, and recent tasks
- Stop dialog with 5-minute rounding and 3-action workflow
- Start/Stop buttons on task form and kanban views
- Progressive color coding (normal → orange → red)
- Keyboard shortcut `Ctrl+Shift+T`
- Pending timer detection for form/kanban button stops

## Credits

Authored and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as productivity tools during development.

## License Text

```
This module is licensed under the GNU Lesser General Public License v3.0 (LGPL-3). See [LICENSE](LICENSE) for the full text.
```

## Disclaimer

This module is provided as-is, without warranty of any kind. Use at your own risk. Les services de consultation Blue Fox, Inc. assumes no liability for any damages arising from the use of this software.

## Support

For issues and feature requests, please contact Les services de consultation Blue Fox, Inc. or open an issue on the project repository.

---

<sub>Authored and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as productivity tools during development.</sub>
