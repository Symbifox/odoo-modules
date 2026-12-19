# Insurance coverage: fleet (`bf_insurance_fleet`)

Bridge between **Insurance coverage** (`bf_insurance`) and **Fleet** (`fleet`).
Install it where both are installed: it does not
install itself.

## What it adds

- **Vehicles on a policy**: an automobile policy lists the vehicles it covers,
  or is marked *Covers the whole fleet*. A renewal starts with the same list.
- **Insurance status on each vehicle**: *Covered* (with the date it is insured
  until, renewals included), *Expiring* (within the policy's renewal lead time,
  and no renewal covering it is in force yet), *Not covered*, or *Not on the
  road*. The vehicle list shows it, and two filters find the vehicles not
  insured or whose insurance is expiring.
- **A reminder for each vehicle on the road that no policy covers**: an
  activity, once, for the vehicle's fleet manager if they hold insurance
  rights, else an insurance administrator. It closes as soon as a policy covers
  the vehicle, or the vehicle leaves the road (archived, or a status that is
  not insured).

Fleet users see the status of a vehicle; the policies stay with insurance
users. Insurance users without fleet rights open automobile policies as usual,
without the *Vehicles* tab. The reminder goes to someone who can open the
vehicle.

## Configuration

- **Which coverages insure vehicles**: *Covers the company's vehicles* on a
  coverage type. Owned automobile liability does out of the box; non-owned
  automobile does not, since it covers cars the company does not own.
- **Which vehicle statuses are on the road**: *Must be insured* on each fleet
  status (Fleet > Configuration > Status, developer mode). *New request*, *To
  order* and *Downgraded* are not, out of the box; every other status is.

## Behaviour worth knowing

- A vehicle without a company is covered by a policy of any company.
- A vehicle taken off a policy gets its reminder at the next daily check
  (05:35), not at once; a vehicle added to a policy has its reminder closed at
  once.
- A policy cancelled during its period stops covering its vehicles at once;
  their reminders come at the next daily check.
- A vehicle moved to another company leaves the running policies of the old
  one, with a note on each; past periods keep it, as the record of what they
  covered.
- The vehicle list of a policy is tracked for users with fleet rights only.
- Vehicles are added to a policy from the policy, never from the vehicle: the
  policy's history records it.
- Fleet's own contracts (including *Insurance* contracts and their costs) are
  untouched: this bridge says whether a vehicle is insured, Fleet still tracks
  what it costs.

## Not in this version

- Drivers (licence, record) and the vehicles a policy excludes.
- Reading the vehicle list from the insurer's schedule.

## Requirements

* Odoo 18.0, with `bf_insurance` (in this repository) and Odoo's `fleet`.

## Languages

The module is written in English and ships a complete French (`fr_CA`)
catalogue, its Apps listing included.

## Changelog

* 18.0.1.0.1: first public release.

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
