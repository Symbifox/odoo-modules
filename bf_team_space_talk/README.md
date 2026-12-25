# Symbifox — Team Spaces: Talk Call (`bf_team_space_talk`)

Auto-installed bridge between `bf_team_space` and `bf_calendar_nc_talk`.

## What it does

- **A *Team call (Talk)* button in the team channel header.** It creates a fresh
  Nextcloud Talk room with the service account of the calendar's Talk bridge, posts
  its link in the channel and opens it in a new tab for the person calling.

## Known limits

- One room per call: a public room link kept from one call to the next would let in
  anyone who saw it once.
- Only a channel member who is an internal user can call. The button shows only
  when the calendar's Talk bridge is configured (address, account, app password).
- The room is public, like the calendar's: whoever has the link gets in.
- Rooms are never deleted: an old link stays valid, like the calendar's.
- The room is an external side effect: the rows the channel message will write are
  locked BEFORE the room is created, so that a collision that makes Odoo replay the
  request fails before the room exists, not after.

## Requirements

* Odoo 18.0, with `bf_team_space` and `bf_calendar_nc_talk`. Installed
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
