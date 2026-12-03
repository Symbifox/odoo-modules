# Buildings: Cameras (`bf_property_camera`)

A camera at a building's front door, in its lobby, its garage or its parcel
room films residents, visitors, couriers and staff. Québec's privacy law and the Commission d'accès à l'information's guide
on video surveillance expect the organisation to be able to show what is
filmed and what is not, that people are told before they enter the field, how
long footage is kept, who may watch it, who did, and how a person filmed can
see the footage that shows them. This module keeps that register.

**It keeps no footage.** It reads no stream, stores no image, holds no
thumbnail and talks to no recorder. The link to the stream is an address that
opens the manufacturer's own interface in a new tab, where each person signs
in with their own account.

## What it adds

| Where | What |
|---|---|
| `bf.property.camera` | A camera in a building, tied to an access point (the intercom, the garage door), to a filmed common area, or to both: what it films and what is excluded from its field, whether it records sound, its recording mode, how long the recorder keeps footage, where footage is kept (on site, cloud in Québec, in Canada, abroad), the manufacturer's name, the sign (date posted, where, photo), the person responsible, **who has access to the footage** (a list of named users), and the link to the stream. |
| `bf.property.camera.area` | A filmed common area (entrance, lobby, corridor, parking, parcel room, elevator, shared laundry, shared storage, building grounds, other): **why it is filmed** (required), the less intrusive solutions considered, and the sign at its entrance, which covers all of its cameras. |
| `bf.property.camera.log` | The journal: each opening of the stream from Symbifox and each extraction of footage recorded: who, when, why (incident, police request, access request, maintenance check, other), which footage, to whom it was handed. Append-only. |
| `bf.property.camera.request` | A request for access to footage from a person filmed: who, which cameras, which period, received on, answer due 30 days later (s. 32), the answer (given, partial, refused, no footage, withdrawn), its reasons, whether third parties were masked, and whether a recourse before the CAI is pending. |
| `bf.property.camera.open` | The wizard behind "Open the stream" and "Record an extraction": a reason first, a journal line next. |
| `bf.property.access.point` | A smart button to its cameras. |
| `bf.property.organisation` | How long the camera journal is kept (days, default 365), and a "Cameras" section in the privacy impact assessment template of `bf_property_access_privacy`: each filmed area with why it is filmed, the alternatives considered and its sign, then each camera. |

## The rules it keeps

- **Only named people open the stream.** The "Open the stream" button shows
  only to users on the camera's access list, and asks for a reason before it
  opens. Being a property manager is not enough: a manager can add themselves
  to the list, and that change is tracked in the chatter.
- **The stream address carries no secret.** Only `https` addresses are
  accepted, and `http` only for a recorder on the local network (private
  address, `.local`, `.lan`, a name without a domain). Refused: a username or
  password (`name:secret@host`); a parameter whose name usually holds a secret
  (`token`, `password`, `passcode`, `loginpas`, `apikey`, `appkey`, `sig`,
  `hmac`, `pin`, `otp`, `ticket`, `session`, `user`, `u`, `code`,
  `access_code`, `basic`…), in the query, the fragment, the query of a routed
  fragment (`#/view?key=…`) or after a `;` inside a value; a parameter whose
  value carries another address or an `@`; `;` path parameters
  (`jsessionid`); a path segment that announces a secret (`/token/…`,
  `/token=…`); a JWT anywhere. Names that merely contain such a word
  (`bypass`, `author`, `hotkey`, `deviceSid`) pass. The guard cannot recognise
  an opaque share link (`/s/AbCdEf123456`), a `name:secret` value or a
  one-letter name; the field's help forbids share links. Tailscale addresses
  (`100.64.0.0/10`, `.ts.net`), `.home` and `.localdomain` count as local. The address is readable by property managers only (including through a
  default value), and is never copied to the chatter. It is shown as plain
  text, never as a link: from Odoo, the **Open the stream** button is the only
  way to open it, so every opening carries a reason and a journal line.
- **A common area is filmed for a reason.** A camera watches an access point,
  a common area, or both; never neither, and never the door of a unit. An area
  states the real problem the cameras deal with, in a sentence (fewer than four
  words, such as "par prudence", is refused), and may state what was tried
  before. An area named after a washroom, a shower or a changing room is
  refused, whatever its type: French and English, singular or plural, with or
  without accents, split or glued, with or without invisible characters
  (`toilettes`, `WC`, `salles de bains`, `chambre de bain`, `salle d'eau`,
  `sanitaires`, `vestiaire`, `cabine d'essayage`, `washrooms`, `change room`,
  `locker room`…). An area's type is chosen, never defaulted. A camera in a
  corridor must say what it leaves out of its field, and name the doors of the
  units there ("none" is not an answer); an area that becomes a corridor is held
  to the same rule, archived cameras included. An access point with a camera
  cannot become a unit door. The area's sign counts as
  the sign of each of its cameras; an area with active cameras cannot be
  archived, and an active camera cannot sit in an archived area. An area with
  cameras, archived ones included, is archived, not deleted; the list of
  cameras in the area's form offers no delete button.
- **The journal is append-only.** The user and the time are always the
  caller's and now, whatever is sent; the building, organisation and company
  are copied from the camera when the line is written, and a camera that has a
  journal cannot move to another building. Nobody corrects or deletes a line;
  only the nightly purge removes each line once it is older than the
  organisation's period (0 = never), on its own date. A camera that has a
  journal is archived, not deleted. An archived camera cannot be opened.
