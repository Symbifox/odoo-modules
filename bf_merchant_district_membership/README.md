# Merchant district membership

One membership, and one vote, per establishment of a merchant district, paid as
the city's lists of payers say. An add-on joining `bf_merchant_district` to
`bf_membership` and `bf_membership_assembly`; neither of the two is changed.

## Why one contact per establishment

The register of voters of `bf_membership_assembly` counts contacts: one live
membership per contact, one voter line per contact. A business that occupies two
premises of the district is two establishments, and has two votes. Each occupation
therefore gets its own contact, an organization under the business, named after the
sign and placed at the premises. The membership, the vote and the list of voters
carry that contact.

## The memberships follow the register

The memberships of a levy year are never typed in: they are derived from the
register, and kept in line with it.

1. **Membership category of the district** (district form, *Create it*):
   organizations, admitted by law, one vote each, over the district's fiscal year.
   No fee (the city bills the levy), no grace, no renewal reminder.
2. **Adopted levy → Create the memberships**. For each premises levied, the chain
   of its occupants over the year: the occupant of the reference date (Cities and
   Towns Act, s. 458.29), then each later occupant, who succeeds the previous one
   (s. 458.30). Each gets a membership from the day it moved in to the end of the
   year, withdrawn the day after it left. A premises that was vacant on the
   reference date owes no levy, and has no member that year.
3. **Every move entered afterwards updates them**, whatever the path (the change
   of occupant wizard, the occupation form, a correction of dates, a deleted
   occupation) and whatever the order: the same occupations give the same members.
   A move entered by mistake and deleted withdraws the membership it gave, and the
   previous occupant is a member again.
4. **List of payers imported → Record the payments in the memberships**. Paid in
   full: every membership of the premises for the year is settled (source *The
   city*, or *Succession* for a later occupant) and names the list. Paid in part
   or not at all: to pay, and no vote (s. 458.23). Each pass reads every list of
   the year again, so a corrected or complementary list changes the memberships
   both ways. A premises billed by no billing list owes the levy of the
   simulation, before taxes. Each membership names the list of payers that paid
   it. The button refuses while a line of any list of the year is not matched
   with certainty (gaps *City line matching no premises*, *Premises on two
   lines*, *Name differs from the occupant*): settle them first.
5. **Who votes for the establishment**: an organization does not vote, a person
   votes for it. The contact person of the occupation, if it belongs to the
   business, becomes its voting delegate, from the day the occupant moved in. A
   delegate already named is never replaced: the managers change it with the
   delegates of `bf_membership`. When the occupant leaves, its delegates'
   mandates end on its last day; when the business of an occupation is corrected,
   the delegates of the former business leave, and the contact takes the new name.
6. **Assembly**: the establishments that are members on the reference date and
   have paid vote. If the occupant changed since, the successor holds the vote on
   the day of the assembly, through its delegate of that day; a premises vacant
   that day has no vote. An assembly held after the end of the levy year follows
   the occupants of that year only: if the occupant of the year left before the
   assembly, the premises has no vote until the next year's memberships cover the
   reference date. The list of voters shows the premises behind each vote, and
   the list of payers that settled it. The other members of the company vote as `bf_membership_assembly`
   says.

Nobody gives or takes an establishment's vote by hand: on these memberships, the
buttons to accept, refuse, mark as paid, exempt, renew and withdraw are hidden,
and the payment, member, dates, category and links are refused to any write but
the module's own passes. The category of a district does not change its kind,
period or vote by hand. Two establishment contacts are not merged. The daily
pass of `bf_membership` neither renews nor reminds them.

One association per company: an assembly of `bf_membership_assembly` covers the
whole company, so two districts kept in one company would vote together.

## Roles

- **District staff** record the moves and read the establishments' memberships
  and the districts' categories, nothing else of the membership registers: not
  the other members of the company, not the assemblies.
- **District managers** are membership managers: they create the category and the
  memberships, record the payments, name the delegates and hold the assemblies.

## Before relying on it

Cities and Towns Act (Québec), s. 458.23 (only those who paid vote), 458.29 (the
occupant of the first day) and 458.30 (the successor takes over): read the
articles in force, and the by-law of the district, before an assembly. The
reading of 458.30 applied here, the successor holding the vote of a premises paid
for, even after a vacancy during the year, is the module's, not a ruling.

## Requirements

* Odoo 18.0, with `bf_merchant_district` and `bf_membership_assembly` (which brings
  `bf_membership`), all published in this repository.
* `bf_membership` 18.0.1.0.8 or later is recommended: the establishments' memberships
  are then read in English or French (`fr_CA`) according to the reader.

## Languages

The module is written in English and ships a complete French (`fr_CA`) catalogue.

## Changelog

- **18.0.1.0.2**: the module's name and summary in Apps are translated in the
  `fr_CA` catalogue, so a French-speaking database lists it in French.
- **18.0.1.0.1**: first public release.

## License

Business Source License 1.1. The manifest says `Other proprietary` because the
manifest schema has no BUSL value; the `LICENSE` file governs.

* Licensor: Les services de consultation Blue Fox, Inc.
* You may use the module in production for your own internal business
  operations. Providing it to third parties as a product or service (hosted,
  managed or resold) requires a separate written agreement with the Licensor.
* Each version converts to LGPL-3.0-or-later at its Change Date; for this
  version, `LICENSE` sets 2028-12-18.

See `LICENSE` for the full terms.
