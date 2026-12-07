# Hosting Status Page

A status page per hosted client, opened by a private link, without an account.

The client sees, for each of its active services:

- the service name, its address, its software and version, and its environment
  when it is not production;
- its status: **Operational**, **Error** (the service answered with an HTTP
  error), **Unreachable** (it did not answer), **Maintenance in progress**,
  **Not monitored** (no probe watches it) or **Status unknown** (the last check
  is more than 15 minutes old);
- its availability over 30 days.

Then the announced maintenance windows that touch the client (upcoming, in
progress, and those of the last 30 days, with only the client's own services), the
updates applied over the last 30 days, and the time of the last check.

A status turns red only after the same number of consecutive failed checks as
the outage alert (`hosting.health_alert_min_consecutive`, 2 by default): a
single failed check, such as a container restart, does not show.

## What the page never shows

Internal codes, servers, containers, notes, the probe's error message and HTTP
code, and other clients' services. The page is built from a whitelist of values;
no record is handed to the template.

This module shows no security advisory. A module that adds a section to the page
overrides `_hosting_status_completer(values, services)`: it receives the page's
values and its services, in the same order as the service rows, and adds strings
and numbers only.

## Publishing

On the client company's form, the **Status page** tab (Hosting Manager group):

- **Publish** creates the address;
- **Copy the address** shows it, ready to paste in an email;
- **New address** revokes the old one;
- **Unpublish** closes the page.

The page belongs to the client company and lists the services attached to the
company itself. Services attached to one of its contacts, or to a subsidiary, do
not appear: moving a contact under another company is a contact-management right,
and it must not move services onto another client's page. A contact cannot have
its own page.

## From the portal

The client's **hosting recipients** (`hosting_management`, a list kept on the company
form) who have a portal account find « Status of your services » on their portal home
and open the same page at `/my/hebergement`, in their own language, with a link back
to their account. No token: the account is enough, provided the person is in the
client's list AND still belongs to the client by Odoo's rule; a contact moved under
another company loses the page at once. This access does not depend on the private
link: unpublishing closes the link, not the portal page of the people named.

When the page is published, the maintenance notice sent to a **named** recipient links
to it. The fallback address used when the list is empty (the company's email, or its
first contact) receives the notice without the link: whoever holds the link opens the
page, so it only goes to people chosen for it.

## The link in emails (18.0.1.4.0)

- **Masked in the chatter.** Every chatter message has the token replaced by
  `jeton-masque`, at creation and on edit: the copy of a notice, a client's reply that
  quotes it, a link pasted by hand. The mask looks for the token's value, whatever the
  address around it (with or without `www.`, `http`, a link rewritten by a mail
  security gateway). The email sent from a template keeps the link; outgoing emails
  (`mail.mail`) are readable by administrators only.
- **Judged when it leaves.** Every status link, masked or not, is judged again for each
  recipient at send time (`_personalize_outgoing_body`): a recipient still named for a
  published page gets the current token; anyone else (removed, moved, archived, an
  address in `email_to` or `email_cc`, a page unpublished or a client archived in the
  meantime) gets the notice without the link paragraph, and any other status link stays
  masked. A reminder scheduled days ahead follows a new address on its own, and the
  mask loses nothing for the people entitled to the page.
- Only links on the database's own address are judged at send time (`get_base_url()` of
  the client): another site's `/etat/...` address is left alone.

## Security

- A token of its own (`secrets.token_urlsafe(32)`), compared in constant time;
  never the partner's signup token nor another model's access token.
- Every closed door answers the same 404: unknown client, contact instead of
  company, archived, unpublished, wrong or malformed token.
- `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow`,
  `Cache-Control: no-store`.
- No portal access right on any hosting model: the controller is the only door.
  The methods that build the page are private (`_` prefix), so they cannot be
  called through RPC.
- Every node added to the contact form carries the group: a user without it
  still opens contact forms.

## Known limits

- Merging contacts (the merge wizard) moves the services of the merged record to
  the surviving one in SQL. Since `hosting_management` 18.0.2.63.2, a merge that
  would move hosting services to another client is refused to anyone outside the
  Hosting Manager group.
- A hosting user (not manager) can attach a service to a published client: that
  is the role.
- The original `.eml` attached to an incoming email (the mail gateway's
  `original_email.eml`, or a filed copy) keeps a client's quote as received, token
  included. If that happens, « New address » on the company form revokes the old link,
  and scheduled notices follow.

## Requirements

- `hosting_management` 18.0.2.65.0 or later (the maintenance windows, the hosting
  recipients and the marked link paragraph of the notice), and Odoo's `portal` module.

## Licence

Business Source License 1.1. Each version converts to LGPL-3.0-or-later on its
Change Date; for this version, 2030-12-07. See [`LICENSE`](LICENSE).

## Version history

- **18.0.1.5.0**: a service declared out of reach of any probe reads "Not monitored", never
  "Unreachable" on the strength of a frozen check. When the host agent goes quiet and the
  last checks only say "unknown", the page says "Status unknown" rather than announcing an
  outage, while a real failure after a silence still reads "Unreachable". The 30-day
  availability leaves out the "unknown" checks, so a service nobody managed to measure no
  longer shows "0.00 %".

- **18.0.1.4.1**: the page of a client with several services opened in tens of seconds; the
  services that have checks over 30 days are now grouped by the database instead of loading
  every check.

- **18.0.1.4.0**: the token is masked in every chatter message (notice copy, quoted reply);
  every status link is judged again for each recipient when the email leaves (new address,
  unpublished page, recipient removed, moved or archived, client archived).

- **18.0.1.3.1**: the status link in a maintenance notice goes only to the client's named
  hosting recipients, never to the fallback address (company email or first contact).
- **18.0.1.3.0**: the page in the portal (`/my/hebergement`) for the client's hosting
  recipients (`hosting_management` 18.0.2.64.0); the maintenance notice links to the
  published page.

- **18.0.1.2.0**: extension point `_hosting_status_completer(values, services)` for
  modules that add a section to the page. Documentation corrected: services
  attached to a contact do not appear on the company's page.

- **18.0.1.1.0**: announced maintenance windows (`hosting.maintenance.window`,
  `hosting_management` 18.0.2.63.1): upcoming and in-progress windows, then those of
  the last 30 days, each listing only the client's own services; "Maintenance in
  progress" on the services a window covers while it runs.
- **18.0.1.0.0**: first version. Services, versions, smoothed status with its
  time, 30-day availability, updates applied.
