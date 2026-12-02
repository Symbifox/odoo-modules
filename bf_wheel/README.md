# Prize Wheel (`bf_wheel`)

A wheel you project in front of a room, spin, and watch stop on a name. The
attendance draw of a workshop, the pick of the next topic, the forfeit of a
training session.

## What the module holds

| | |
|---|---|
| **The wheel** | Named segments, each with an integer weight and a colour. |
| **The screen** | Full frame, charcoal background, fixed needle on top, the wheel turning under it. |
| **The registry** | One row per spin: date, who spun, winner, candidates, total weight. |
| **The person drawn** | Optionally their name and one contact detail, erased after a retention delay. |
| **The attendance QR code** | The wheel draws among the people who scanned the QR code it projects. |

## The server draws, the animation catches up

The animation picks nothing: it joins a result already taken. The server draws,
writes the spin to its registry, then returns to the screen **the winning rank
and the exact list it drew from**. The screen redraws that list before turning.

That is what separates a draw from an animation. A wheel that picks in the
browser cannot be verified, can be replayed until it gives the wanted result,
and cannot carry a prize.

The list travels with the result for a precise reason: between the moment the
screen opened and the click, a candidate may have arrived or left. The wheel
you watch must be the one the result came out of.

## The weight

Each segment carries an integer weight, at least 1. A weight of 3 takes three
times more room on the wheel and comes up three times more often: **the slice
drawn and the odds drawn are the same number.** The draw runs on an integer
within the total weight, then walks the list: no floats, so no rounding that
would lend a hair of extra luck to the last segment.

## The colours

Twelve hues, and each label is written in whichever ink contrasts most with it
(white or charcoal `#2d3031`). All twelve reach the WCAG minimum of 4.5:1: four
hues picked by eye fell at 3.5:1 and were moved.

The palette and the calculation live in **`bf_live_base`**, the family's base
module: three modules use them now, and wanting a word cloud in a live session
should not force a wheel upon you.

The ink **leaves the server with each candidate**. The choice is not made by a
luminance threshold: both contrasts are compared and the better one kept. The
threshold everyone quotes (0.5, or 0.179 against pure black) assumes a black
ink; with the house charcoal the break-even point is 0.238, and a blue segment
would receive white, which reads on it at 2.6:1.

## The registry, and what leaves it

A registry row is never rewritten and never deleted by hand. Only the contact
details of the person drawn are added, once, and correcting them takes a
manager.

⚠️ **Deleting the wheel takes its registry with it.** The cascade happens in the
database, and PostgreSQL does not go through the model's guard. It is the only
path that empties the registry, and it is deliberate.

The name and contact detail of a person drawn are personal information. The
wheel carries a retention delay (90 days by default); past that delay, a
scheduled job erases the name, the contact detail **and the list of candidates**,
and marks the row as pruned. The winner, the date and the counts stay: that is
the proof of the draw. At zero, nothing is erased automatically, and the screen
says so.

On an attendance wheel, the winner **is** the name of a person in the room: at
the end of the delay it gives way to its rank (« Présence n° 3 »). On a segment
wheel the winner is a segment and stays.

## The attendance QR code (18.0.1.3.0)

A wheel whose filling is **« Les personnes présentes, par code QR »** (the people
present, by QR code) projects a QR code next to itself. Each person in the room
scans it with their phone and joins the wheel. The screen counts the sign-ins as
they arrive, without being reloaded.

- **A person signed in** to their account (employee or portal) is recognised:
  they confirm with one button and join under their account's name.
- **A person without an account** signs in for this draw only, and no account is
  created. The wheel sets what it asks for: **first and last name** (the
  default) or **a nickname**.

🔴 **Opening the page signs nobody in.** Signing in is a `POST` protected by the
CSRF token, never the `GET` of the QR code: otherwise an image hidden in an email
would sign in whoever opens it.

Before anything is sent, the page says that the name will be shown on the wheel
in front of the room, how long it is kept, and that the facilitator corrects or
removes it. A signed-in person joins under their account's name even on a
nickname wheel, and the page shows them that name before the button.

**One device, one sign-in; one account, one sign-in.** A random cookie marks the
device and the database keeps only its hash. 🔴 The cookie is valid for the
whole site (`Path=/`): the page is also served under a language prefix
(`/en/roue/...`), where a cookie bound to `/roue` is not sent, so every visit
would have set a new one. Both guards are database uniqueness constraints, not
only a read in the route, because two quick taps send two simultaneous requests.
If two requests still cross, the second hits the constraint and goes back to the
page, which says « Votre présence est notée ». A browser that refuses cookies
cannot sign in, and the page tells it why. A guest who later signs in to their
account on the same phone confirms under that account: their slice changes name,
it does not double.

**The facilitator removes and restores.** The wheel's *Présences* tab lists every
sign-in. *Retirer* takes an absent person off the wheel, and the device that
signed them in cannot do it again. Nobody adds or renames a sign-in by hand: the
QR page is the only way in. *Retirer la sélection*, above the list, removes a
burst of unwanted sign-ins in one go without emptying the list.

**A cap.** The wheel refuses sign-ins past a number of people **in play** (1,000
by default, zero for none): a script or a repeated private window does not fill
the wheel, and a burst removed in bulk frees the room again.

**Open, close, empty.** *Ouvrir les inscriptions* creates **a new token every
time**, so a wheel reused next year does not accept last year's photo of the
code. The cost is that a code printed or a link pasted in a chat returns 404
after *Close* then *Open*: people scan again. *Fermer* takes the code off the
screen and leaves the list alone. *Vider la liste des présences* erases it and
changes the token as well. *Remettre tout en jeu* puts the people already drawn
back on the wheel.

No context key changes the draw: removed sign-ins never enter it, even through a
call that asks for archived records.

The attendance list is personal information: it leaves at the same retention
delay as the contact details of the person drawn.

⚠️ With Website installed, the QR code's address is the one of the wheel
company's **website**, not `web.base.url` (Website's rule for any record that
carries a company).

## Access

| Group | What it can do |
|---|---|
| *Prize Wheel / User* | See the wheels, spin them, read the registry, note a person drawn, remove or restore a sign-in. Implied for every internal user. |
| *Prize Wheel / Manager* | Create and edit wheels, open and close sign-ins, empty the attendance list, correct a contact detail already noted. |

Spinning is not writing: the registry is written in `sudo`, outside the caller's
context, after the read right and the group have been checked.

## Fillings

On its own the wheel draws among its own segments, or among **the people present
by QR code**. `bf_wheel_survey`, which installs itself alongside Surveys, adds
**the attendees of a live session** and **the answers to a question**.
`bf_wheel_membership_assembly`, which installs itself alongside members'
assemblies (`bf_membership_assembly`), also notes **a signed-in member's
attendance** on an assembly's voter list.

## Known limits

- The projected screen is meant for one wheel at a time, full frame; it is not
  a dashboard widget.
- A browser tour (`start_tour`) is skipped wherever the Odoo image carries
  neither `websocket-client` nor Chrome, which is most images: the screen is
  therefore covered by an external browser walk-through rather than by a tour
  (43 checks, among them that the projected QR code decodes and leads to the
  page, and that a long name does not overflow the wheel).
- The QR page has no limit per IP address: the cap and the bulk removal are
  what a room needs.

## License

BUSL-1.1, Change Date **2030-12-02**, Change Licence LGPL-3.0-or-later. Internal
use stays free; reselling or hosting it for a third party needs a written
agreement. See `LICENSE`.
