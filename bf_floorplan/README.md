# Floor Plans (`bf_floorplan`)

The plan of an office floor stops being an image filed away somewhere and
becomes a reference: every room, every desk and every device placed on it is
an Odoo record, with its own form, its own discussion thread and its photos.
The architect's drawing stays what it is, a background image. What lives on
top of it is data.

Odoo 18.0 Community. Licensed under **BUSL-1.1** (see `LICENSE`): free for
your own internal use, reverting to LGPL-3 four years after each release.

## What it does

* **One plan per floor**, in real-world centimetres, on an optional PNG or
  JPEG background. The image is stretched to the plan's size: give the plan
  the real width and depth of what the picture shows, and the grid is to
  scale.
* **Zones**: private office, meeting room, open area, technical room,
  storage, reception, kitchen, washrooms, circulation. Each has a capacity,
  and its occupancy is computed from the desks in it that have someone
  assigned.
* **Elements**: desk, table, printer, wall display, network switch, Wi-Fi
  access point, server, rack, network jack, phone, camera. An element knows
  which zone it is in without being told (the zone containing its centre, the
  smallest one if several overlap) and who sits there (`hr.employee`).
* **Retail furniture**: gondola, end cap, walk-in cooler, freezer, counter,
  checkout display, wall shelving. A store's floor plan is drawn here
  like an office's, with the same gestures. What sits **on** that furniture
  (shelves, facings, capacity) is a different geometry, an elevation rather
  than a top view, and lives in `bf_planogram`.
* Each element kind has a default size, that of the real object; three retail
  kinds are larger than a small plan (wall shelving 300 cm, walk-in cooler 240,
  counter 200). On a narrower plan the editor brings the shape down to the
  plan's dimensions and logs it on the plan; the form refuses and says the size
  came from the kind's default. A zone is always placed at 400 × 300 cm, a
  surface to be stretched afterwards.
* **Links** between elements (copper, fibre, power, other): the beginning of
  a cabling diagram, drawn on the same page as the plan.
* **A built-in editor**, in SVG, with no third-party library. Six tools:
  view, move (with a resize handle), place, rotate, link, remove. Every gesture
  is an ORM write, after which the server sends the whole plan back: the
  browser computes nothing.
* **A frozen plan** cannot be edited until it is reopened. Duplicating a plan
  carries its zones, elements and links, rebuilt on the copies.
* **Outputs**: PDF (letter landscape, with legend and a per-zone inventory),
  SVG from the screen (background embedded), and **diagrams.net** (`.drawio`)
  using the shapes of its "Floorplans" library and one layer per kind, so the
  drawing can be finished (walls, doors, windows) where that is best done.
* **Find someone or something**: a search box above the plan highlights every
  zone or element whose label, occupant, kind, zone or linked record matches.
  Escape clears the search, drops a half-done gesture, or leaves full screen.
* From an employee's form, "On the plan" jumps to their desk, highlighted; from a
  zone's form, "On the plan" highlights the room. Plan cards show a thumbnail
  of the background.
  The button is also on the public employee profile, so people without HR
  rights can find a colleague too.

## Access rights

Every internal user can read plans: a plan is first of all how you find
someone or something. The **Floor Plans / Manager** group draws. A company
rule applies on all four models.

## For bridge modules

Three hooks on `bf.floorplan.element`, meant to be overridden:

* `_cible()`: `False`, or `{"modele", "id", "nom"}`. Clicking the shape opens
  the target instead of the element.
* `_teinte()`: `""`, `"alerte"`, `"attention"` or `"ok"`. The shape's outline
  says it.
* `_infos()`: the sentences of the tooltip.

`bf_floorplan_hosting` is the worked example: endpoints and servers from the
hosting management module, placed on the plan.

## Known limits

* Walls, doors and windows are not drawn here: they come from the background,
  or get finished in diagrams.net after export. The module carries what has a
  record, not the masonry.
* The background is a raster image. Convert an architect's SVG to PNG before
  uploading it: serving a third-party SVG as-is would serve its scripts too.
* Zones and elements are rectangles, rotated by quarter turns. An L-shaped
  room is two zones.

## Changelog

* **18.0.1.2.3** — the display name of an element depends on the language:
  a report rendered in a language other than the session's no longer gets the
  value already computed.
* **18.0.1.2.2** — kind labels are read through the field's selection, so a
  French reader no longer sees "Workstation" on the plan, in the tooltip, the
  legend and the palette.
* **18.0.1.2.1** — labels are written in English in the source; `i18n/fr_CA.po`
  carries the French. The upgrade reloads the module's catalogue over the
  existing translations of every installed language: a French label edited by
  hand on one of the module's menus, views or fields is replaced. Records
  marked `noupdate`, such as the demo data, are not rewritten: on an upgraded
  database the demo zones keep their French names.
* **18.0.1.2.0** — retail furniture kinds, and sizes brought down to the plan
  with a note on the plan.
* **18.0.1.1.3** — the hover, selected and highlighted outlines in the viewer
  follow the company's brand colour (`--brand-primary`) instead of a fixed
  blue, which stays as the fallback. **18.0.1.1.1** corrected that fixed blue.
* **18.0.1.1.0** — search box with highlighting, Escape key, zone highlight
  from its form, background thumbnails on plan cards, background copied with
  the plan, the day's diagrams.net export replaces the previous one instead
  of piling up, unique names when placing shapes, readable errors on
  malformed coordinates or identifiers.
* **18.0.1.0.2** — copy of a plan tolerates archived elements; export
  available to readers; link kind validated.
* **18.0.1.0.1** — "On the plan" also on the public employee profile.
* **18.0.1.0.0** — first release.

## Language

Since 18.0.1.2.1 labels, kinds and messages are written in English in the
source, and `i18n/fr_CA.po` carries the French.

## Demo data

A 18 m × 12 m floor: seven zones, eight desks in the open space, a cabled
technical room, and a background drawn for the occasion.
