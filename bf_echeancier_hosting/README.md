# Schedule ahead: Hosting entry (`bf_echeancier_hosting`)

Adds **Hosting > Maintenance > Échéancier** (the schedule ahead), which opens
the same screen as **Project > Échéancier** (`bf_echeancier`).

## Why a separate module

The schedule reads hosting maintenance when `hosting_management` is installed,
without requiring it. A menu under Hosting, however, needs `hosting_management`
to exist: putting it in `bf_echeancier` would make hosting mandatory
everywhere.

## Installation

`auto_install`: it installs itself as soon as `bf_echeancier` and
`hosting_management` are both present. On a database where both are already
installed, install it explicitly (`-i bf_echeancier_hosting`).

## Dependencies

`bf_echeancier`, `hosting_management`.

## License

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
