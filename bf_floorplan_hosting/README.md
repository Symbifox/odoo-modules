# Floor Plans: Hosting (`bf_floorplan_hosting`)

Bridge between "Floor Plans" and "Hosting Management". An element on the plan
can stand for a fleet endpoint (`hosting.endpoint`) or a server
(`hosting.server`).

Odoo 18.0 Community. LGPL-3. Installs itself when both modules are present.

* Clicking the shape opens the device's form rather than the element's, when
  the user is allowed to read it. Without that right, the shape still shows
  the facts (name, state, operating system) like a notice board, and the click
  opens the element.
* The plan colours what needs attention: end-of-life operating system, device
  under repair or retired, decommissioned server (red); expired warranty,
  server under maintenance (amber).
* The tooltip says who has the device, its system and its state.
* From the endpoint's or the server's form, "On the plan" jumps to its place,
  or offers to choose one if it has none yet.
* A device is placed in one spot only (unique constraint).
* Endpoint and server lists gain the filters "Not placed on a plan" and
  "On a plan", so the devices still to be placed are one click away.
* The assigned person is shown only to users allowed to read the device; the
  device's state and system are shown to everyone who can read the plan.

The plan stores no fact about the device: it reads the form, and the form
stays the truth.

The user interface is in French; the strings are translatable.

## Languages (18.0.1.1.1)

The tooltip names a device's operating system and lifecycle state, and a server's state, in the language of the user who reads the plan, as Hosting Management translates them. They were read from the raw selection, that is the source text: with Hosting Management 18.0.2.63.0, whose source is English, a user set to French would have read them in English.

## Changelog

* **18.0.1.1.2**: when another module colours the same shape (an overflowing shelf, for example), the most severe colour wins: a device in good state no longer hides another module's alert.
* **18.0.1.1.1**: the tooltip reads the operating system, the lifecycle state and the server state in the language of the user who reads the plan.
* **18.0.1.1.0** — placement filters on endpoints and servers; the assigned
  person and the copied name require read access to the device.
* **18.0.1.0.0** — first release.
