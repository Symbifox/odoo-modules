{
    "name": "Tracked links in outgoing emails",
    "version": "18.0.1.0.0",
    "category": "Productivity/Discuss",
    "summary": "Replace the links of outgoing emails by tracked short links, and change "
               "where they lead after sending",
    "description": """
Once an email is sent, its links are frozen in the recipient's mailbox. A shared
folder that moves, a booking page replaced by another tool, a document sent by
mistake: the email keeps pointing to the old place.

With this module, the links of outgoing emails become short links ``/r/...``
from Odoo's Link Tracker. Each link of each email is its own tracked link:

* **change where it leads** after sending, for one email (the sender or an
  administrator) or for every email that contains the address (administrators);
* **count the clicks**, per link and per email.

Redirections answer with a 302 that browsers do not cache (module
``bf_link_tracker_no_cache``): a change reaches people who already clicked.

**When links are tracked.** Off by default. The most precise choice wins:

1. the message itself (option "Links" in the full composer);
2. the recipient (contact form); among several recipients, one "Never" wins;
3. the project (project settings), for the project and its tasks;
4. the general setting (Settings, Emails).

**Links never tracked.** Links that carry a secret (known token routes, anything
that looks like a key in the path, the query or the fragment, secret parameter
names, user:password@), unsubscribe and unfollow links, mailto/tel/sms links,
links already shortened, and mass mailings (they track their own links). Only
our own emails are tracked, never an incoming email relayed by notification,
nor a link inside a quoted message or already in an incoming email of the same
document.

**Who sees what.** A tracked link from a sent email is visible to its sender
(the internal user recorded when the email left) and to administrators only,
with its clicks (date, IP address and country, as every short link of Odoo).
Its code is 12 random characters. Only the wizard changes it: a new destination
must be an https:// address, and each change is recorded in a journal that
nobody can change or delete, and in a log note on the document.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["mail", "link_tracker", "project", "bf_link_tracker_no_cache"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rules.xml",
        "views/link_tracker_views.xml",
        "views/link_repoint_views.xml",
        "views/other_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
    "uninstall_hook": "uninstall_hook",
}
