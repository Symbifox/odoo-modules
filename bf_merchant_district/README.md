# Merchant district (`bf_merchant_district`)

The register of a commercial district, for the association that serves it: in Quebec, a
*société de développement commercial* (SDC).

An SDC is not a voluntary association. Every business establishment of the district is a
member by law, with one vote per establishment (Cities and Towns Act, s. 458.22). The city
bills and collects the levy, then hands the association the money and the list of the
members who paid (s. 458.32). The levy is charged to whoever occupies the premises on the
first day of the fiscal year (s. 458.29). So the association has to know, all year long,
which premises are occupied and by whom, and to check the city's lists against it.

## What it does

- **Register**: districts, assessment units (roll number, owner, non-residential value,
  total floor area), premises (suite, floor, floor area) and occupations (business, trade
  name, commercial category, from, until). Two occupations of one premises never overlap.
  *Change of occupant* closes the previous occupation the day before the new one starts.
- **Vacancy and turnover**: vacant premises and since when, vacancy rate, new occupants of
  the last twelve months, commercial mix (pivot on the occupations).
- **Levy years**: by-law, adopted budget, rates per floor, floor and ceiling, sales taxes
  shown. *Simulate* computes what each establishment occupied on the reference date would
  pay. An establishment whose data is missing is named, not priced at zero in silence. An
  adopted levy is frozen until it is put back to draft.
- **City lists**: billing list and list of payers, CSV or XLSX, French or English headers.
  Lines are matched on the roll number, then on the address and suite. When several
  premises fit, the occupant's name may decide, and the match is then marked *inferred*; a
  tie decides nothing and the line is left *ambiguous* with its candidates. A match made
  (or undone) by hand is kept when the list is matched again, and when the same file is
  imported again, unless two lines of the file read alike.
- **Gaps to settle**: city line matching no premises, premises on two lines of a billing
  list, on the list but vacant in the register, name different from the occupant,
  occupied but not billed, amount off the simulation by more than the tolerance, billed
  but not paid, paid in part, paid but on no billing list. A gap marked *settled* stays
  settled when the gaps are recomputed or the file imported again, as long as the city's
  amounts on it do not change.

## The levy formula

The formula of the Montréal boroughs:

    base  = floor area of the premises × non-residential value of the unit
            ÷ total floor area of the unit's premises
    levy  = base × rate of the floor (ground floor, other floors)
            raised to the floor, brought down to the ceiling

## What it does not do

It never bills: the city does. Membership, assemblies and votes come with
`bf_merchant_district_membership`, on top of `bf_membership`.

## Rights

- *District staff*: keeps the register; reads the levy years and the city lists.
- *District manager*: sets up the districts, the levy years and their rates, imports the
  city's lists and settles the gaps.

Every record follows the company of its district, except the commercial categories: they
are one list shared by all the companies of the database, kept by the district managers.

## Requirements

* Odoo 18.0 (Community or Enterprise), with `contacts` and `mail`.
* Reading XLSX lists uses `openpyxl`, which Odoo already ships.

## Languages

The module is written in English and ships a complete French (`fr_CA`) catalogue. The
city's lists are read with French or English column headers.

## Changelog

- **18.0.1.0.1**: the module's name and summary in Apps are translated in the
  `fr_CA` catalogue, so a French-speaking database lists it in French.
- **18.0.1.0.0**: first public release.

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
