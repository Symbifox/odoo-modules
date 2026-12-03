# Buildings: Cameras and Privacy (`bf_property_camera_privacy`)

Bridge between building cameras (`bf_property_camera`) and the Québec privacy
register (`privacy_consent`), installed automatically when both are present.

## What it adds

- **A processing purpose, "Building video surveillance"**, in the register of
  processing activities, with its information notice in French and English
  (s. 8 of the private-sector Act) and its retention policy (30 days,
  deletion: the period the Commission d'accès à l'information's guide
  suggests, not one set by law). It requires no consent: the camera serves
  the safety of occupants and property, and people are informed by the sign
  on site and by the notice. The notice says who may watch the footage and
  why, that each viewing and copy is recorded, that no facial recognition is
  done, and how to ask to see one's own footage.
- **A second purpose, "Video surveillance: journal and access requests"**,
  with its retention policy (365 days, the organisation's default): the
  journal of viewings and extractions and the access requests are not footage,
  and their period must not contradict the 30 days of the footage.
- **What is declared against what is done.** Each camera compares how long its
  recorder keeps footage with the period declared in the register, and says
  so when they differ or when no period is declared. The organisation does the
  same for the camera journal. A company's own policy wins over the common
  one. A live-only camera keeps nothing and raises no warning.
- **The notice** names the right of access and the right to have information
  corrected, says the sign tells whether a camera records sound, and states
  what is filmed, who may watch, the logging of each viewing and the absence
  of facial recognition as the organisation's undertakings, not as facts the
  software guarantees.

The notice does not replace the sign on site, which the CAI's guide expects
before a person enters the field.

## Dependencies

`bf_property_camera`, `privacy_consent`.

## Tests

10 tests: purpose and notice in both languages; same period, longer period, no
period, live only; company policy over the common one; no policy at all; the
journal's own purpose and period; correction and sound named in the notice; undertakings, not facts.

## Licence

Business Source License 1.1, see [`LICENSE`](LICENSE). Change Date 2030-12-02,
then LGPL-3.0-or-later. Same grant as `bf_property_access`.

## Acknowledgements

Created and maintained by Les services de consultation Blue Fox, Inc. AI coding
assistants were used as productivity tools during development.
