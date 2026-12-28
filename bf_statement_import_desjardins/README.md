# Symbifox: Desjardins OFX import (new platform)

Since October 2026, Desjardins' new credit card platform produces OFX files that differ from the
ones AccèsD used to produce:

| | Old platform | New platform |
|---|---|---|
| Account (`ACCTID`) | the card number | a short identifier (e.g. `7351`) |
| Purchases | negative amounts | positive (`CREDIT`) until November 2026, negative since the file of 2026-12-01 |
| Transaction identifiers | contain the card number | `N` + date + identifier |
| Balance | 0.00 | 0.00 |

Without this module, the OCA import refuses the file: no journal carries the number `7351`.

## What the module does

It recognises the file (organisation "Carte de crédit Desjardins", credit card statement, short
identifier) and:

1. **Finds the card's journal** through the journal field "Desjardins OFX identifier". The field is
   learned the first time the file is imported from the card's journal; it can also be entered on the
   journal form.
2. **Settles the direction of the signs**, then reverses them only when needed (purchases as debits,
   payments as credits). Desjardins first exported purchases as positive amounts, then fixed its files
   on 2026-12-01, so the module assumes nothing. It reads, in this order:
   - first, the file's transactions already in the journal (same transaction identifier, posted line,
     non-zero amount): same amounts, the signs are kept; opposite amounts, they are reversed. When
     there are any, they decide alone;
   - failing that, the card payments (label starting with "Paiement"): they reduce the debt, so they
     must be positive. A returned payment is negative, which is why payments never outrank the journal.

   If the journal's lines contradict each other (or, without them, the payments do), the file is
   refused and the message names the lines on each side. With no evidence at all, the file's signs are
   kept and the notice asks to check that purchases are negative.
3. **Skips the transactions already imported under the old format**: same amount, dates at most three
   days apart, one existing line for one transaction only, closest dates first.
4. **Ignores the file's balance** (always 0.00): Odoo chains statement balances on its own.

After the import, a notice sums up what was corrected and lists the skipped transactions, one per line,
with their amounts formatted in the user's language. A long list scrolls inside the notice. The view
that opens next (the statement, or the reconciliation) shows its help as it should: without the module,
Odoo 18 displayed the empty reconciliation's "Nothing to reconcile" with its HTML tags as text once every
line was reconciled (since 18.0.1.1.2).

## Usage

Accounting › Dashboard › the card's journal › **Import**, then the OFX file. The first time, start the
import from the card's journal (not from the general menu).

Files from the old platform import as before.

## Known limits

- The new platform's labels are simplified ("Fournisseur" instead of
  "FOURNISSEUR#G000000000 MONTREAL QC") and carry no accents: the module cannot rebuild them.
- Two purchases of the same amount three days apart or less, only one of them already in Odoo: the
  closest in date is recognised, the other is imported.
- A line already in the journal with the wrong sign makes the next file be refused when that file also
  overlaps lines with the right sign. If it is the only overlapping line, it decides: the notice says so
  when every payment of the file points the other way. Correct the line's amount, or delete the line,
  then import again. **Do not cancel it**: a cancelled line keeps its import identifier, so the
  transaction would never come back.
- The new platform also exports balance lines in the cardholder's name (for instance the balance due
  at the statement date). They are not purchases and the module does not recognise them: cancel them
  after the import (cancelling keeps their identifier, so they do not come back with the next file).

## Requirements

- Odoo 18.0
- `account_statement_import_ofx` and `account_statement_import_file_reconcile_oca`
  ([OCA/bank-statement-import](https://github.com/OCA/bank-statement-import)): both import buttons,
  "Import and View" and "Import and Start to Reconcile", show the same notice.

## Languages

The interface is in English, with a French (`fr_CA`) translation.

## Licence

AGPL-3. See the [`LICENSE`](LICENSE) file. The module overrides `import_file_and_reconcile_button`,
defined by the OCA's `account_statement_import_file_reconcile_oca`, and extends the OFX parsing of the
OCA's `account_statement_import_ofx`. Both are AGPL-3, so it inherits that licence. Until 2026-12-02, this version was distributed under the Business
Source License 1.1 (BUSL-1.1).
