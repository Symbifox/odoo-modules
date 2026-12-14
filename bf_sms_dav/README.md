# SMS & Calls: address book bridge (`bf_sms_dav`)

A text message conversation that has no Odoo contact takes its name from the
owner's personal address books (`bf_dav_server`), and follows the card live.

`bf_sms_archive` already names such a conversation from the owner's books, but
only when the conversation starts or receives a message, and it never changes
a name once given. This bridge listens to the address books instead.

## What it does

- **A card added or renamed names the conversation at once**, from a phone
  (CardDAV) or from Odoo, without waiting for the next message.
- **The name follows its card**: renamed, its number changed, removed, or the
  number made ambiguous by a second card under another name. A conversation
  whose card is gone goes back to its number.
- **A name that did not come from a card is never touched**: the name written
  by the phone's XML export, by VoIP.ms, by a linked Odoo contact or typed by
  hand stays as it is.
- **Shared books count**: a book shared with a colleague names their
  conversations too, and stops naming them when the share is turned off or
  removed, or when the book is archived or deleted.
- **Add to an address book**: in the Messenger, a conversation without a
  contact offers "Add to an address book". The card goes into the personal
  book you choose (yours, or one shared with you for reading and writing), and
  the conversation takes its name through the same path as a card written on a
  phone.

## What it never does

- It never names a conversation that colleagues read through a shared line:
  they would read the owner's private book one number at a time. A name from a
  book is taken off as soon as colleagues can read the conversation (the line
  is shared, the conversation is no longer confidential or moves to a shared
  line), and comes back when the conversation is read by its owner alone again.
- It never renames an existing card from Odoo: a card that came from a device
  is edited on the device.
- It never writes a name or a number to the log.

## Mobile API

Two routes join the mobile API of `bf_sms_archive`, under
`/bf_sms_archive/mobile/v1`, with the same bearer token:

- `GET /books`: the books the user may add a card to, and the default one.
- `POST /thread/add_to_book` `{thread_id, book_id, name, client_uuid?}`.

`/config` carries `config.add_to_book: true` where the bridge is installed;
elsewhere the routes answer 404.

## Installation

Installs by itself where `bf_sms_archive` and `bf_dav_server` are both
installed (new databases). On an existing database, `bf_sms_archive`
18.0.5.32.0 marks it for installation in the same upgrade pass when
`bf_dav_server` is installed and the module is in the addons path; otherwise,
install it explicitly. At installation it recognises the conversations `bf_sms_archive` already named
from the books (their name equals what the books give today) so that they
follow their card, and names those still without a name.

## Requirements

* Odoo 18.0, with [`bf_sms_archive`](../bf_sms_archive) and
  [`bf_dav_server`](../bf_dav_server).

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2030-12-14).

## 18.0.1.0.0: short numbers, identifiers, hand-overs

- "Add to an address book" is neither offered nor accepted on a number with
  fewer than 10 digits (a short code): no address book card ever names such a
  conversation. The gesture is refused before any card is written; the mobile
  route answers 400 with the message.
- Mobile route: an identifier such as "²" (a digit to Python's `isdigit`, but
  not a number) answers 400, no longer 500.
- Tests for the three hand-overs: a conversation given to a colleague (the
  name from the former owner's book leaves, and comes back with it), a book
  given to a colleague, and a card moved from one book to another.

## 18.0.1.0.1

- French catalogue `i18n/fr.po` (same strings and wording as `fr_CA.po`): a
  user in fr, fr_BE or fr_CH read the bridge in English.
- The installation catch-up reads its list of conversations with `isdecimal`:
  an entry such as "²" (a digit to `isdigit`, refused by `int()`) made the
  installation fail; it is now skipped.
- The tests no longer depend on the contacts of the database: Odoo contacts
  that carry a number of the tests' fictitious range (514-555-xxxx) lose it
  for the duration of the test class (rolled back with it).
- One card per conversation: a conversation whose name already comes from an
  address book card no longer offers "Add to an address book"
  (`can_add_to_book` is false), and the server refuses the gesture before any
  card is written, so an older or forged client cannot create a second card.
  The gesture comes back once that card is removed; a name that came from
  elsewhere (import, VoIP.ms, typed by hand) keeps it. One rule,
  `_bf_sms_dav_suit_une_carte`, read by the flag and by the gesture. The
  refusal only applies when the person can edit that card (one of their own
  books, or a book shared with them for reading and writing): named by a card
  of a book shared read-only, the conversation keeps the gesture, and the card
  added in one of their own books takes over.
