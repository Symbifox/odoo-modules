# Preferred Names and Pronouns: Donation Receipts Bridge (`bf_preferred_name_receipt`)

The official donation receipt carries the donor's legal name.

An official donation receipt for income tax purposes is an act. This bridge
prints on it the donor's **legal name** (`bf_preferred_name`), or their
preferred name when they have no legal name on file. The contact and the emails
keep the preferred name.

## What it does

- In the donation tax receipt of `bf_receipt_ca`, the donor name is the legal
  name.
- The donor address block prints the address only. Odoo's address widget keeps
  the contact name in a block that only the stylesheet hides; when the
  stylesheet does not load in the PDF engine, the preferred name would print
  under the legal name.

## Requirements

- Odoo 18.0
- `bf_preferred_name` (Symbifox)
- `bf_receipt_ca` (Symbifox)

Installs itself when both are present.

## Changelog

- **18.0.1.0.0**: First release.

## Licence

AGPL-3. See the [`LICENSE`](LICENSE) file. The bridge extends the donation
receipt template of the OCA's `donation_base`, through `bf_receipt_ca`, and both
are AGPL-3, so it inherits that licence. Until 2026-12-02, this version was
distributed under the Business Source License 1.1 (BUSL-1.1).

**Practical limitation on redistribution.** The bridge also depends on
`bf_preferred_name`, which is BUSL-1.1. That dependency is structural, not a
convenience: the receipt prints the legal name that `bf_preferred_name` stores
and computes, so it cannot be detected at runtime and made optional.

The AGPL-3 text therefore applies to this module's own source, but you cannot
exercise the redistribution it grants without also obtaining terms for
`bf_preferred_name`. If that is what you need, [talk to us](https://symbifox.com).
