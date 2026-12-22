# Zoho import (`bf_zoho_import`)

Moves a company from Zoho One to Odoo from the backup file Zoho produces. This
module brings in Zoho CRM; its companion `bf_zoho_import_books` adds Zoho Books.

## Why the backup, not the API

The Zoho API, as exposed to integrations, truncates long values and caps the
number of rows it returns. On a real migration it cut 57 company names short,
kept one address out of 4,590 and missed half the records. The backup has every
field of every record, with the Zoho identifiers that tie the modules together.
The importer reads the backup only; an API source can be added later behind the
same interface (`bf.zoho.import._make_source`).

## How to use it

1. In Zoho CRM: Setup, Data Administration, **Data Backup**. An administrator
   of the Zoho organisation downloads `Data_001.zip` (the link lasts 7 days).
2. In Odoo: Contacts, Configuration, **Zoho imports**, New. Choose Zoho CRM and
   add the file.
3. **Preview.** The whole import runs, then is cancelled. The report shows, per
   phase, what would be created, updated, left unchanged, skipped or set aside,
   and lists what the backup holds that is not imported.
4. **Import.** Only after a preview of that same file. Both steps run in the
   background; reload the page to see the report.

Run it again later on a newer backup, as a **new** import (a finished import
keeps its report and cannot be replayed): every Zoho record is linked to its
Odoo record (`bf.zoho.link`), so a second pass updates what changed and creates
only what is new. A second pass on the same backup creates and updates nothing.

A record is rewritten only when its Zoho values changed since the pass that
wrote it. What you corrected in Odoo since (a converted lead, an advanced stage,
a fixed address) stays, unless Zoho changed that record too. A record imported
before this module (the earlier import scripts marked it with its Zoho ID) is
recognised and only completed: its empty fields are filled, nothing else.
Imported leads and opportunities are assigned to nobody.

If the server stops during a pass, a phase that did not finish is cancelled as
a whole; the phases before it stay. **Back to draft** then frees the import.

## What is imported

| Zoho CRM | Odoo |
|---|---|
| Accounts, with their parent account | Companies |
| Vendors | Companies (vendors) |
| Contacts | Persons under their company or vendor |
| Leads (not yet converted) | Leads, or opportunities when leads are off |
| Deals | Opportunities, lost ones archived |
| Products | Products (services) |
| Meetings and their attendees | Calendar events |
| Notes, calls, tasks, email envelopes | Internal notes on the right record, at their original date |

A contact whose address differs from its company's keeps it, as an "other
address" contact (Odoo otherwise copies the company address over it). A company
Zoho has without an address stays without one. Countries and regions are matched
whatever their spelling (`QC`, `Québec`, `QUEBEC`). Zoho dates are converted from
the organisation's time zone, read from the backup.

Column headers are recognised in French and English.

## Nothing is emailed

Attendees are not invited, followers are not notified, nobody is subscribed.
Any attempt to send an email during an import stops it, and each phase counts
the emails it queued itself: one is enough to cancel the phase. Imported events
are not pushed to Google or Microsoft calendars.

## Who can use it

Settings administrators who are also Sales administrators (Zoho CRM) or
Accounting advisers (Zoho Books). Imports and links belong to their company.
The import runs with the rights of the person who started it, in the company of
the import: what that person may not create, the import does not create either.

## Limits

- The backup file stays attached to its import. Delete the import when you no
  longer need its report: the file holds your Zoho data, personal data included.
- Uninstalling the module deletes the links. A later import would no longer
  recognise what was already imported.
- The preview runs the whole import in one transaction, then cancels it. On a
  large backup it takes about as long as the import itself (several minutes
  for a backup of several thousand records).

## Requirements

* Odoo 18.0 (Community or Enterprise), with `contacts`, `crm`, `calendar`,
  `product` and `mail`.
* A Zoho CRM backup (`Data_001.zip`, as Zoho's data backup produces it).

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
