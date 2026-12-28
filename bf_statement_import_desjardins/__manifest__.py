{
    "name": "Symbifox: Desjardins OFX import (new platform)",
    "version": "18.0.1.1.2",
    "category": "Accounting/Accounting",
    "summary": "Recognise the OFX files of Desjardins' new credit card platform and import them right",
    "description": """
Desjardins OFX import, new platform
===================================

The OFX files of Desjardins' new credit card platform differ from the old ones:
the account is a short identifier instead of the card number, the transaction
identifiers follow a new format and the balance is always 0.00. Until November 2026 the
signs were also reversed (purchases as credits); the file of 2026-12-01 has them right.

This module recognises such a file, finds the card's journal through an identifier
stored on the journal (learned the first time the file is imported from that journal),
settles the direction of the signs (transactions already in the journal, then the card
payments, which must be positive) and reverses them only when needed, ignores the file's
balance, and skips the transactions that were already imported under the old format
(same amount, date within three days).

The notice opens the next view (the statement, or the reconciliation) with its help
rendered as HTML: Odoo 18 would show the empty reconciliation's "Nothing to reconcile"
with its tags as text.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "depends": [
        "account_statement_import_ofx",
        # Its "Import and start reconciling" button shows the same notice.
        "account_statement_import_file_reconcile_oca",
    ],
    "data": [
        "views/account_journal_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_statement_import_desjardins/static/src/scss/statement_import_notice.scss",
            "bf_statement_import_desjardins/static/src/js/notification_next_help.js",
        ],
    },
    "installable": True,
    "application": False,
}
