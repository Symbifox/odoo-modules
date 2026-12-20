# bf_stepbystep_meeting — Speaking time in Progression

A bridge module between `bf_stepbystep_clients` (Progression) and `bf_meeting`
(meeting reports). In the detail of a mandate, it shows **who spoke in the
meetings of the project**: the share of speaking time of the team, of the
client and of the voices that could not be identified, meeting after meeting.

It is a bridge, not part of the core, because Progression does not depend on
the meeting module and must not require it.

## What it adds

- A **Speaking time in meetings** card in the detail of a mandate, above the
  recent activity:
  - one bar per meeting report of the project (the last twelve), oldest first:
    team, client, unidentified;
  - the average over those meetings, each weighted by its length (a report
    without a length is weighted by its measured speaking time).
- A company setting, **Settings › Progress › Meetings › Speaking time of the
  meetings**, checked by default. Unchecked, the card disappears.

## Where the figures come from

The speaking time of each meeting report is computed by `bf_meeting` (exact
from the recording's segments when the meeting processor sent them,
approximate from the timestamps of the transcript, or estimated from its
words). Only **shares** are carried over: when a transcript has no timestamps,
minutes are underestimated but shares hold. Such a meeting is marked **≈**.

## Team or client

The names of the transcript are strings, not contacts: "Alexis",
"Alexis M.", "Alexis Martel", "Speaker 2". Each name is matched, in order:

1. a diarization or machine label ("Speaker 2", "Voicemail"): unidentified;
2. the full name of a known person, case and accents ignored;
3. a role label that carries the full name of a company (see below);
4. the first name (and the initial of the last name, if any) of one or more
   persons **of the meeting or of the mandate** (attendees, organizer, client
   contacts, project manager and internal followers of the project), **if
   they are all on the same side**;
5. otherwise: unidentified.

The module does not guess beyond these rules, but rule 4 has a known limit: a
guest of the client who is on no list and shares the first name of someone on
the mandate's team is counted on the team's side.

The known persons are the attendees and the organizer of the meeting, the
client of the project and its contacts, and the internal users of the company.
An internal user who is neither in the meeting nor on the mandate answers to
their full name only.
A person is on the team if they have an internal user, on the client's side
otherwise: the **client and guests** side gathers everyone outside the team, the
client's people and the other guests of the meeting. A role label that carries
the full name of a company of the database ("Blue Fox consultant") is on the
team, one that carries the full name of the client, on the client's side. A
project whose "client" is a company of the database is internal: it has no
client side of its own.

Voices are recognized automatically and can be mixed up: a two-person call can
swap its two speakers. The card says so.

## Access

The dashboard reads with the rights of the user: a meeting report the user
cannot read is left out, and without access to meetings the card does not
appear. The bridge adds no route and nothing on the client's public page.

## Dependencies

`bf_stepbystep_clients`, `bf_meeting` (18.0.3.80.0 or later).

⚠️ **It needs `bf_meeting` 18.0.3.80.0 or later** (`_bf_speaking_stats`,
`speaking_stats_json`); `depends` cannot carry a version floor.

## Languages

The module's labels are written in English, with a French catalogue
(`i18n/fr_CA.po`): the card and the company setting read in French for a
French-speaking user.

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2028-12-20, this version converts automatically to
  **LGPL-3.0-or-later**.
