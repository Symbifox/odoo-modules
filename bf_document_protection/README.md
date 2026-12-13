# BF Document Protection

A password, a watermark and restrictions on the PDFs of a mandate, set by
document type, so that nobody has to agree on a password and type it on each
file.

## What it does

- **One password per mandate.** A mandate is a project. Turning its document
  protection on gives it a random password if it has none (four groups of
  four characters, about 78 bits, with no 0/o or 1/l). It can be typed by
  hand instead (10 characters at least), or renewed; documents already sent
  keep the old one. Emptying it draws a new one: a protected mandate always
  has a password. Turning protection off and on again keeps the password.
- **Reading the password to give it to the client.** The form masks it, and
  a browser does not copy a masked field: *Show*, next to it, opens the
  mandate's passwords in clear (managers only). Each display leaves an
  internal note on the mandate, with who displayed them; it notifies nobody.
  Delivering it through a secure transfer is planned.
- **A different password for one document type**, when a mandate needs it
  (Project > the mandate > Document protection > Passwords by document type).
- **Document types** (Project > Configuration > Document types), each with its
  profile:
  - *Password*: the PDF opens only with the mandate's password for this type;
  - *Watermark*: every page carries "Confidential", the mandate, who printed
    it and when;
  - *Printing / Copying / Modifying allowed*. Restrictions without a password
    give a PDF that opens freely but keeps them.
- **Which reports are protected.** The reports of projects and tasks follow
  the default type ("Mandate document": password, watermark, no modifying)
  unless another type lists them. **Any other report** (quotes, meeting
  minutes, project documents…) is protected only once a document type lists
  it: purchase orders and products also carry a project, and protecting them
  by surprise would send a client's password to a supplier or lock a price
  list. A report on another record follows the mandate of its `project_id`.
- **Applied under the report engine.** Every caller of the report engine is
  covered: the print buttons, the portal, and the PDFs an e-mail template
  attaches. AES-256 (PDF 2.0) through pyHanko.
