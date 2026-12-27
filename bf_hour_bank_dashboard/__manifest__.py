{
    "name": "Hour bank: dashboard card",
    # 18.0.1.1.0: the card reads with the reader's rights, never in sudo; a
    #   reader without the right on hour banks gets no card. English source,
    #   French in i18n/fr_CA.po.
    # 18.0.1.1.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_hour_bank_dashboard).
    "version": "18.0.1.1.1",
    "category": "Services/Project",
    "summary": "Adds an Hour bank card to the dashboard",
    "description": """
Hour bank: dashboard card
=========================

Installs itself when bf_hour_bank and bf_home are both installed. Adds an
"Hour bank" card to the dashboard:

* threshold alerts of the last 30 days, and the date of the last one;
* watched banks out of active banks;
* banks that no active threshold watches: the counter is clickable and opens
  the list.

The card computes no balance: the bf_hour_bank balance is a non-stored compute
that re-runs a full report query per bank, and the home screen (bf_home)
already carries that reading.

The card reads with the reader's rights: whoever may not read hour banks sees
no card.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": [
        "bf_hour_bank",
        "bf_home",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_hour_bank_dashboard/static/src/js/hour_bank_card_patch.js",
            "bf_hour_bank_dashboard/static/src/xml/hour_bank_card.xml",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": True,
}
