# BF Document Protection - Distributed documents portal

`bf_document_portal` serves the document of a distribution (a policy, a
procedure) to its recipient, at `/my/documents/<id>/document`, through the
client's account or the distribution's token: the PDF of its body written in
Odoo, or the file of its version. This bridge locks it when it belongs to a
protected mandate.

- **The mandate** is the distribution's project, else its document's.
- **A PDF** leaves locked by the profile of the e-mail attachments' type
  (« Pièce jointe de courriel », else the default type), like the chatter's
  files on the portal (`bf_document_protection_portal`): a document handed to
  the client, like an attachment of an e-mail.
- **A file that is not a PDF**, or a PDF signed over the whole file, leaves
  as it is. A note on the distribution names it, once per file.
- **A PDF already locked** leaves as it is.
- **Refused** (400, the reason on the page): a PDF that cannot be read or
  locked, a distribution whose project and document belong to two mandates
  (one of them protected), a protected mandate with no type left.
- **The page** of the distribution (`/my/documents/<id>`) no longer shows
  the body written in Odoo: its text would be read in clear next to the
  locked PDF. A line sends the reader to the download.
- **Internal users** (an employee recipient) get the document as stored, and
  the page with its body.

The stored file is never changed: only what leaves is locked.

## Not covered

- The file of a version through `/web/content` with a token of its own: the
  portal hands out none. It would leave as stored.
- What an e-signature module shows while a distribution is being signed:
  in clear by design, as any document to sign.
