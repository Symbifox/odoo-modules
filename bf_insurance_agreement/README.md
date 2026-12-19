# Insurance coverage: service agreements (`bf_insurance_agreement`)

Bridge between **Insurance coverage** (`bf_insurance`) and **Service
agreements** (`bf_agreement`). Install it where both are installed: it does not
install itself.

## What it adds

- **Insurance requirements** on an agreement that requires insurance: a
  requirement profile (limits, the client named additional insured, waiver,
  notice of cancellation). Like the agreement's other terms, it is frozen once
  the agreement is sent.
- **Insurance gaps**: the agreement shows what the firm's policies in force miss
  against its requirements, on its effective date (or today, once that date has
  passed). An endorsement counts when it names the client, or no one.
- **When the agreement comes into force**, a certificate to obtain from the
  broker is prepared for the client under Insurance > Certificates given, with
  an activity for the person in charge (the user, else an insurance
  administrator). The agreement's *Certificates* button lists them.

Agreement users read the requirement profiles; the certificates stay with
insurance users.

## Behaviour worth knowing

- Unchecking *Insurance required* drops the requirements: no hidden profile keeps
  producing gaps or certificates.
- When the agreement ends or is cancelled, its certificates to obtain or given
  are marked no longer needed, unless another agreement in force with the same
  client still requires insurance: they pass to it.
- One certificate to obtain per client: a second agreement in force for the
  same client notes the one already pending instead of preparing another.
- The gaps are shown to agreement users, who may not hold insurance rights: they
  describe the firm's own policies, in its own company, and drafting an
  agreement needs them.
- The agreement freezes the *link* to its requirement profile, not the profile:
  an insurance administrator who changes a shared profile changes what every
  agreement using it shows. Make a profile per kind of contract.

## Requirements

* Odoo 18.0, with `bf_insurance` and `bf_agreement` (both in this repository).

## Languages

The module is written in English and ships a complete French (`fr_CA`)
catalogue, its Apps listing included.

## Changelog

* 18.0.1.0.1: first public release.

## License

Business Source License 1.1. The manifest says `Other proprietary` because the
manifest schema has no BUSL value; the `LICENSE` file governs.

* Licensor: Les services de consultation Blue Fox, Inc.
* You may use the module in production for your own internal business
  operations. Providing it to third parties as a product or service (hosted,
  managed or resold) requires a separate written agreement with the Licensor.
* Each version converts to LGPL-3.0-or-later at its Change Date; for this
  version, `LICENSE` sets 2028-12-18.

See `LICENSE` for the full terms.
