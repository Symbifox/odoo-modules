# Fox Quest for Helpdesk (`bf_gamification_helpdesk`)

Bridge between **Fox Quest** (`bf_gamification`) and the OCA **helpdesk** (`helpdesk_mgmt`). It
installs itself when both modules are present.

## What it does

- **XP for a resolved ticket**: when a ticket moves to a folded stage (resolved, closed), the
  assigned person (or, failing that, the ticket's creator) receives the XP of the "Ticket résolu"
  rule (5 XP by default). Moving from one folded stage to another does not pay twice.
- **Three badges of the "La Meute" category**: Dépanneur (first ticket resolved), Dépanneur
  Aguerri (10) and Renard Serviable (25).
- **"Résoudre un ticket" daily challenge**, offered only to people who can write a ticket, and
  only while the "Ticket résolu" rule pays.
- **Backfill**: installed on a new database, the bridge credits the tickets resolved in the last
  96 hours, once. When it arrives after the Fox Quest 18.0.3.3.0 upgrade, only the tickets
  resolved since that upgrade are credited (96 hours at most): before it, Fox Quest credited them
  itself. A ticket that already has its XP transaction is never paid twice.

Rule, badges and challenge are `noupdate` data, loaded when the bridge is installed: created if
missing, left as they are if they exist. A Fox Quest manager can adjust or archive them, and no
install or upgrade puts them back.

## Requirements

Odoo 18, `bf_gamification` 18.0.3.3.0 or later, OCA `helpdesk_mgmt` (AGPL-3).

## Upgrading from Fox Quest 18.0.3.2 and earlier

Up to 18.0.3.2, all of this lived in Fox Quest itself. Upgrading Fox Quest to 18.0.3.3.0 hands
the five XML ids over to the bridge: earned badges, challenge lines and the XP journal stay
attached to the same records, and installing the bridge does not rewrite them (a setting a
manager changed stays). Install the bridge **explicitly** in the same pass
(`-u bf_gamification -i bf_gamification_helpdesk`): an `auto_install` module is not installed by
an upgrade on its own.

Between the Fox Quest upgrade and the bridge's installation, a resolved ticket earns no XP and
the "Résoudre un ticket" challenge may be drawn without any way to progress. When it is installed,
the bridge catches up on the tickets resolved since the upgrade (Fox Quest notes the time, 96
hours at most); a past day's challenge is not caught up.

The bridge can also be installed before the Fox Quest upgrade (from Apps, for instance): it then
takes over the five ids still held by Fox Quest before loading its data, without creating
duplicates.

## Uninstalling

Before Odoo deletes the bridge's data, the bridge hands its five ids back to Fox Quest. What
becomes of each thing:

- **"Ticket résolu" rule**: kept, as a manager left it, but nothing triggers it any more: a
  resolved ticket no longer earns XP.
- **Dépanneur, Dépanneur Aguerri, Renard Serviable badges**: kept, and badges already earned stay
  with their holders; no new one is granted, and their progress is no longer computed.
- **"Résoudre un ticket" challenge**: kept, with its past lines. If the helpdesk stays installed
  without the bridge, the challenge **is still offered but cannot progress** (the rule still
  exists, but nothing pays a ticket): archive it, or archive the rule, to take it out of the draw.
  Without the helpdesk, it is no longer offered.
- **XP journal**: intact, ticket transactions included.

When it is reinstalled, the bridge takes the same records back, with no duplicate and no badge
granted again. Tickets resolved while it was absent are not caught up: the bridge only catches up
from the time it took the ids back.

## Licence

AGPL-3, see `LICENSE`. The bridge extends `helpdesk.ticket` from the OCA `helpdesk_mgmt` module,
which is AGPL-3, so it inherits that licence.

**Practical limitation on redistribution.** The bridge depends on Fox Quest (`bf_gamification`),
which is under the Business Source License 1.1: that is the model it completes, not a convenience.
The AGPL-3 text applies to the bridge's code, but the redistribution it allows also requires
obtaining terms for Fox Quest. For that, [write to us](https://symbifox.com).