- **An extraction says what and to whom**: the period of the footage and the
  recipient are required. An incident, a police request or another reason
  needs details; an access-request reason needs the request.
- **A request is answered within 30 days.** An activity is scheduled for the
  person responsible on the due date. A refusal or partial access needs
  written reasons (s. 34). The answer date lies between receipt and today, and
  an unanswered request has none. The record warns when the recorder will start
  erasing the requested footage (from the start of the period) before the
  answer is due, has already erased it, keeps it for no declared period, or
  when no camera concerned records at all. A closed request cannot be used to
  log a viewing.
- **Who reads and who answers.** The Consultation group reads the requests it
  answers and those about a camera whose footage it may watch, but only
  answers, creates or edits its own; only a manager assigns a request to
  someone else. Managers read and answer all. The journal lines of a request
  are shown to managers only.
- **The purge reads a date the server sets.** A request is closed at the
  moment it receives an answer (`closed_at`, set by the server, never taken
  from what is sent, cleared when it is reopened); the purge counts from
  there, not from the typed answer date. A request is born "received". Only a
  manager ends a recourse or corrects the receipt date, and nobody corrects it
  once the request is answered (the 30-day deadline depends on it). After a
  refusal or partial access, the record warns to keep a copy of the footage
  for 30 days and during any recourse. The "Answer" activity follows the
  person responsible and the due date.
- **What the purge keeps.** An answered request goes once it was closed longer
  ago than its organisation's period and no journal line is attached to it any
  more, whatever organisation the line belongs to. An unanswered request, or
  one with a pending recourse, is never purged and cannot be deleted, nor can
  one the journal documents; the purge context works for the scheduled job
  (superuser) only, not from an RPC client. Archived organisations are purged
  too.
- **What the journal cannot see.** Only openings of the stream from Symbifox
  are logged; viewing in the manufacturer's app or at the recorder's screen is
  not. The PIA section says so, and says that a manufacturer's face search
  must be disabled or declared to the CAI. The camera's chatter keeps the
  history of who was authorised for as long as the camera exists; it is
  declared in the register.
- **No biometrics.** No facial recognition, no matching.
- **Multi-company.** Every model is scoped to the building's company.

## Dependencies

`bf_property_access`, `mail`. With `privacy_consent`,
`bf_property_camera_privacy` is installed automatically.

## Tests

90 tests. The stream address guard (plain and LAN addresses pass; credentials,
secret-bearing parameters in the query and the fragment, other schemes,
malformed addresses refused); the address unreadable by the Consultation group
and never in the chatter; opening and logging by a named viewer only (not a
manager by rank, not a colleague); the journal's user and time not forgeable;
append-only journal; deletion of a camera with a journal refused; wizards
private to their author; multi-company; extraction and reason rules; 30-day
due date and its activity; reasoned refusal; erasure warnings; who reads
which request; the purge (old lines and answered requests removed, open
requests and their journal kept, zero means never); the PIA section naming no
one and showing no address. Then one test per abuse that was
tried: answering someone else's request, bounded answer dates,
each journal line purged on its own date, creating only for oneself, the
request form for the Consultation group, deleting an open or documented
request, the journal keeping its building, more secret shapes in addresses,
erasure counted from the start of the period, pending recourse, archived
organisations, closed requests and archived cameras, negative retention,
recording without a declared period, a default address, ending a recourse and moving the receipt date,
the purge reading the server's closing date, requests born received,
reopening, the purge context over RPC, the Consultation's own entry, keeping
footage after a refusal, the activity following the request, a line and its
request in two organisations, address guard forms and false positives, the
stream address never rendered as a link. For common areas: a camera needs a
point or an area, and never the door of a unit, from either side (the camera,
or the point changing type); the area in the same building, on both sides;
washrooms and changing rooms refused in French and English, plurals, Québec
usage, split or glued words and invisible characters, while units' corridors
and look-alike words pass; a reason of a few words refused; an area type
chosen, never defaulted; the corridor rule on the camera and on the area, with
the doors named; archived cameras counted by the area's guards; an area with
active cameras not archived, a camera not reattached to an archived area; the
"no sign" filter keeping door cameras; the area's sign covering its cameras;
an area with cameras, archived ones included, not deleted, and no delete
button in its list; the Consultation reading but not writing an area;
multi-company; an area camera logged like a door camera; the PIA naming each
area and its reason; a message that quotes a field label quotes the label
shown on screen, in English too; the area's sign column shown by default.
On screen: the access point not squeezed by a long label, the short journal
columns keeping their width, the request's actions under a title.
99 mutants of the guards and screens, all caught (one more was
equivalent and its trigger removed). The two feature releases (cameras at the
door, then common areas) each went through two independent adversarial
reviews; every finding has its test. Later wording and layout fixes were
checked by their tests.

## Licence

Business Source License 1.1, see [`LICENSE`](LICENSE). Change Date 2030-12-02,
then LGPL-3.0-or-later. Same grant as `bf_property_access`.

## Acknowledgements

Created and maintained by Les services de consultation Blue Fox, Inc. AI coding
assistants were used as productivity tools during development.
