# NFC tags: report a problem (`bf_nfc_helpdesk`)

A tag on a customer's printer, server, kiosk or machine. Bring the phone close,
write one sentence, and the ticket is created already filled in: the customer,
the equipment, the place, who reported it and when.

- **On a contact**: the ticket is for that customer.
- **On any record with a customer** (equipment, project): the ticket takes that
  customer, and the record's name in its title.
- **In a menu**: `{"texte_fixe": "Out of paper"}` creates the ticket without
  asking anything. Three buttons, "Out of paper", "Paper jam", "Other", on a
  single tag.

Tickets come in through a **Tag** channel, so you can find them and measure what
tags produce. The person who reports follows the ticket and receives its
updates. A signed tag can report on behalf of the account it designates, which
is how a customer without an account reports a problem.

Writing happens with elevated rights after the record was read with the tapper's
rights: reporting a failure is not a helpdesk privilege. The ticket takes the
team's first stage; if that stage carries an email template, `helpdesk_mgmt`
sends it to the customer.

Installs itself when both `bf_nfc` and `helpdesk_mgmt` are present.

## Languages (v18.0.1.1.1)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English.

## License

LGPL-3.0-or-later. See the [`LICENSE`](LICENSE) file. Until 2026-11-30, this version and earlier ones were distributed under the Business Source License 1.1 (BUSL-1.1).

The module requires `bf_nfc`, under BUSL-1.1, and the OCA's `helpdesk_mgmt`, under AGPL-3. Each keeps its own licence.
