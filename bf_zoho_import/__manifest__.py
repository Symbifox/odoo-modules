{
    "name": "Zoho import",
    "version": "18.0.1.0.0",
    "category": "Tools",
    "summary": "Bring a Zoho CRM backup into Odoo: companies, contacts, leads, deals, "
               "products, meetings and their history, with a preview before anything is written",
    "description": """
Zoho import
===========

Moves a company from Zoho One to Odoo from the backup file Zoho produces,
not from its API (the API truncates long values and caps the number of rows).

- Upload the Zoho CRM backup (Data_001.zip) and run a preview: the whole
  import is played and then cancelled, so the report shows exactly what would
  be created, updated, skipped or set aside, and nothing is written.
- Import the same file: companies, vendors, contacts, leads, deals, products,
  meetings and their attendees, then the notes, calls, tasks and email
  envelopes as internal notes on the right records, at their original dates.
- Run it again on a newer backup: every Zoho record is linked to its Odoo
  record, so a second pass updates instead of duplicating.
- Nothing is emailed: attendees are not invited, followers are not notified,
  and any attempt to send an email stops the import.
- Zoho Books (chart of accounts, invoices, bills, payments, expenses) is
  handled by the companion module "Zoho Books import".
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["contacts", "crm", "calendar", "product", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/security.xml",
        "data/ir_cron.xml",
        "views/bf_zoho_import_views.xml",
    ],
    "installable": True,
    "application": False,
}
