# BF Sales Tax Return (GST/QST)

One record per period with the lines of the Revenu Québec GST/QST return,
computed by Odoo from the tax entries of the posted moves.

Menu: **Invoicing › Reporting › GST/QST returns** (French: *Facturation ›
Analyse › Déclarations TPS/TVQ*).

## What it computes

| Line | Field | Source |
|---|---|---|
| 90 | Taxable supplies | Product lines of posted customer invoices, refunds and receipts, untaxed, minus line 91 |
| 91 | Exempt and zero-rated supplies | The same lines when they bear an "exempt or zero-rated" tax |
| 101 | Supplies | 90 + 91 |
| 103 | GST/HST collected | Tax entries (`tax_line_id`) of the GST/HST sales taxes |
| 104 | GST/HST adjustments | Entered by hand |
| 106 | ITCs | Tax entries of the GST/HST purchase taxes |
| 107 | ITC adjustments | Entered by hand |
| 203 | QST collected | Tax entries of the QST sales taxes |
| 204 | QST adjustments | Entered by hand |
| 206 | ITRs | Tax entries of the QST purchase taxes |
| 207 | ITR adjustments | Entered by hand |

Totals 105, 108, 205, 208, the net GST and QST and the amount to remit follow.
The period is read on the accounting date of the moves; the due date is the
last day of the month that follows the period.

Only the recoverable part of a tax counts: a repartition line without a tax
account (for instance the non-claimable half of a "meals 50%" tax) is left
out, as in Odoo's tax closing. A cash basis tax counts once it is exigible.

**Why the tax entries, and not the balance of the tax accounts.** The payment
of the previous return is reconciled during the period and debits the tax
accounts. Their balance is then off by that payment (on one real quarter, about
a third of the GST actually owed).

## Checks

Computed with the lines, deterministic:

- GST and QST ratios on the taxable supplies, flagged above a 0.1 point gap.
  The ratio detects a gap, it does not explain it.
- Sales lines without GST or QST (a sale whose tax was forgotten stays a
  taxable supply, line 90).
- Purchase lines without GST or QST: often a foreign supplier, to verify.
- Draft invoices and bills dated in the period, by invoice date or, without
  one, by accounting date.
- Filed periods changed since: every filed return before this one is
  recomputed, and a gap on lines 103, 106, 203 or 206 (a document posted late,
  dated in a filed period, is declared by no return) shows with the change in
  the amount to remit, to carry to lines 104, 107, 204 or 207. Moving the tax
  lock date (Invoicing settings) once a return is filed prevents it.

Lines at $0.00 are ignored.

## States

Draft → Computed → Reviewed → Filed. Computing again voids a review. A filed
return is frozen: amounts, adjustments, period, registration numbers and
checks no longer change until it is set back to draft (tracked in the
chatter). Deleting a draft invoice keeps its check, by name.

## Settings

*Invoicing › Configuration › Settings › Taxes › GST/QST returns*, per company:

- the GST/HST and QST taxes on sales and on purchases. Pick the individual
  taxes, not a group such as "14.975% GST+QST": the tax entries of an invoice
  land on the children of the group. The *Suggest* button fills the empty
  roles with the company's GST 5%, HST 13/14/15% and QST 9.975% taxes. With
  HST in a role the rates differ, and the ratio check of that role is off;
- the exempt or zero-rated sales taxes (optional);
- the GST/HST and QST registration numbers, shown on each return;
- the filing folder (for instance a Nextcloud path), shown on each return.

## Access

Billing administrators (`account.group_account_manager`) create, compute and
file. Read-only accountants (`account.group_account_readonly`) read. Records
are limited to the allowed companies.

## Not covered yet

- Branches (Odoo 18 `parent_id` companies): a branch using its parent's taxes,
  and the parent's return including its branches.
- Annual filers: the due date assumes a monthly or quarterly filer.
- Point of Sale sessions not invoiced (moves of type `entry`): their taxes
  reach lines 103 and 203, their base does not reach line 90.

## With Gen

Not in this version. A later version adds a "Review with Gen" button, shown
only when the AI bridge is installed, that reviews the checks and the
previous returns.
