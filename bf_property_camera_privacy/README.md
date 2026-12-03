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
  on site and by the notice. The notice says what may be filmed (the
  entrance, and common areas such as the lobby, the parking, a corridor or the
  parcel room, only for a real problem a less intrusive solution does not
  solve; never the inside of the units or their doors, a washroom or a
  changing room), who may watch the footage and why, that each viewing and copy is recorded, that no facial recognition is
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

**Upgrading from 18.0.1.0.0.** The purpose and the notice are `noupdate`
records, which an upgrade leaves alone. The 18.0.1.1.0 migration rewrites the
summary and the notice to name the common areas, but only where they still
hold the whole 18.0.1.0.0 text (kept in the migration folder, compared
without tags or blanks); a text the organisation has edited, even by one word,
is left as is, with a warning in the log. The summary is rewritten only if
every language still holds its 18.0.1.0.0 value (the source against the
original text, English against the original catalogue translation); it is
then retranslated from the module's own catalogue, the same way a fresh
install does, because a catalogue reload that does not overwrite keeps the old
value of a language that already has one. Running the migration again changes
nothing and warns of nothing. If the organisation published a version of the
notice, that version keeps the old text: the log says so, and a new version
serves the new one.

The notice does not replace the sign on site, which the CAI's guide expects
before a person enters the field.

## Dependencies

`bf_property_camera`, `privacy_consent`.

## Tests

16 tests: purpose and notice in both languages; same period, longer period, no
period, live only; company policy over the common one; no policy at all; the
journal's own purpose and period; correction and sound named in the notice; undertakings, not facts;
the common areas named in the notice and the summary; the migration rewriting the whole
18.0.1.0.0 text and retranslating the summary; a text edited late in the notice, or in any
language of the summary, left alone; a second run changing and warning of nothing; empty texts.
Eight mutants of the migration and the notice, all caught. The migration was also replayed for real (18.0.1.0.0 installed, then
upgraded) and compared with a fresh install: same notice, same summary in every language.

## Licence

Business Source License 1.1, see [`LICENSE`](LICENSE). Change Date 2030-12-02,
then LGPL-3.0-or-later. Same grant as `bf_property_access`.

## Acknowledgements

Created and maintained by Les services de consultation Blue Fox, Inc. AI coding
assistants were used as productivity tools during development.
