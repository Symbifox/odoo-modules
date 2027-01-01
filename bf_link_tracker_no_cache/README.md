# Link Tracker: redirect without cache (`bf_link_tracker_no_cache`)

Odoo's short links (`/r/<code>`) answer with a **301 Moved Permanently** and no
cache header. A browser keeps a 301 almost forever: once someone has clicked a
link, changing its target URL in Odoo no longer reaches them. They land on the
old page.

This module turns every `/r/...` 301 into a **302 Found** with
`Cache-Control: no-store`, so changing where a short link leads works for every
click, including people who clicked before.

## What it covers

- `/r/<code>` (Link Tracker, email signatures, any manual short link);
- `/r/<code>/m/<trace>` (mass mailing) and `/r/<code>/s/<sms>` (SMS marketing);
- the same paths behind a website language prefix (`/fr/r/...`).

Clicks are counted as before. A code that does not exist still answers 404.
Other redirects of the site are not touched.

## Configuration

None.

## Why it matters

A short link is printed in emails, signatures and documents that stay in
mailboxes for years. Its whole point is that its destination can change: a
booking page replaced by another tool, a folder moved. With a 301, that change
only reaches people who never clicked.

## Requirements

- Odoo 18.0 Community: `link_tracker`.

## Languages

The module shows no text of its own. Its name and summary in Apps ship in French
(`fr_CA`) in `i18n/`.

## Version history

- **18.0.1.0.0**: first release.

## Licence

LGPL-3. See `LICENSE`.
