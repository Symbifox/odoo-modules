# Changelog

## 18.0.1.1.0 (2026-12-04)

Follows the "Access code recipient" field that `bf_stepbystep_clients`
18.0.2.12.0 adds to the project. When a beneficiary is named, the recipient is
chosen among the beneficiary's contacts, never among the payer's: the bridge
tells the carrier module which party the page names. The chosen contact comes
before the bridge's own fallback (the beneficiary contact of a company without
an address). Naming, changing or removing the beneficiary refuses a recipient
that no longer belongs to the named party; the form clears it by itself. While a
chosen recipient is valid, changing the beneficiary contact under it no longer
forgets the codes and devices: the reader did not change.

What the reader does on the page is now logged under the reader's name. On a
mandate with a beneficiary, the note of a deposited document, and the note of a
document set aside with "I have nothing to provide here", are written under the
beneficiary's name instead of the ordering customer's, who clicked nothing.
Nobody is subscribed by it. Without a beneficiary, nothing changes.

Requires `bf_stepbystep_clients` 18.0.2.12.0 or later.

## 18.0.1.0.1 (2026-11-28)

The bridge no longer rewrites the client the page names when no beneficiary is
set. The value was the same in production, but rewriting it erased what another
bridge, or a test of `bf_stepbystep_clients` standing in for one, had put
there: the access code then went to the payer instead of the reader. Access-code
tests now run on the real beneficiary field.

Changing who reads the page now forgets the mandate's access codes and
recognised devices, as the "forget devices" button does: naming, changing or
removing the beneficiary, or changing the ordering customer when no beneficiary
is named. A device recognised before the change no longer opens a page that
names someone else. Moving between two contacts of a company that has its own
address forgets nothing; under a company without one, the contact is who
receives the code, and changing it does forget.

A beneficiary entered as a contact receives the code at their own address when
their company has none, instead of being left out, including when the ordering
customer is another contact of that same company. The fallback stays with the
beneficiary, skips an archived contact, and never reaches a payer from another
company.

## 18.0.1.0.0 (2026-11-10)

First version. The progress page of `bf_stepbystep_clients` names the
beneficiary carried by `bf_project_beneficiary`, and speaks its language, when
the mandate is paid by someone else. Falls back to the ordering customer on
both counts, so a tenant without beneficiaries reads exactly as before.
