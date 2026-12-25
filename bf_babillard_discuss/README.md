# Noticeboard: Discuss Announcements (`bf_babillard_discuss`)

Auto-installed bridge between `bf_babillard` and Odoo Discuss.

## What it does

- When a noticeboard post reaches the feed, a short message (type, title, link,
  and *must read* when it applies) appears **once** in a Discuss channel:
  #general by default, or the channel chosen in *Settings → General Settings →
  Discuss* (*Announce noticeboard posts in Discuss*, on after installation).
- When `bf_team_space` is installed, the post is also announced in the team
  channel of each targeted department (sub-departments included, as in the
  noticeboard's audience).
- The post keeps the date it was announced: taken down then published again, it is
  not announced a second time.

## Who can see the announcement

A channel is used only if **everyone who can read it** belongs to the post's
audience, and if it has no guest. Odoo opens an ordinary channel to its whole
authorized group (the internal users of every company), and to everyone, portal
included, when that group is empty; only a members-only team channel
(`bf_team_space`) is bounded by its members. A post reserved for one department
therefore never leaks into #general, nor from one company to another. When no
channel fits, nothing is announced: the noticeboard and its read notice remain
the way.

## Known limits

- The announcement is posted when the post reaches the feed; editing the post
  afterwards does not edit the announcement.
- A failure to announce never blocks the publication: it is logged and the post
  stays on the noticeboard. A collision with a concurrent request is not
  swallowed: Odoo replays the whole request.

## Requirements

* Odoo 18.0, with `bf_babillard`. Optional: `bf_team_space` (team channels).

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
