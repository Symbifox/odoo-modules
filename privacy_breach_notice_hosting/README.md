# Breach notices from hosting security events (`privacy_breach_notice_hosting`)

[![Odoo Version](https://img.shields.io/badge/Odoo-18.0-purple.svg)](https://www.odoo.com)
[![License: BUSL-1.1](https://img.shields.io/badge/License-BUSL--1.1-blue.svg)](https://mariadb.com/bsl11/)

Installed automatically where `privacy_breach_notice` and `hosting_management` are both
present.

A hosting security event gains a **privacy assessment**: does it touch personal
information held for a client? The answer is documented both ways (a "no" needs its
rationale too), the affected organisations are proposed from the services involved, and
**Prepare breach notices** creates one draft notice per affected organisation, pre-filled
with the event's circumstances and resolution. The notices themselves are then reviewed,
signed and sent from `privacy_breach_notice`.

The notices linked to an event are visible to the privacy role only; a hosting technician
without that role reads the event without them.

## Record in the register, and no closing without qualifying (18.0.1.2.0)

* **Record in the register** creates the entry of the confidentiality-incident register linked to
  the event, prefilled with **facts** only (title, description, date, resolution measure).
  Nothing is guessed: neither the risk, nor the people, nor the organisation. The measure is born
  "done" if the event has a resolution date, "planned" otherwise, and a planned measure is not
  enough to close the entry. The button runs with the person's rights (Privacy role) and sends
  nothing.
* **One entry per event.** A second click opens the existing entry, archived or not. If it belongs
  to a company the person cannot read, the button says so and creates nothing. A direct creation
  or a later link are refused the same way, and a unique index holds against two simultaneous
  creations. At upgrade, if the table already holds two entries for one event, the index is not
  set and the log names the events concerned.
* **No closing without qualifying.** A person at the screen does not resolve, classify as false
  positive or **delete** an event whose assessment is "To assess": they qualify it first. An
  automation (scheduled job, API) goes through, and an activity then asks someone who can edit
  the event to qualify it; it is withdrawn once the event is qualified.
* Deleting an event never takes its register entry with it (`ondelete="restrict"`).
* An **individual** client in their own name counts among the clients affected.

## Changelog

- **18.0.1.2.0**: record in the register from an event, one entry per event, no closing or
  deleting without qualifying. Now also depends on `privacy_incident`.

- **18.0.1.1.0**: English source, French in `i18n/fr_CA.po`.

## Dependencies

`privacy_breach_notice`, `privacy_incident`, `hosting_management`.

## Licence

Business Source License 1.1, see `LICENSE`.
