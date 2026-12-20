# Insurance coverage (`bf_insurance`)

A small business holds a handful of policies, each with its own insurer,
broker, limits and expiry date. They usually live in a folder nobody opens
until a client asks for a certificate, or until a policy has already lapsed: a
policy that is not renewed ends at 12:01 a.m. on its expiry date. This module
keeps them as records, reminds the person in charge before each expiry, and
shows what the business holds against what its line of business usually needs.

## What it adds

**Policies and bonds** (Insurance > Policies and bonds)

- Insurer (or surety), broker, policy number, period, premium and payment
  frequency, the person in charge.
- **Coverages**: one line per coverage, with its limit per occurrence, its
  aggregate limit and its deductible. A policy often carries several (general
  liability and contractor's equipment, for instance).
- **Endorsements**: additional insured, primary and non-contributory, waiver
  of subrogation, notice of cancellation, each with the party it names. Each of
  these needs its own endorsement: a line on a certificate does not replace it.
- **Bonds**: a licence bond (for instance the one the Régie du bâtiment du
  Québec requires from a contractor) is recorded like a policy, with the amount
  guaranteed as its limit and the regulator as the obligee. It follows the same
  reminders. Bonds and attestations are marked as not being insurance.

**The lifecycle**

Draft, in force, renewal in progress, renewed, expired (or cancelled).

- *Put in force* needs at least one coverage. A policy whose period is already
  over goes straight to expired, so past periods can be recorded.
- The expiry day itself is not covered. The scheduled action runs shortly
  after midnight (Eastern time) and marks the policy expired on that day.
- *Renew* copies the policy, its coverages and its endorsements into a draft
  that starts on the expiry date, for the same length (whole months stay whole
  months, a period ending on the last day of a month still does), linked to the
  previous period. Renewing again opens the same draft.
- Putting the renewal in force marks the previous period renewed and closes its
  reminder, even when the binder comes after the expiry.
- Cancelling or deleting the renewal, even once in force, puts the previous
  period back to what its dates say: in force with its reminder, or expired.
- Changing the expiry (an extension by the broker) drops the reminder given for
  the old date, and puts back in force a period that had already expired.
- A policy that was ever in force is cancelled, never deleted, even after
  going back to draft.
- The status and the reminder change only through the buttons and the
  scheduled action, by RPC as well.

**Reminders**: a daily scheduled action gives the person in charge one
activity, with the usual notification, in their language, when the policy
enters its reminder window (90 days before expiry by
default, set per company and per policy), due 30 days before expiry, and marks
expired the policies whose period is over. "Today" is the day where the person
in charge works (their time zone, else the company's). A renewal drafted early
and left aside does not silence the reminder: nothing is bound until it is put
in force. When the person in charge is archived, the reminder goes to who
created the policy, else to an insurance administrator of the company; never
to the system account. Brokers advise starting a renewal 60 to 90 days ahead:
no rule fixes the number.

**Claims-made policies**: professional liability and cyber policies are
usually written on a claims-made basis, which covers claims made during the
period for work done after a retroactive date. The policy keeps that date and
an extended reporting period, and warns, before it binds, when:

- a claims-made policy has no retroactive date;
- a renewal moves the retroactive date forward (claims about work done between
  the two dates are no longer covered);
- there is a gap between two periods;
- a claims-made policy is followed by an occurrence policy without extended
  reporting on the previous one.

**Claims** (Insurance > Claims): a loss reported under a policy, with its date,
the insurer's claim number, the adjuster, the amounts claimed, the deductible
applied and the amount paid, from *to report* to *settled*, *denied* or
*withdrawn*. A claim often names an injured person or a third party's property:
only the **Claims** group reads claims, and a policy's claims button counts the
claims of all its periods, earlier and later, which is what the broker asks
for at renewal. As everywhere in Odoo, who follows a record and the activities
assigned to someone stay visible to that person: assign claim activities to
members of the Claims group.

**Lines of business and the overview**

- Four starter lines of business are delivered: construction and trades,
  professional services, retail and food service, non-profit organization. Each
  proposes the coverages such a business usually needs.
- The coverage catalogue (16 coverages) says, for each one, whether it is
  required by law or a regulator (the RBQ licence bond), required by law when
  it applies (automobile liability when the business owns a vehicle,
  professional liability for members of a professional order), often required
  by contracts, or advised, and why. The reasons are informational: check the
  current text with the regulator or a broker.
- In Configuration > Company settings, the insurance administrator picks the
  company's lines of business and its reminder lead time. *Overview* then lists
  their coverages, plus any other coverage one of its policies carries, as in
  force, expiring (inside the reminder window, renewals already bound and still
  carrying that coverage included) or missing. A missing coverage required by
  law shows in red. Attestations (CNESST) are received from others: they are
  followed on each subcontract, not in the overview.
- Everything that differs from one line of business to another is data: a new
  line of business or coverage is a record, never code.

## Partners: certificates received and subcontracts

- **Requirement profiles** (Configuration): what the company requires from a
  kind of partner, coverage by coverage: minimum limits (per occurrence,
  aggregate, in any currency, converted at the day's rate), the company named
  additional insured, waiver of subrogation, primary and non-contributory,
  minimum notice of cancellation, and whether each subcontract needs the CNESST
  end-of-contract attestation. Three starter profiles: subcontractor on site,
  supplier on the premises, caterer or bar at an event. A partner gets its
  profile on its form (Insurance tab), per company. The requirements, the
  certificates and the status are those of the partner's company: a certificate
  or a subcontract recorded on one of its contacts counts for it.
- **Certificates received**: what a partner sends, recorded with its coverages,
  endorsements and the document itself. A certificate counts only once someone
  has **checked it against the document**; from then on it is frozen, its
  documents included (they cannot be rewritten, deleted nor made public; a
  storage migration that moves the same bytes still runs): a new certificate is
  recorded instead. A document is uploaded on the record it proves: a file
  attached to another record cannot be linked as proof.
- **Status of a partner**, per requirement: compliant, expiring (within the
  company's certificate reminder delay), insufficient (a limit or an
  endorsement short), expired or missing. A certificate that takes over by the
  expiry of the current one settles it. **Partners to follow up** lists every
  partner not in order.
- **Reminders**: the scheduled action gives the person in charge (else an
  insurance administrator) one activity per certificate a requirement rests on
  while it is expiring or expired. It closes it once an up-to-date certificate
  is checked, or when the partner loses its requirements. A certificate
  expired for more than 90 days raises no reminder; the partner stays listed.
- **Subcontracts**: in Québec, the principal of a contract can be held to pay
  the CNESST contributions its contractor owes for that contract; only the
  end-of-contract attestation releases it, not a compliance check made before.
  A subcontract whose partner's requirements ask for it, read when it closes,
  closes only with the attestation's number, date and document. An insurance
  administrator can waive it, with a reason kept in the history (a
  self-employed person without workers, for instance). Once the work has ended,
  the scheduled action asks the person in charge to obtain it. The
  subcontractor is chosen while the subcontract is a draft. A closed
  subcontract is frozen and kept, its attestation included, even from an
  administrator. A copy carries neither the attestation nor a waiver.

With Document requests installed, the bridge module
`bf_insurance_document_request` asks a partner for its certificate through a
secure upload link.

## Certificates given to clients

In Canada a certificate of insurance is produced by the insurer or the broker;
the business gives it to its client (a municipality, a landlord, a principal)
and must give an up-to-date one when its policies renew.

- **Certificates given** (Partners menu): the holder, the company's policies the
  certificate attests, the client's requirements (a requirement profile), the
  document the broker produced, and the expiry (by default the nearest expiry
  of its policies). States: to obtain, given (frozen, document required),
  replaced, no longer needed.
- **Gaps before giving**: the client's requirements are compared with the
  company's policies in force: a coverage no policy carries, a limit below the
  minimum, the client not named additional insured (an endorsement naming the
  client, or no one, counts), no waiver, not primary, a notice too short. A gap
  does not block: the broker fixes the policy. A certificate given despite gaps
  keeps them in its history.
- **Reminders**: before a certificate given expires, while the client still
  expects one (*Keep up to date*), the person in charge (else an insurance
  administrator) gets one activity. Giving an up-to-date certificate to the
  same holder replaces the older ones whose every coverage it carries, and
  closes their reminders; a certificate for another coverage, or for another
  site of the same client, stays. Marking the reminder done does not settle
  it: it comes back until an up-to-date certificate is given or the client no
  longer needs one.
- A renewal can be certified before it starts: its gaps are measured on its
  first day. A requirement in a currency without an exchange rate is reported
  as such, never compared at par. An umbrella policy adds to the general and
  automobile liability limits, per occurrence and in aggregate.

With Service agreements installed, the bridge `bf_insurance_agreement` puts the
requirements on the agreement and prepares the certificate to obtain when the
agreement comes into force.

## Access

- **User**: reads the catalogue and the requirement profiles, keeps the
  policies (create, edit, renew, cancel), the certificates received and given,
  and the subcontracts. Cannot delete a policy, a checked certificate nor a
  subcontract, nor read claims, nor waive a CNESST attestation.
- **Claims**: a user who also keeps the claims.
- **Administrator**: everything, the catalogue, the lines of business and the
  company settings included.

Policies, coverages, endorsements, claims, certificates and subcontracts belong
to one company and are only seen in it; a partner's requirements and status are
per company. Catalogue entries without a company are shared.

## Activity types that keep done activities

When the *To-Do* activity type keeps done activities, a reminder marked done is
archived instead of deleted. The module then lets go of it, so the next reminder
can come: no reminder stays stuck on an archived activity.

## Bridges

Three companion modules, each installed by hand where both sides are installed:

- `bf_insurance_agreement`: the insurance a service agreement requires, checked
  against the firm's policies in force, and a certificate to obtain for the
  client when the agreement comes into force.
- `bf_insurance_document_request`: a partner's certificate is asked for through
  a document request.
- `bf_insurance_fleet`: the vehicles an automobile policy covers, and an
  insurance status on each vehicle.

## Requirements

* Odoo 18.0 (Community or Enterprise), with `mail`.

## Languages

The module is written in English and ships a complete French (`fr_CA`)
catalogue, its Apps listing included.

## Changelog

* 18.0.1.2.2: the button that starts a subcontract reads « Démarrer » in French
  (it shared its source string with the start dates, shown « Début »); the claim
  filters read « Sinistres ouverts / fermés ».
* 18.0.1.2.1: first public release.

## License

Business Source License 1.1. The manifest says `Other proprietary` because the
manifest schema has no BUSL value; the `LICENSE` file governs.

* Licensor: Les services de consultation Blue Fox, Inc.
* You may use the module in production for your own internal business
  operations. Providing it to third parties as a product or service (hosted,
  managed or resold) requires a separate written agreement with the Licensor.
* Each version converts to LGPL-3.0-or-later at its Change Date; for this
  version, `LICENSE` sets 2028-12-20.

See `LICENSE` for the full terms.
