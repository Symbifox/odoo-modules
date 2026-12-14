# Phone keypad: address book bridge (`bf_softphone_dav`)

The contact search of the phone keypad (`bf_softphone`, web keypad and mobile
app) also suggests the cards of your personal address books (`bf_dav_server`).

## What it does

- **Your books, then the books shared with you**: the cards whose name matches
  what you type (or, from the mobile app, whose number contains three digits or
  more of it) join the Odoo contacts the keypad already suggested.
- **Never a colleague's book** that was not shared with you, and never the
  company book (its entries are Odoo contacts, already suggested). An archived
  book, or a share turned off, stops being read.
- **One number, once**: a number (last 10 digits) is suggested once, the Odoo
  contact first, then your books, then the shared ones.
- **No extension in the number**: "514 555-0123 poste 22", "ext. 9", "x12" are
  cut to the number; what keeps fewer than 7 digits is not suggested.
- **Always text**: `name` and `number` are never `false`. A card suggestion
  carries a NEGATIVE `id`, unique in the answer (the web keypad and the app use
  it as the list key); Odoo contacts keep their positive `id`.

## Installation

Installs by itself where `bf_softphone` and `bf_dav_server` are both installed
(new databases). On an existing database, `bf_sms_archive` 18.0.5.34.0 marks it
for installation in the same upgrade pass when both are installed and the
module is in the addons path. It reuses the card search of `bf_sms_archive`
(18.0.5.30.2 or later).

## Requirements

* Odoo 18.0, with [`bf_softphone`](../bf_softphone) (which brings
  [`bf_sms_archive`](../bf_sms_archive)) and [`bf_dav_server`](../bf_dav_server).

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2030-12-14).
