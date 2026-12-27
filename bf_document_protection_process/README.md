# BF Document Protection - Process maps

`bf_process` draws its PDFs itself, with reportlab, outside the report engine
that `bf_document_protection` protects: before this bridge, a process map of
a protected mandate left in clear. This bridge between
`bf_document_protection` and `bf_process` applies the same rule to them.
`bf_document_protection_process_portal` does the same for the client portal
of `bf_process_portal`.

## What it does

- **A document type « Process map »** (Project > Configuration > Document
  types): password, watermark, printing and copying allowed, no modifying,
  the profile of the default type: a map is a deliverable, printed like a
  report. A type marked *Process maps* decides; only one active type can be
  marked. Without one, the default type does. An archived type is never
  used. The mandate can give the type its own password.
- **Which maps.** A map whose project is a protected mandate. A target
  process also carries the current state it is drawn from (the delta view
  draws it, the deliverable's plan describes it): when the two do not belong
  to the same protected mandate, or one of them belongs to none while the
  other is protected, nothing is produced (one PDF, one mandate). A map
  without project, or of an open mandate, prints as before.
- **Every way out of a PDF the module draws:**
  - the download buttons (the map, one level, the workshop print, the delta
    view, the deliverable): they all go through `bf.process._telecharger`,
    which writes the file as an attachment of the map; the attachment holds
    the locked PDF;
  - `exporter_pdf` and `exporter_document_pdf` (RPC, and the « PDF » button
    of the client portal of `bf_process_portal`). `exporter_pdf` accepts
    levels from its caller: refused as soon as a mandate of the database
    (archived or not) is protected (another map's levels would leave under this map's mandate).
- **The files of the steps on the workshop QR pages**
  (`/carte/etape/<step>/ressource/<resource>`, no account, the step's token):
  a PDF attached to a step of a protected mandate's map, or the published
  file of the procedure a step cites, leaves locked by the same type. The
  people in the workshop then need the mandate's password to open it. A
  procedure filed under an open project, or under none, leaves locked under
  the map's mandate. A procedure of another protected mandate is not
  served, nor is a protected mandate's procedure cited by an open map or a
  map without project. A file
  that is not a PDF, or a PDF already locked, or signed over the whole file,
  leaves as it is (no note: a QR code is scanned many times). A PDF that
  cannot be read or locked is not served (403, the reason in plain text).
  A PDF is recognised by its header too: one filed as `notes.txt` or
  `procedure.docx` still opens in a reader, so it leaves locked.
- **E-mails sent from a process map, or from one of its steps,** of a
  protected mandate protect their PDF attachments like those of a project or
  a task
  (`bf_document_protection`, « E-mail attachment » type, its notes). A map
  is the client's own: no supplier receives it.
- **Never in clear by mistake.** When the protection cannot be applied, no
  type is left, or the mandates mix, the button, the export or the route
  stops with a message, and no attachment is written.

## Not covered

- **BPMN and diagrams.net files** (`.bpmn`, `.drawio`) carry the same map
  but are not PDFs: they leave as before, from the same buttons and from the
  portal.
- **Federation** (`bf_federation_process`) sends the map to a peer as data,
  and `bf_process_genfox` sends it to a language model: not PDFs, unchanged.
- **PDFs downloaded before the protection was turned on** stay in clear
  among the attachments of the map. Sent by e-mail from the map, they are
  locked on the way out (above); copied to Nextcloud from the map, they are
  locked only where the Nextcloud bridges of `bf_document_protection`
  (`bf_document_protection_nextcloud`, `bf_document_protection_export_nextcloud`)
  are installed.
- **The pages themselves**: the client portal and the QR pages show the map
  (SVG drawing) and the step's instructions in HTML, as before; only the
  files are locked.
- **A delivered document** (`bf_federation_document`) sends the bytes of its
  own attachments to a federated peer, whatever record it was produced
  from: not covered (no project on it). None was produced from a map or a
  timeline on the day this bridge was written.
- **The portal chatter** of a map or of a step: both carry `portal.mixin`
  (a step, its QR token). A PDF posted as a public comment is shown by
  Odoo's portal chatter to whoever holds the token, as it is (PDFs already
  in a chatter are a later lot of `bf_document_protection`).
- **A resource of kind « address »** redirects to its URL: when that URL is
  a PDF of the map (`/web/content/…?access_token=…`), the QR page and the
  client portal hand it out as it is. Set by an internal user.
- **The body of a procedure** served by a QR page is rendered by the report
  engine: it is protected by `bf_document_protection` only when a document
  type lists the report `project_knowledge_matrix.action_report_document_body`,
  and then by the document's own mandate; this bridge locks it under the
  map's mandate when it comes out in clear.
- The watermark rebuilds the PDF: bookmarks and the deliverable's internal
  links are lost (as for reports, see `bf_document_protection`).

## For developers

- `bf.process._bf_doc_lock_pdf(content)`: a PDF of the map, locked when its
  mandate is protected. Call it before handing out any new PDF drawn from a
  map; `_pdf_octets`, `_pdf_delta_octets` and `_document_octets` still
  return the clear PDF, for the tests and for code that builds on it.
- `bf.process._bf_doc_records()`: the map, and the current state of a
  target.
- `bf.document.protection._bf_process_plan(records)`: the plan of the
  *Process map* type (raises on a mix or when no type is left);
  `_bf_process_served(records, content, name, mimetype)`: the bytes to serve
  for a file someone attached.
- `bf.process.node.resource._bf_doc_served(content, name, mimetype)`: the
  same for a step's resource (its map, and the project of the document it
  cites).
- `controllers/portail.py`: `protect_served_file(response, res_id)` wraps
  the response of a route that served a resource's file.
