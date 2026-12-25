# Symbifox — Team Spaces: Nextcloud Folder (`bf_team_space_nextcloud`)

Auto-installed bridge between `bf_team_space` and `bf_nextcloud_browser`.

## What it does

- **A *Team folder* button in the team channel header.** It opens the
  `bf_nextcloud_browser` file panel at the team's folder: the project's folder for
  a project channel, the folder set on the department form for a department
  channel.
- **A *Nextcloud folder* field on the department.** A path under the browser root
  (for example `/Company/Teams/Workshop`), neither the root itself nor padded with
  spaces. Empty: no button.

## Known limits

- The button opens nothing more than the standalone browser: the folder is only a
  starting point, and the person must belong to the browser's group.
- A non-member of a members-only channel does not get the path: the panel refuses
  to open.
- The department path is typed by hand; the folder picker of
  `bf_nextcloud_browser` only knows client and project folders.

## Requirements

* Odoo 18.0, with `bf_team_space`, `bf_nextcloud_browser` and `hr`. Installed
  automatically when both modules are present.

## Languages

The module is written in English and ships a French (`fr_CA`) catalogue.

## Changelog

* 18.0.1.0.1: the module's name and summary in Apps are translated in the French catalogue.
* 18.0.1.0.0: first public release.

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
