# Approvals - Document versions

Lets a document version wait for an approval request, with outside guests if
needed, before it is approved or published. It is installed automatically when
Approvals (`bf_approval`) and Documents - Multi-party approval
(`bf_document_approval`) are both installed.

## What it does

**"Request approval" on a document version.** While the version is a draft or
under review, the button opens an approval request as a draft, with:

- the version's approvers, in their order, required or not as set on the
  version, and the people of the previous request on this version (outside
  guests added by hand are not lost);
- the version's file or, if the document is written in Odoo, its body as a
  PDF. The request fingerprints it when it is sent.

Add outside guests, choose how they answer, then send. Clicking the button
again reopens the same draft, with the current file. If the person asking cannot
open the version's file, the button is refused. The request belongs to the company of the
document's project.

**The version waits for the request.** While the version's latest approval
request is not approved, "Approve" and "Publish" are refused, and the message
says who is still expected or who asked for changes. Changing the version's
status directly is refused the same way. A version without an approval request
is not affected.

- A request still in progress holds the version, even if a more recent one was
  approved: wait for its answers, or cancel it.
- A request for changes holds the version until a later round answers it.
  "Request approval" after a request for changes starts that later round, with
  the same people.
- Only the person accountable for the document (its owner, failing that its
  author) and document managers hold the version with their requests. Another
  editor may ask for opinions; their request neither locks nor unlocks the
  version.

**On the same content.** An approval counts only for what was sent: the file,
the supplementary files and, for a document written in Odoo, its body. If any
of them changed since, "Approve" and "Publish" are refused: "Request approval"
again starts a request on the current content. Once published, a version that
was approved no longer changes its files, nor their content: create a new
version.

**Follow-up.** A button on the version shows where its approval stands and
opens its requests. The version's thread records when a request is sent,
approved, closed with changes requested or cancelled.

## What it does not change

- The approvers of Documents - Multi-party approval keep their own lock on
  "Approve" and "Publish": the version waits for both. Their decisions are not
  copied into the request, nor the other way round. From Documents -
  Multi-party approval 18.0.1.3.0, a direct change of status is refused by both
  locks.
- Supplementary files are part of what is approved, but approvers receive only
  the main file (or the body).

## Requirements

- `bf_approval` and `bf_document_approval` (18.0.1.3.0 or later recommended).

## License

Business Source License 1.1, see `LICENSE`. You may run it for your own
internal business operations; providing it to third parties as a hosted,
managed or resold service requires a written agreement. This version converts
to LGPL-3.0-or-later on 2030-12-10.
