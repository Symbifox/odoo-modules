{
    "name": "Zoho Books import",
    "version": "18.0.1.0.0",
    "category": "Accounting",
    "summary": "Bring a Zoho Books backup into Odoo: chart of accounts, contacts, items, "
               "invoices, credit notes, bills, payments, expenses and journal entries, as drafts",
    "description": """
Zoho Books import
=================

Adds Zoho Books to the "Zoho import" tool. Upload the Zoho Books data backup
(Settings, Developer Space, Data Backup), preview, then import.

- The chart of accounts of Zoho Books is added to the company, with its own
  codes; an account without a code gets a visible ZB code.
- Contacts are matched to the existing ones by name, and only when the name
  points to a single contact; otherwise the document is set aside and named
  in the report, never attached to a guessed contact.
- Invoices, credit notes, bills and vendor credits keep their Zoho numbers,
  their adjustment and its account; taxes are found among the company's taxes.
- Everything arrives as a draft by default, for whoever keeps the books to
  confirm. An option posts documents and matches payments to their invoices.
- A payment deposited to an account that is not a bank or cash account is set
  aside, not forced into a bank journal.
- A second import of a newer backup adds what is new and never rewrites a
  document already imported; if Zoho changed it since, the report says so.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_zoho_import", "account"],
    "external_dependencies": {"python": ["xlrd"]},
    "data": [
        "views/bf_zoho_import_views.xml",
    ],
    "installable": True,
    "application": False,
}
