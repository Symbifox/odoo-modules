{
    "name": "BF Sales Tax Return (GST/QST)",
    "summary": "One record per period with the GST/HST and QST return lines, "
               "computed from the tax entries",
    "description": """
Sales tax return (GST/QST)
==========================

One record per period (a quarter by default) under Invoicing > Reporting.
Odoo computes the lines of the Revenu Québec return itself, from the tax
entries (``tax_line_id``) of the posted moves of the period, never from the
balance of the tax accounts (the payment of the previous return, reconciled
in the period, would distort it):

* supplies: taxable (90), exempt or zero-rated (91), total (101);
* GST/HST: collected (103), adjustments (104), ITCs (106), adjustments (107);
* QST: collected (203), adjustments (204), ITRs (206), adjustments (207);
* amount to remit.

Deterministic checks, line by line: GST and QST ratios on the taxable
supplies, sales lines without GST or QST, purchase lines without input tax,
draft invoices dated in the period.

The taxes, registration numbers and filing folder are set per company in the
Invoicing settings. A filed return is frozen.
""",
    "version": "18.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["account", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/tax_return_security.xml",
        "views/tax_return_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
