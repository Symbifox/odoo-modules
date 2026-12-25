{
    "name": "Hour bank — Client rate on quotations",
    "version": "18.0.1.0.0",
    "category": "Services/Project",
    "summary": "Offer the client's hourly rate on new quotation lines",
    "description": """
Hour bank — Client rate on quotations
=====================================

Installs itself when both the hour bank and Sales are installed.

- A new quotation line, or quotation option, on a product sold by the hour
  takes the hourly rate kept on the client's record instead of the pricelist
  price. It can still be changed by hand.
- Existing lines, prices typed by hand and online shop carts never change.
- Salespeople see and keep the client's hourly rate.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_hour_bank", "sale"],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": True,
}
