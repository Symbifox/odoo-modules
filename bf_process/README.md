# Process mapping (`bf_process`)

An Odoo 18 module for AS-IS process maps that stay alive. The semantic model —
pools, lanes, nodes, flows — lives in Odoo records. The `.bpmn` file, the
`.drawio` file, the PDF and the on-screen trace are renderings of it, not the
thing itself. All four come out of one layout pass, so they cannot drift apart.

That is the whole point. A process map drawn in a diagramming tool is a
picture: accurate on the day it is drawn, then slowly stops being true. A map
kept as records can be worked on between sessions, argued about in a chatter
thread, versioned, validated, compared, and re-exported whenever someone needs
a file.

## Features

- **Built-in editor**: the current level renders as SVG straight from the
  records — no third-party library, so no license watermark and no outbound
  call. Full screen, zoom (buttons or Ctrl+wheel), pan by drag, SVG download,
  a level switcher, and clickable shapes: a sub-process opens the page it
  expands, any other node opens its own record with its chatter. With write
  access on an unfrozen version, five tools appear: consult, move, place, link,
  remove. See [Editing from the trace](#editing-from-the-trace)
- **The deliverable, not only the trace**: "Generate the document" assembles a
  cover (with a legend drawn by the very primitives the map uses), a table of
  contents, one page per level, appendices, a validation register and the
  unfolded map. "Render PDF" still returns the bare trace. A map that says
  neither where it comes from, nor what it assumes, nor what it does not yet
  know describes a sequence, not a performance
- **The prose lives in the records**, in `bf.process.section`: assumptions,
  open questions and findings sit on the map itself, so they freeze with its
  version and regenerating after a change to the trace is one click. One model
  with a kind rather than one model per section — they share a shape and differ
  only in how they are grouped. An empty section is refused, except in the
  validation register, whose whole purpose is to arrive blank
- **Server-side PDF**, 1:1, no browser and no typography engine — see
  [Text measurement](#text-measurement-and-the-server-side-pdf)
- **Two XML exports, because no single tool reads both**: `.drawio` (mxGraph)
  for diagrams.net, the priority target since it is free software under
  Apache-2.0; `.bpmn` 2.0 with its DI part for any editor that reads the
  standard — Lucidchart imports it too, but that is secondary
- **Validation register per activity**: the process owner and a performer sign
  off independently, plus a "disputed" flag when someone says a step does not
  happen that way. A dashboard rolls this up per process (count and
  percentage), and the trace shows a colour dot per node (green validated,
  amber partial, red disputed)
- **Versioning**: duplicate a process into its next version in one click, with
  the same node codes and BPMN identifiers carried over — the validation
  register resets, because a new version needs revalidating
- **Freeze on validation**: a validated version becomes read-only (content,
  not metadata); reopen it explicitly if the validation was premature, and the
  chatter records who did
- **Version comparison**: a wizard lists what was added, removed, renamed, or
  moved between lane, kind, or annotation tone between two versions — matched
  by the stable per-process node codes, not by guesswork
- **Target process and the gap to it**: a map is either the current state or a
  wanted one. A wanted process is a *branch* off a current-state version rather
  than the next version of it, so the current state can be re-surveyed without
  detaching the target. The gap is seeded from the same diff the comparison
  wizard uses, then each gap record carries what no calculation can infer:
  intention, expected gain, effort, owner, state, and the task that does the
  work. Re-seeding reconciles on a stable key, so nothing written by hand is
  ever overwritten. See [Target process and gaps](#target-process-and-gaps)
- **Merging re-import**: a file retouched in a third-party BPMN editor comes
  back **into the map it came from**, instead of landing beside it as a copy.
  Levels and nodes are matched by their BPMN identifier — never by name — so a
  rename reads as a rename, and each step keeps its discussion thread,
  attachments and validation state. Every difference is arbitrated one by one,
  and removals default to *ignore*: an editor that only re-exports the open
  diagram produces a file in which every other page appears to be missing. See
  [Merging re-import](#merging-re-import)
- **BPMN 2.0 import**: reads a `.bpmn` file back into records. Round-tripping
  this module's own export reproduces the same nodes, flows and messages
  (covered by a test); a file from another editor also imports, with its grid
  position reconstructed from the layout, so review it before validating
- **Nodes on `mail.thread` + `mail.activity.mixin`**: each step carries its own
  attachments (shop photos, templates, screenshots), discussion thread and
  activities — a reader can comment without write access to the model

## Dependencies

- `mail`, `project`, `contacts`
- `reportlab` for the PDF backend — already required by Odoo itself, so
  nothing to add to the image
- Lexend (SIL OFL 1.1) is bundled in `static/fonts/`, with its licence. A trace
  that changes font changes its text widths, and the text widths are precisely
  what is frozen in `generateur/lexend_metriques.py`

## How a level is stored

A process (`bf.process`) has levels (`bf.process.diagram`); each level is a
self-contained page with its own layout — lanes, external (black-box) pools,
nodes, sequence flows, message flows. A sub-process node can open a child
level; a shared sub-process can be opened from **more than one** caller, so
the relation runs from the node (`child_diagram_id`) to the page it opens, not
the other way round.

Two things worth knowing about what is stored:

- **Text metrics** — an annotation's height and an external pool's header
  height depend on how wide the text is. Both are computed server-side from a
  calibrated width table (see below). A value carried on the record
  (`node.height`, `diagram.ext_header`) is an **override** and wins: a human
  adjustment survives recomputation, and every map loaded before this became
  computable still exports byte for byte as it did.
- **Emission order** — `sequence` on nodes, lanes, pools, flows and messages
  **is** the order elements are written into the `.bpmn` / `.drawio` file.
  Changing it changes the file produced. The editor keeps it dense (10, 20,
  30…) after every create and delete.

BPMN identifiers (`bpmn_id`) never regenerate, and are unique **per process**,
not globally — a BPMN id only has to be unique within its own file, and a file
is one process.

## The renderers share one geometry

`generateur/geometrie.py` computes lane/pool/node positions once;
`generateur/bpmn.py`, `generateur/mxgraph.py` and `generateur/pdf.py` all
consume it, and the trace's `rendu()` method (`models/serialisation.py`) walks
the same functions. All four outputs — `.bpmn`, `.drawio`, the PDF, and the
on-screen trace — draw from a single layout pass, so there is nothing to keep
in sync by hand.

`tests/test_aller_retour.py` locks this down where it counts: loading a map
into records, exporting it, and re-importing that export reproduces the same
nodes, flows and messages. Off-server checks additionally superimpose the PDF
on the reference rendering and diff the exports against known-good fixtures.

## Text measurement and the server-side PDF

Two heights depend on how wide text renders: an annotation's (how many lines
its text wraps to) and an external pool's header (its longest participant
name). The reference engine measures them with the font. The Odoo image has no
typography engine, so this module carries the measurements instead.

`generateur/lexend_metriques.py` is a **generated** file: for every character
Lexend carries, the glyph advance as the reference engine reports it, at its
exact value. `generateur/mesure.py` reproduces the same sum on the same
numbers — `text_length(s, size) == Σ advances × size` — so it is not an
approximation of the measurement, it *is* the measurement. Regenerate the table
with `tools/etalonner_lexend.py`, which runs **outside the server**, and
re-run the calibration check.

Characters Lexend does not carry but the reference engine resolves through its
own fallback chain — the narrow no-break space that French typography scatters
everywhere, first among them — are recorded in a separate `SUB_*` table,
dated and versioned, because those widths belong to the engine and not to the
font. Anything outside both tables raises `MesureImpossible`, naming the
character. Guessing a width would let the map drift silently.

The measurement knows those fallback characters; `reportlab` does not. It
draws with Lexend alone and leaves an empty box, at the right size and in the
right place, wherever a glyph is missing, so no layout check sees it. Text the
module writes itself therefore stays inside Lexend: a gap label says a change
as « A vers B », never with an arrow (Lexend has no U+2192), and an annotation's
tone change is spelled out in words rather than by its key.

`generateur/pdf.py` then draws with `reportlab`, at 1:1 — the page is cut to
the map, so the PDF's coordinates are literally the records' coordinates. A
page only scales down if it would exceed the maximum size a PDF page can have,
and then the factor is written in the footer rather than silently applied.

Text is held back and painted after every fill, exactly as the reference engine
does. That is not housekeeping: an annotation background drawn after a label
covers it, and a coordinate-level comparison cannot see it — the word is in the
file, in the right place, just hidden.

`generateur/document.py` reuses that same drawing for the deliverable, and
changes one thing: **its pages are a fixed size**. A document has a table of
contents, therefore page numbers, therefore pages that look alike — so each
level is scaled to fit the sheet. The unfolded map keeps a page cut to its
content, because it is read on screen rather than printed. The prose of the
appendices is laid out with `reportlab`'s flowables; `generateur/texte.py`
converts the HTML the fields hold into them, and a tag it does not know keeps
its **content** — losing a sentence in silence would be the worst thing a
deliverable could do.

## Editing from the trace

Five tools, shown only when the version is not frozen and the user can write:
consult, move, place, link, remove. Every operation is a server call that
returns the whole refreshed trace; the component replaces what it was showing
rather than replaying the move locally.

The model stores no pixels. A node knows its column (progress) and its row
(offset inside its lane); its position in points is computed. So a drag arrives
as a centre in trace coordinates and the server inverts it against the layout
the client is looking at — recomputed from the records, before anything is
written — then snaps to the grid step (`diagram.pas_grille`, 0.05 by default,
the step the generator's own maps use). Without that rounding, every drag would
leave a dirty float in `col` and the exports would drift away from the
reference PDF.

Dropping a node into another lane's band reassigns it, and its row is
recomputed for that lane.

⚠️ One consequence of the geometry, worth knowing before being surprised by it:
a lane's height is its content's, and its topmost node always sits against its
top padding. Moving the topmost node of a lane downwards therefore does not
lower it — the others rise instead. That is the reference generator's geometry,
and the editor shows it as it is rather than papering over it.

## Freeze

A `bf.process` in `state == 'valide'` refuses writes to its content (levels,
lanes, pools, nodes, flows, messages) — see `models/gel.py`. Metadata that
does not change what was validated (state itself, the linked customer/project,
`source`, followers, activities) stays writable. `action_rouvrir()` lifts the
freeze and says so on the chatter; reopening in silence would defeat the
point of freezing at all.

## Version comparison

`bf.process.compare.wizard` indexes both versions by `(level code, node
code)` and diffs level titles, node names/kind/lane/annotation-tone, flow
gate labels, and message labels — additions and removals on every one of
those, in that order. It needs the codes to be stable across versions, which
`action_nouvelle_version()` guarantees by copying the source's node dicts
(via `to_dicts()`) straight into the new process.

## Target process and gaps

`nature` splits `bf.process` in two: `actuel` (what happens) and `cible` (what
should). A target is created by `action_dessiner_cible()` on a current-state
version, which copies the map the way `action_nouvelle_version()` does, so node
codes and BPMN ids match on both sides and the diff can say "this step was
renamed" instead of "everything vanished and everything appeared". The target
keeps `origine_id` pointing at the version it was drawn from, and that photo
does not move when the current state is re-surveyed later.

Why a branch and not the next version: a version lineage says *reality
changed*, a target says *we want it to change*. Merging the two would leave a
re-surveyed current state with nothing coherent to compare against, and the map
would stop being the reference for what happens today, which is its whole
purpose. The unique constraint is therefore `(name, nature, version)`: both
branches carry the same process name and each runs its own version series.

`action_semer_ecarts()` runs `calculer_ecarts()` (the same function the
comparison wizard uses, so the two can never diverge) and reconciles the result
against existing `bf.process.ecart` records by their stable `cle`:

- a key already present has its mechanical half refreshed, and only that half;
- a new key creates a record with `source = seme`;
- a key that disappeared is deleted **only if nobody wrote on it**; otherwise it
  stays, flagged `caduc`, so a gap someone reasoned about never leaves in
  silence;
- records with `source = manuel` are never touched.

Gaps deliberately do **not** freeze with a validated version, and that is the
module's only exception to the freeze. The map is the dated artefact; the
transformation plan is what lives on after it.

Two renderings come out of this. `action_telecharger_pdf_delta()` prints both
maps in one file: the current state tinted with what disappears and what
changes, the target with what appears and what changes. Two tinted maps rather
than one merged map is a geometry decision, not a stylistic one — a removed step
has no cell in the target's grid, and inventing one would collide with cells the
model placed. The same tints reach the built-in editor through `rendu()`, on the
shape's fill and border, because a node's four corners already carry validation,
thread, resources and traceability. A target's deliverable also gains a
**Transformation plan** table listing every gap that is neither set aside nor
stale, with its intention, gain, effort, owner and state.

On a current-state map the tints appear only when there is exactly one target:
picking one of several plans in silence would have the reader looking at a plan
that is not the one on screen.

## BPMN import

The wizard reads `<bpmndi:BPMNShape>`/`<BPMNEdge>` bounds and reconstructs the
grid: column from x-position divided by the column width, row from y-position
within its lane or pool.

When the level is already known — which is the case for every merge — the
column width comes from the stored record, and the reconstruction is exact.
When it is not, it is deduced from the smallest observed horizontal gap, and
that deduction is only as good as the layout's regularity: an annotation
parked at 2.2 columns makes the shortest gap shorter than a full column, and
everything reads shifted. Harmless for a fresh map, which is at least
consistent with itself; fatal for a merge, which would report every node as
moved. That is why the merge always hands the reader the grid it already
knows. A hand-drawn or third-party file with irregular spacing still imports,
but the grid it lands on is a best guess: **review before validating**.

Two details the format forces. A lane only lists flow nodes in its
`flowNodeRef`s, so an annotation belongs to no lane as far as the file is
concerned — the reader assigns it the lane whose band contains it, the same
way the editor does for a node dropped with the mouse. And a node that
declares no lane is written into the first one by the exporter, exactly as the
geometry engine already places it, so an empty `lane_id` and "the first lane"
mean the same drawing and are treated as equal.

**What the reader sets aside, it names.** The DI part is optional in BPMN 2.0, so a
valid file can carry an element the reader has no position for. An element
without a shape (node, lane or external participant), a drawn element of a
BPMN type the module does not trace (a `serviceTask`, say, or an end event
with a terminate definition), anything drawn outside the process the module
reads (inside an expanded sub-process, in another participant's process, at
collaboration level), and any sequence flow, association or message flow
with such an element at one end are set aside, each with its reason. The
import lists them on the new map's chatter; the merge lists them above its
differences and again in its write-up, and never proposes removing something
the file still carries without geometry. A lane that lost its shape keeps its
members: the file still declares them, so they do not fall into another lane.
One case is still neither read nor named: the separate drill-down page some
editors write for a collapsed sub-process (a `BPMNPlane` on the sub-process
itself). Its inner links are named, its inner steps are not.

## Merging re-import

Importing creates a new cartography. That is right the first time and wrong
every time after: a map that comes back as a copy leaves its discussions,
its validation register and its version lineage behind on a record nobody
looks at again. The merge wizard (**Merge a file**, on the process form) reads
a `.bpmn` and writes it back into the existing map.

**Matching is by identifier.** A level is recognised by the `bpmn_id` the
exporter wrote into every one of its element ids (`d3_process`, `d3_plane`,
`d3_t1`), a node by its own code within that level. Stripping that prefix with
a pattern that assumes "d followed by a number" was good enough while the only
job was creating fresh maps; recognising a stored level needs the exact prefix,
and the file carries it.

**Coordinates are relative, and are re-anchored.** The geometry engine pins the
pool's left edge to the leftmost node and each lane's height to its own
contents, so a whole level shifted three columns draws identically to the same
level flush at zero — an absolute position means nothing outside its page. The
reader therefore returns a canonical form, and the merge carries it onto the
target's frame using **the offset that leaves the largest number of nodes
where they are**. Anchoring on the minimum instead would have been fine until
the leftmost node itself moved, at which point the whole page would slide.

**Arbitration, difference by difference.** The wizard lists what it found —
added, removed, renamed, retyped, moved, resized, re-laned — each with an
Apply/Ignore decision, and applies only what was kept. Removals arrive at
*Ignore*, and the summary says loudly when the file holds fewer pages than the
map. A hash of the target taken at analysis time is re-checked before writing,
so a set of differences computed against a state that no longer exists is
refused rather than applied blind.

**What BPMN cannot carry is preserved, not re-derived.** The format has no
place for an annotation's tone, nor for the link between a sub-process and the
page it expands. Existing links are therefore left alone — re-deriving them by
title is exactly what a rename in a third-party editor would silently break —
and any sub-process left without a page is named in the summary.

If no level in the file matches the target, the merge refuses outright and
points at the import wizard: that is a different map, or an editor that
renamed the identifiers, and merging would delete everything to re-add it.

## Languages (18.0.5.1.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. Two languages matter. What ends up in the client's documents is written in the client's language (the company's when the map has no client), never in the language of whoever prints it: the deliverable PDF, the trace, the delta view, the workshop print, the seeded gap labels, the default names of new nodes, and the source and title of an imported map. The description of a task raised from a gap follows its assignee. Everything else follows the session: wizard results, read and merge refusals (also over XML-RPC), the editor palette and the display name. The public page of a step follows the visitor's language. Chatter notes keep their bold instead of showing escaped tags.

## Security

Two groups, `bf_process.group_bf_process_user` (read, and can discuss on
nodes) and `bf_process.group_bf_process_manager` (full CRUD, BPMN import and
merge). 14 access rules across 7 models plus the transient wizards; the merge
wizard and its arbitration lines are manager-only, since merging is writing.

Editing from the trace needs write access on `bf.process.node`, so a reader
sees no tools at all. Each write method checks the freeze *and* the access
right before touching anything, and `rendu()` reports both to the client so a
handle is never offered on something that would refuse it. The merge checks
the freeze and write access on **all six** models it may touch before it
starts, rather than discovering halfway through that it cannot finish.

## Testing

```bash
odoo -d <db> -u bf_process --test-enable --test-tags bf_process --stop-after-init
```

`tests/test_aller_retour.py` covers load → `to_dicts()` round-trip, both
exporters' output shape, stable BPMN ids across a rename, the annotation
constraint (must be `assoc`-linked to a note), a shared sub-process resolving
to more than one caller, and text measurement: an annotation loaded without a
height gets measured, a longer one gets taller, a carried height still wins,
and a character outside the table is refused by name.
`tests/test_delta.py` covers the target branch (its own version series, the
same name and number allowed on both sides, and the refusals for a target
without an origin, a current state with one, and a target of a target), the
seeding (what it finds, refreshes, deletes and keeps as stale, and that a
hand-written gap survives every pass), the tints on both sides including the
two-target ambiguity, the delta PDF, the transformation plan reaching the
deliverable, and every one of the nine gap kinds producing a label whose
characters all exist in both embedded fonts.
`tests/test_edition.py` covers the pixels→grid inversion (one column width
advances exactly one column), the snap, the lane change, dense sequences after
create and delete, links and their refusals, and the freeze closing the editor
before a handle is ever offered. `tests/test_pdf.py` covers the PDF being
produced, one page per level, the page cut to the map, Lexend embedded, and the
attachment created. `tests/test_quick_wins.py` covers the
validation register and its roll-up, the freeze (write/create/unlink all
refused, then lifted), a new version's node codes and re-exported `.bpmn`
matching the source, the validation register resetting on a new version,
version numbering skipping an already-taken number, comparison detecting a
rename and a removal, comparison reporting zero diffs between identical
copies, and — the property that actually matters — importing this module's
own BPMN export reproduces the same node count, kinds, names, flows, messages
and lane names as the source.

`tests/test_fusion.py` covers the merging re-import. Its hinge is
`test_lecture_rend_les_memes_coordonnees`, which ties the coordinate inversion
to the geometry engine: the engine pins the pool's left edge with a factor of
its own, and if that factor ever changes this is the test that must fall — not
a merge in production. Around it: lane and external-pool codes surviving the
round trip, size overrides surviving it, an annotation recovering its lane, a
merge of a map with its own export reporting nothing at all, a rename applied
without the node losing its identity (its thread and validation state are
asserted intact), removals defaulting to ignore and applying when chosen, a
node added by the file landing in the right lane, the anchor holding when the
leftmost node moves *and* when a lone node runs far right, a sub-process
keeping its child page through a rename, a partial file warning instead of
emptying the map, what the reader sets aside (a node added without its
shape and the link to it, a drawn element of an unsupported type, a known
node, lane or participant that lost its shape: each named, none proposed for
removal, the import no longer crashing on them, while a complete file reports
nothing), and the four refusals — foreign file, frozen version, map
changed since analysis, and a hostile node name never becoming a tag.

Four of those tests exist because the wider pass described below ran the merge
against a real fifteen-level map and found 255 differences on a map where
nothing had moved. None of the four was visible on a tidy six-node fixture: a
clean fixture does not produce the cases a real map produces — a title that
itself contains an em dash, a node in no lane, a size override that happens to
equal the natural size, an annotation outside every `flowNodeRef`.

A separate, non-unittest QA harness — maintained outside this repository, since
it needs a live instance and a reference rendering engine — runs a wider pass:
static checks on the manifest/XML/ACL/RPC surface/licence/icon, including that
every write-from-the-trace method goes through the freeze guard, plus live
checks against a running instance: constraints actually posted in PostgreSQL,
views that compile server-side, a loaded reference map's structure, both
exports' SHA-256 matching a known-good reference, the PDF, the editor exercised
on the real map and rolled back, a merge of that same map with its own export
reporting no difference and a forced difference then applying, and the backend
asset bundle building with the editor in it.

Two of its checks need the reference engine, which is why they cannot live in
this repository at all:

- **The width table** — every character of the frozen table, at several sizes,
  against the font itself; the substitutes; a corpus of real strings; the line
  wrapping; both derived heights; and the refusal.
- **The PDF overlay** — takes the maps **as they are in the database**, renders each
  level twice (this module, then the reference engine) and overlays them:
  page size, every stroke and curve at its coordinates, every word and its box,
  and the two pages rendered to image and compared tile by tile. The image pass
  is what catches what coordinates cannot: stacking order, fills, stroke
  widths, dash patterns.

## Notes

- No third-party diagramming library. `bpmn-js` was evaluated and not adopted:
  its enhanced-MIT license requires a visible, unmasked bpmn.io watermark even
  in commercial/internal use, which is a licensing decision to make
  deliberately, separately from "can we edit the map". The editor here is a few
  hundred lines of SVG and five server methods.
- Text measurement covers the characters Lexend carries, plus a recorded
  fallback set. A character outside both — an emoji, say — makes the
  measurement refuse rather than guess.
- The trace viewer reads the `--brand-dark` and `--brand-primary` CSS custom
  properties for its text, selection and highlight colours, so it follows the
  company's branding when a theme sets them. Without them it falls back to the
  default palette.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.process.compare.wizard`
- `bf.process.import.wizard`
- `bf.process.merge.line`
- `bf.process.merge.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
