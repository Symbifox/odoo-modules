# Zoho Books import (`bf_zoho_import_books`)

Adds Zoho Books to the Zoho import tool (`bf_zoho_import`).

## How to use it

1. In Zoho Books: Settings, Developer Space, **Data Backup**. It produces a data
   archive (and a separate one for attachments, which is not needed here).
2. In Odoo: Accounting, Configuration, **Zoho imports**, New. Choose Zoho Books,
   add the archive, preview, then import.

The workbooks of a Books backup are binary `.xls` files; their file names follow
the language of the Zoho organisation (`Facture.xls`, `Invoice.xls`) and both
are recognised.

## What is imported

| Zoho Books | Odoo |
|---|---|
| Chart of accounts | Accounts of the company, with their codes |
| Contacts and contact persons | Contacts, matched to existing ones first |
| Items | Products, with their income and expense accounts |
| Invoices, credit notes | Customer invoices and credit notes, Zoho number kept |
| Bills, vendor credits | Vendor bills and refunds, Zoho number as the bill reference |
| Customer and vendor payments | Payments in the journal of their bank or cash account |
| Expenses, manual journals | Journal entries |

## The rules it keeps

- **Drafts by default.** Whoever keeps the books confirms each document. The
  option "Post entries" posts them and matches payments to their invoices. Only
  documents Books has issued are posted (open, sent, overdue, paid, closed…): a
  draft, or one awaiting approval, stays a draft and is named in the report.
- **No guessed contact.** A document goes to the contact Zoho links it to, or to
  the only contact with that name. When several contacts match, the document is
  set aside and named in the report; a new contact is created only when none
  looks alike. Contacts are matched on their Books display name, which is
  unique, never on the company name two Books contacts can share; a contact
  already linked to one Books contact is never taken for another.
- **Payments find their own document.** By the Books identifier of the bill
  when the backup has it, otherwise by its number among that contact's
  documents only: two vendors can each have a bill "1001".
- **No rewritten document.** A Books backup always holds the whole history. A
  document already imported is recognised and left as it is; if its total
  changed in Zoho since, the report says so, and so does a document voided in
  Books after it was posted in Odoo (reverse it by hand).
- **Adjustments keep their account**, taxes are found among the company's own
  (a group of 5 % and 9.975 % matches the company's group with those rates), and
  a line whose tax has no match is imported without tax and named in the report.
- An account without a code in Books gets a visible `ZB` code built from its
  Books identifier.
- A payment deposited to an account that is not a bank or cash account is set
  aside rather than forced into a bank journal.

The import does not archive the chart of accounts installed with the
localisation, and does not create taxes.

## Requirements

* Odoo 18.0 (Community or Enterprise), with `account` and `bf_zoho_import`.
* The Python package `xlrd` (Zoho Books exports binary `.xls` workbooks).
* A chart of accounts installed for the company that receives the import, with
  its sales taxes.

## Languages

The module is written in English and ships a complete French (`fr_CA`)
catalogue, its Apps listing included.

## Changelog

* 18.0.1.0.0: first public release.

## License

Business Source License 1.1. The manifest says `Other proprietary` because the
manifest schema has no BUSL value; the `LICENSE` file governs.

* Licensor: Les services de consultation Blue Fox, Inc.
* You may use the module in production for your own internal business
  operations. Providing it to third parties as a product or service (hosted,
  managed or resold) requires a separate written agreement with the Licensor.
* Each version converts to LGPL-3.0-or-later at its Change Date; for this
  version, `LICENSE` sets 2028-12-21.

See `LICENSE` for the full terms.
