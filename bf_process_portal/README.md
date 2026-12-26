# Process Mapping: Client Portal (`bf_process_portal`)

A process map that never leaves the workshop is just a drawing. This module puts
it in the hands of the people whose work it describes: the diagram, what each
step opens, and why the step exists.

It complements `bf_process`, which stays the source of truth. Nothing is
recomputed here.

## What the client sees

| Page | Address |
|---|---|
| Their process maps | `/my/cartographies` |
| One level, as a navigable SVG | `/my/cartographies/<id>/niveau/<level>` |
| One step: its documents and its rationale | `/my/cartographies/<id>/etape/<node>` |
| The file of a step resource | `…/etape/<node>/ressource/<res>` |
| PDF, BPMN 2.0, `.drawio` | `/my/cartographies/<id>/fichier/pdf\|bpmn\|drawio` |

On the diagram, a box with a thick border is a sub-process: clicking it opens its
level. An **amber** dot in the bottom-right corner means the step carries
documents; a **grey** dot in the bottom-left corner means it carries the rationale
of its decision. They are the same corners as on the printed map, so screen and
paper point at the same place.

## Why a server-rendered SVG rather than the OWL viewer

The viewer in `bf_process` is an **editor**. It pulls in `useService`, the view
registry and confirmation dialogs, all from the backend bundle: bringing it to
the frontend would drag that bundle, and its content security policy, onto a
public page.

More to the point, the viewer computes **no geometry**. The server already sends
it the coordinates, the same ones that go into the PDF, the `.bpmn` and the
`.drawio`. `tools/trace_svg.py` therefore ports its shape builder to Python: not
a duplicated computation, just a list walk moved to the server. In exchange the
page has **no JavaScript at all**: it prints, it fits on a phone on the shop
floor, and it survives a script blocker.

The one accepted difference is line wrapping. The browser measured text on a
canvas; here it is measured with the calibrated Lexend widths of the document
generator, the same ones the PDF uses.

## Access

The pattern is the one of the other in-house portals (`bf_meeting_portal`,
`bf_cx_portal`):

* the **list** is `auth='user'` and only searches within the commercial
  partner's scope. It is the list that mints and hands out the access token;
* the **detail** pages are `auth='public'` and go through
  `_document_check_access`, which accepts the account **or** the token.

A portal user therefore needs **no access right** on the process models: the
controller is the gate, not a record rule. That is also what lets you send a
map to someone who has no account, or put it behind a QR code.

⚠️ **Accepted consequence**: whoever holds the link holds the access. The same
is true of the other portals.

### Publishing is a decision, not a side effect

`portail_publie` ("Visible on the portal") is **off** by default. Without that
box, adding routes would expose to a client **every** map bearing their name,
working drafts included. The box is checked **on top of** the token: a token
exists as soon as someone wanted a link, sometimes for an internal review, and
it must not be enough to release a map nobody decided to publish. The team can
always preview, with the **View on portal** button on the form.

### A step resource is served by the shop-floor rule

The file behind a step resource is served by the **same rule** as the QR-code
page of `bf_process`, which lives on the model (`_piece_publique`,
`_corps_a_rendre`):

* the resource's own attachment, but only if it really belongs to the resource,
  its step or its process (or to a sibling resource of the same process);
* otherwise the file of the **published** version of the cited policy or
  procedure; a draft version does not count;
* otherwise, for a procedure kept in Odoo, its body rendered to PDF;
* otherwise 404. An external URL redirects to that address.

### What does not leave

* a step's **discussion thread** and its **validation state**: the backend
  viewer shows them as badges, the portal does not. A client has no business
  reading that a step is disputed internally;
* the **internal notes** of a knowledge-matrix item. The rationale goes out
  field by field (decision, reason, alternatives set aside, consequences),
  never the record as a whole.

## Requirements

* `bf_process` (the process maps, their generator and their exports)
* `portal`

## Tests

```
odoo -d <db> -i bf_process_portal --test-enable --test-tags /bf_process_portal --stop-after-init
```

The access tests are written **negative first**, and every refusal is exercised
**with a valid token in hand**: a refusal that only holds for want of a token
proves nothing about the separation between two clients.

## Languages

The pages and labels are written in French, the language the module was built
in; there is nothing to translate into `fr_CA`.

## History

### 18.0.1.0.2 — a resource's file is served by the shop-floor rule

Up to 18.0.1.0.1 the portal served a resource's attachment as such, with
elevated rights. A resource created before `bf_process` 18.0.5.0.5 could point
at another record's attachment (that version stopped accepting them, and its
migration only logged the existing ones), and the portal would hand that file to
whoever held the map's link, where the QR-code page answered 404. The portal now
applies the model's rule, the same as the QR-code page. A procedure without a
file now opens its rendered body instead of sending the reader back to the step
page in a loop.

### 18.0.1.0.1 — first release

## Licence

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
