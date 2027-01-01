{
    "name": "Link Tracker: redirect without cache",
    "version": "18.0.1.0.0",
    "category": "Marketing",
    "summary": "Short links /r/ answer with a 302 that browsers do not cache, "
               "so changing a link's destination reaches everyone",
    "description": """
Odoo's short links (``/r/<code>``, and the mass mailing and SMS variants) answer
with a **301 Moved Permanently** and no cache header. Browsers keep a 301 almost
forever: once someone has clicked a link, changing its target URL in Odoo no
longer reaches them, they land on the old page.

This module turns every ``/r/...`` 301 into a **302 Found** with
``Cache-Control: no-store``. Changing a link's destination then works for every
click, including people who clicked before. Clicks are still counted as usual.

Nothing to configure.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["link_tracker"],
    "installable": True,
    "application": False,
    "auto_install": False,
}
