# Federation: instant ticket (`bf_federation_incident`)

When Odoo shows an error to someone on a managed instance, the error dialog
offers **"⚡ Instant ticket with X"**, X being the IT provider this instance has
designated. One click, and the report goes to that provider over the signed
federation channel. The person sees right away whether it arrived, then receives
the ticket number and its progress in their inbox.

## No provider is written into the code

The provider is a **federated peer** the instance has paired with and ticked as
**Our IT provider** (*Federation › Peers*, *Instant ticket* section). Any IT
services company running its own Symbifox can be one. With no provider
designated, the error dialog stays Odoo's own.

* One provider per company.
* **Crashes only** by default. The administrator can open warnings too
  (missing field, access denied, a blocking rule): *Offer the button on*.
* The button only appears once the peer has announced that it accepts instant
  tickets. Testing the connection refreshes what it announces.

## What travels

What the dialog already showed: title, exception, message, traceback, page
(its path only, without query or anchor), model, the modules named in the traceback with their installed version, the Odoo
version and the browser, plus the name and email of the person reporting.
**Before it leaves**, the message and the traceback lose what looks like personal
data: email addresses, runs of nine digits or more (phone, SIN, card), postal
codes, and values a database constraint quotes back. The message is capped at
2,000 characters and the traceback at 20,000 (its start and end are kept).

## What does not pile up

* The same error from the same person within ten minutes is the same ticket.
* Twenty tickets an hour per person at most; past that, the dialog says so.
* An error's fingerprint ignores line numbers and values: the same error on
  another record, or after an upgrade, keeps its fingerprint.

## Delivery

The report leaves **within the click** if the provider answers. Otherwise it
waits in the federation outbox, which retries with back-off; the person reads
that the ticket is saved and will reach X as soon as the link is back.

## On the provider's side

The same model receives the mirror (*Federation › Instant tickets*). Without a
helpdesk, the mirror notifies the person chosen on the peer. With
`helpdesk_mgmt`, the `bf_federation_incident_helpdesk` bridge installs itself
and turns it into a helpdesk ticket.

## Access rights

Everyone reads their own reports and can write on them (the message follows to
the provider); project managers and administrators read them all. Each side writes
only what is its own: the provider cannot rewrite a report, and the client cannot
set the state of the provider's ticket. The provider
never learns anything about the record the person was editing beyond what the
error dialog showed.

## License

Business Source License 1.1, see [LICENSE](LICENSE).
