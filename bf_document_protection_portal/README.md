# BF Document Protection - Portal

From the client portal, « View the task » (and the project) shows the
chatter's files, downloadable by the client or by anyone holding a link with
its token. Without this bridge, they left in clear (finding M6).

This bridge locks them, at the one place every file route of Odoo goes
through (`ir.binary._get_stream_from`):

- `/web/content/<id>` and `/web/image/<id>`, with or without `access_token`;
- « Download all » of the chatter (`/mail/attachment/zip`): each PDF of the
  archive (measured: Odoo refuses it to portal users, 403);
- project sharing (`/my/projects/<id>/project_sharing`), which uses the same
  routes.

## What is locked

A file attached to a **project or task of a protected mandate**, or carried
by a message of their chatter (even when the file is attached to nothing,
as the files of an e-mail imported into a task, or to another record),
served to **someone who is not an internal user** (a portal user, or an
anonymous holder of a link), whatever the storage (database, filestore,
fs_attachment's object storage) and whatever name or type the address asks
for: the stored name and type decide, and a PDF header makes a PDF:

- **a PDF** leaves locked by the profile of the **e-mail attachments' type**
  (« Pièce jointe de courriel », else the default type). Why that type: a
  file of the chatter handed to the client is, like an attachment of an
  e-mail, a document the client receives, and the e-mail protection locks the
  same files with it. One password for the client, whichever way the file
  reached them;
- **a file that is not a PDF** (image, spreadsheet, archive…), or a PDF
  signed over the whole file, leaves as it is, as for the e-mails: a note on
  the record names it, once per file (it notifies nobody);
- **a PDF already locked** leaves as it is;
- **refused** (`/web/content` answers 404; « download all » fails): a PDF
  that cannot be read or locked, a protected mandate with no type left, a
  file that belongs to two mandates, one of them protected (an open task's
  file carried by a protected task's message).

The stored file is never changed. A locked copy is never answered « not
modified » from a browser's cache (no ETag).

Internal users get the file as stored, also through an editor's public
route (Collabora, OnlyOffice): the record the editor hands over, as the
employee, says who reads. A locked copy served with `unique` keeps
`immutable` caching: after a renewed password, a client's browser may keep
the copy under the old one until its cache is emptied. Files of quotes, invoices, purchase
orders… are not touched, as for the e-mails.

## Not covered

- The PDF report of a task (`/my/tasks/<id>?report_type=pdf`): a report,
  protected by `bf_document_protection` when a type lists it.
- The documents of `bf_document_portal`: see
  `bf_document_protection_document_portal`.
- Process maps and Gantt charts: `bf_document_protection_process` and
  `bf_document_protection_gantt`.
