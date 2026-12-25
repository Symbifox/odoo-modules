# Symbifox — Team Spaces (`bf_team_space`)

Members-only discussion channels for every department and every project, kept up to
date automatically in Odoo Discuss.

## What it does

- **One channel per department**: its people (employees with a user) and its manager,
  sub-departments included.
- **One channel per project**: its manager, the people assigned to its open tasks and
  its internal followers. Each project can opt out (*Team channel* in the project's
  settings tab, shown only while *Team channel per project* is on).
- A channel is created once its team reaches a threshold (2 people by default).
- **Members only**: a team channel, its messages and its members are seen by its
  members only, administrators included. Nobody joins one by themselves; a member can
  still invite someone.
- **Kept up to date**: joining or leaving a department, being assigned to a task,
  following a project, archiving an employee or a user, all update the channel at the
  end of the transaction. A nightly pass catches up.
- **Hand-made choices stay**: a member added by hand is never removed. Someone who
  leaves a team channel, or is removed from it, is not added back while they stay in
  the team.
- Archiving a department or a project, or turning the setting off, archives its
  channel; the messages stay. Turning it back on brings the same channel back.
- Channel names are written in the company's language (*Team · Sales*,
  *Project · Website*).
- **A team screen in the channel header** (18.0.1.1.0):
  - *Open tasks (n)*: the open tasks of the project, or of the department's people
    (sub-departments and managers included, the same people as the channel). The count
    is the one the person sees. A project with stages opens on its board, otherwise a
    list grouped by project.
  - *Team noticeboard* (department channels, when *bf_babillard* is installed): the
    published posts addressed to the department or to a department above it.
  - *Team folder* and *Team call (Talk)* come from the bridges `bf_team_space_nextcloud`
    and `bf_team_space_talk`, installed automatically.
  - On a phone, these actions are in the menu under the channel name.

## Settings

*Settings → General Settings → Discuss*: *Team channel per department*, *Team channel
per project*, *Smallest team*. Both are off after installation.

## Known limits

- A team channel does not open through its invitation link: whoever is not a member
  gets "not found". Members invite colleagues from the channel itself.
- Threads (sub-channels) follow their team channel: only its members see them.
- Only an administrator can archive a team channel.
- Uninstalling the module archives the team channels and restricts them to
  administrators, so their history never opens to everyone.
- The header buttons follow what the channel offered when it was loaded: a folder or
  Talk setting changed meanwhile shows after a reload. The task count is refreshed
  when the channel is opened again.

## Requirements

* Odoo 18.0 (Community or Enterprise), with `mail`, `hr` and `project`.
* Optional: `bf_babillard` (the *Team noticeboard* button), `bf_nextcloud_browser`
  and `bf_calendar_nc_talk` (the folder and call bridges below).

## Languages

The module is written in English and ships a French (`fr_CA`) catalogue.

## Changelog

* 18.0.1.1.3: the module's name and summary in Apps are translated in the French catalogue.
* 18.0.1.1.2: the French help of *Team channel per department* repeated part of a
  sentence; the upgrade reloads the module's translations, overwriting the old ones.
* 18.0.1.1.1: the project's *Team channel* box is shown only while *Team channel
  per project* is on.
* 18.0.1.1.0: the team screen in the channel header (open tasks, team
  noticeboard, folder and call buttons).
* 18.0.1.0.0: first release; department and project channels, members only.

## License

Business Source License 1.1. The manifest says `Other proprietary` because the
manifest schema has no BUSL value; the `LICENSE` file governs.

* Licensor: Les services de consultation Blue Fox, Inc.
* You may use the module in production for your own internal business
  operations. Providing it to third parties as a product or service (hosted,
  managed or resold) requires a separate written agreement with the Licensor.
* Each version converts to LGPL-3.0-or-later at its Change Date; for this
  version, `LICENSE` sets 2028-12-25.

See `LICENSE` for the full terms.
