# Insurance coverage: document requests (`bf_insurance_document_request`)

Bridge between **Insurance coverage** (`bf_insurance`) and **Document
requests** (`bf_document_request`). Install it where both are installed: it does not
install itself.

## What it adds

- **Ask for a certificate**, on the Insurance tab of a partner, and **Ask for an
  up-to-date certificate** on a checked certificate: prepares a document request
  addressed to the partner, for a proof of insurance, with a short note. The
  request stays a **draft**: the user reviews the channel, the address and the
  note, then sends it. Nothing leaves without that click.
- When the partner has uploaded its documents, the requester (else an insurance
  administrator, when the requester is archived) gets one activity: record the
  certificate under Insurance > Certificates received and check it against the
  requirements (limits, endorsements, dates). The activity is closed when a
  certificate of that partner is recorded.

Both buttons are shown to secure transfer users only.

## Not in this version

- The uploaded file is not copied into the certificate: it stays in the secure
  transfer, and the user attaches the certificate when recording it.

## Requirements

* Odoo 18.0, with `bf_insurance` and `bf_document_request` (both in this repository).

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