- **The PDFs an e-mail carries.** An e-mail sent from a project or a task of
  a protected mandate leaves with its PDFs protected: files attached by hand,
  PDFs already in the chatter attached again, and the links of the body that
  would hand a file of the database to the recipient: the download links Odoo
  writes for attachments too heavy to travel, and links pasted by hand that
  carry the file's access token, whatever their form. Such a link serves a
  protected copy, never the original; the copy is reused by the other
  recipients and by retries. A link without a valid token, to a file the
  e-mail does not carry, is left as it is (it serves nothing to whoever has
  no right to the file), and so are links to another server, public files
  and any link past the fiftieth of a body. They follow the type marked
  *E-mail attachments* ("E-mail attachment": the
  password, no watermark, nothing restricted), or the default type when none
  is marked. A PDF that already needs a password or a certificate to open (a
  report printed for the e-mail) leaves as it is; a PDF that opens without
  one and only carries restrictions is locked again with the mandate's
  password (its original restrictions give way to the type's). A file that
  is not a PDF (its name decides: an archive or a text file holding a PDF
  stays what it is), or a PDF whose signature covers the whole file and
  verifies (encrypting it would break the signature; one restricted by an
  owner password only included), leaves as it is; once
  the e-mail has left, one internal note per message names those attached
  files, in the author's language. It notifies nobody. The copy kept in
  the chatter stays in clear. E-mails of other records (quotes, purchase
  orders…) are not touched, even when they
  carry a project.
- **Nothing changes on install.** Protection is off on every project. A
  manager turns it on per mandate; *Settings > Project > Protect the documents
  of new projects* turns it on for the projects created afterwards.

## Who sees what

- The mandate's passwords, and whether a mandate is protected, are visible to
  **project administrators** only, and only for the projects of the companies
  open to them.
- A project user prints the mandate's documents protected with a password
  they cannot read: the password is applied as superuser, the document is
  still rendered with the user's own rights.

## Never in clear by mistake

Printing stops with an error, rather than handing out a clear PDF, when:

- pyHanko is missing, or the encryption or the watermark fails;
- a protected mandate's report on a project or task has no document type left
  (the default type archived or deleted);
- one PDF would mix a protected mandate's records with records of another
  mandate, protected or not, or with records that have none: one PDF carries
  one mandate's password and name, print one mandate at a time;
- a type asks for a password and the mandate has none.

An e-mail of a protected mandate fails, with the reason on the e-mail
(Settings > Technical > Emails) naming the file, rather than leave in clear,
when one of its PDFs cannot be read or protected, or when it carries a PDF
and no document type is left. A PDF that readers open but pyHanko refuses or
cannot copy (bytes before the header, a shifted cross-reference table or
object) is first rewritten, bookmarks and embedded files kept, then
protected. A signature counts only when it covers the whole file and
verifies: a signature that does not, or a page added after signing, is no
reason to leave a PDF in clear. At most three distinct signatures of a PDF
are checked, and each file is read once per e-mail.

A report that stores what it prints neither stores nor hands back its copy
when the PDF is protected. An archived document type is never used, whatever
context the browser sends.

## Not covered yet

- Covered by bridges since 18.0.2.3.0 (installed on their own with their
  target module): signing (`bf_document_protection_sign`), the portal
  (`bf_document_protection_portal`, `bf_document_protection_document_portal`),
  secure transfer (`bf_document_protection_securetransfer`), process maps
  (`bf_document_protection_process`, `bf_document_protection_process_portal`),
  Gantt charts (`bf_document_protection_gantt`), Nextcloud
  (`bf_document_protection_nextcloud`,
  `bf_document_protection_nextcloud_browser`) and exports
  (`bf_document_protection_export_nextcloud`).
- Files that are not PDFs, attached to an e-mail of a mandate (named in a
  note, not protected).
- `/report/html/...` renders the HTML version of a report, without password.
- Invoices carry no mandate and stay unprotected.

## Rules worth knowing

- **Restrictions are a courtesy.** Compliant readers honour them; others
  ignore them. The password is the protection; restrictions and watermark
  deter and trace.
- **Survey responses** carry no project, hence no mandate: their PDFs keep
  the password of their survey (bf_survey_export), untouched by this module.
- The watermark rebuilds the PDF page by page: it keeps the form fields, not
  the outline (bookmarks), the named destinations, the embedded files (EDI
  attachments of a purchase order), the tag tree or the metadata. Do not list
  a report that relies on them in a type with a watermark.
- **Variants are separate reports.** A quote prints through several reports
  (quotation, pro-forma…): list each one, or the others print in clear.
- **Document types are shared by every company** of the database: a type
  set by one company's administrator applies to the mandates of all.
- **Every recipient gets the protected PDF**, internal followers included:
  a project user who cannot read the password opens the clear copy in the
  chatter instead.
- Listing a report on project documents also changes their Nextcloud export
  (bf_document_export): the exported PDFs are protected, and the watermark
  names the user the export runs as.

## For developers

- `bf.document.protection.type._for_report(report)` says which type covers a report;
  `bf.document.protection._plan(records, doc_type, required)` which
  protection applies; `_protect(content, plan)` applies it to PDF bytes. The
  plan resolves the mandate as superuser: callers may pass the records of
  whoever sends.
- `models/pdf_tools.py`: `rendering_open()` renders in clear inside a `with`
  block, for server code that protects the PDF itself. It is a ContextVar, not
  a context key: nothing a browser or an RPC call sends can open it.
- `mail.mail._prepare_outgoing_list` protects the files and links of an
  e-mail of a project or a task after Odoo has prepared them;
  `_postprocess_sent_message` writes the note, once per message
  (`mail.message.bf_doc_unprotected_noted`). `pdf_tools.pdf_state(content,
  name, mimetype)` returns the state of a file and the bytes to lock.
- ⚠️ `_pre_render_qweb_pdf` and `_render_qweb_pdf_prepare_streams` still
  return clear streams to whoever calls them directly (today only accounting,
  whose invoices carry no mandate).

## Limits

- The passwords are stored in the database like any other field, readable by
  project administrators and by anyone with database access.
- The watermark uses Helvetica: characters outside Latin-1 in a mandate's
  name show as blanks.

## Requirements

- Odoo 18.0, module `project`.
- Python: `pyHanko` (AES-256 encryption) and `reportlab` (watermark).
  Without pyHanko, printing a protected document stops with an error.

## Licence

LGPL-3. See `LICENSE`.

## Changelog

- **18.0.2.3.0**: a PDF whose signature covers the whole file and verifies,
  and restricted by an owner password only, is a signed PDF: it leaves as it
  is, with a note, like an unencrypted one. It was rewritten with the
  mandate's password, and its signature broken (the signature of an
  encrypted PDF was never read). A PDF of that kind whose integrity code
  (PDF 2.0 MAC) no longer matches is refused like an unreadable one: it was
  taken for a PDF that needs a password and left in clear, while most
  readers open it without one.
- **18.0.2.2.0**: the PDFs an e-mail of a project or a task carries,
  attached or reached through a link of the body, are protected by a new
  shipped type, "E-mail attachment" (password only). Files that are not
  PDFs, and PDFs whose signature covers the whole file, leave as they are
  with a note on the record once the e-mail has left. Only the links that
  would already hand a file to the recipient (the message's own files, or a
  valid access token) are swapped for a protected copy.
- **18.0.2.1.0**: *Show* displays the mandate's passwords in clear, with an
  internal note per display (the masked field could not be read or copied).
- **18.0.2.0.0**: the protection profile model is renamed
  `bf.document.protection.type`: `bf.document.type` already belongs to
  bf_document_request, and the two modules could not be installed together.
  No migration from 18.0.1.0.0, which was never published.
- **18.0.1.0.0**: first version (PDF reports).
