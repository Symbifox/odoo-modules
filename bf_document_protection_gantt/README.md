# BF Document Protection - Timelines

`bf_gantt` draws its timeline PDF itself, with reportlab, outside the report
engine that `bf_document_protection` protects: before this bridge, the
timeline of a protected mandate left in clear. This bridge between
`bf_document_protection` and `bf_gantt` applies the same rule to it.

## What it does

- **A document type « Timeline »** (Project > Configuration > Document
  types): password, watermark, printing and copying allowed, no modifying,
  the profile of the default type. A type marked *Timelines* decides; only
  one active type can be marked. Without one, the default type does. An
  archived type is never used. The mandate can give the type its own
  password.
- **Which timelines.** The timeline of a protected project, and a
  standalone plan (`bf.gantt.plan`) whose *Referenced project* is a
  protected mandate. A plan without project, or of an open mandate, prints
  as before.
- **Every way out.** All the outputs of `bf_gantt` go through
  `bf.gantt.export._rendre`: the download button of the view, « attach to
  the record » (the attachment and the message hold the locked PDF), and the
  portal (`/mon/echeancier/<kind>/<id>/pdf`, token and publication). The
  PDF leaves locked.
- **E-mails sent from a standalone plan** of a protected mandate protect
  their PDF attachments like those of a project or a task
  (`bf_document_protection`, « E-mail attachment » type). The e-mails of a
  project are already covered.
- **Never in clear by mistake.** When the protection cannot be applied, or
  no type is left, the PDF is not produced (the portal sends the visitor
  back to `/my`, as for any other failure). A payload that does not say
  which project or plan it comes from is refused as soon as one mandate of
  the database is protected.

## Not covered

- **PNG, SVG, Excel and MS Project** files carry the same timeline but are
  not PDFs: they leave as before, from the same button and from the portal.
  The portal page itself shows the timeline (SVG drawing) in HTML, as
  before.
- **A delivered document** (`bf_federation_document`) produced from a plan
  sends its own attachments as they are: not covered.
- **The portal chatter** of a plan (`portal.mixin`): a PDF posted as a
  public comment is shown to whoever holds the link, as it is (PDFs already
  in a chatter are a later lot of `bf_document_protection`).
- PDFs attached **before** the protection was turned on stay in clear among
  the record's attachments; e-mailed from a project or a plan, they are
  locked on the way out.
- The watermark rebuilds the PDF (as for reports, see
  `bf_document_protection`).

## For developers

- `bf.gantt.export._bf_doc_timeline_plan(payload)`: the plan of the
  *Timeline* type for a payload (its `source`), or `None`; raises when no
  type is left, or when the source is missing while a mandate is protected.
- `bf.gantt.export._bf_doc_source(payload)`: the project or plan a payload
  was read from (as superuser), or `None`.
