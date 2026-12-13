# BF Document Protection - Electronic signature

A document signed with `bf_sign` for a **protected mandate** leaves locked
with the mandate's password: the signed document, its certificate, and every
copy of them (completion e-mails to the signers, internal notice, copy posted
to the source record's chatter, download links of the signing page).

## How it works

The rule: **sign in clear, then lock the signed document**.
Signers read and sign the document in clear, as before. When the last one
has signed, `bf_sign` merges the signed document and its certificate, then
seals the bundle (PAdES). This bridge puts the lock **between the two**:

1. the signed bundle is encrypted with the mandate's password, with the
   restrictions of its type;
2. `bf_sign`'s seal is applied **over the encrypted file**, as an
   incremental signature. It covers every byte that leaves.

With pyHanko 0.35.1, a PDF already sealed
**cannot** be encrypted with its seal intact. Rewriting it encrypts the
signed bytes, and the seal no longer verifies. Appending an encrypted
revision keeps the signed bytes, hence the whole content, readable without
the password. Sealing the encrypted file is what holds: once the password is
typed, a PDF reader (and pyHanko) shows the seal intact, valid, over the
whole file.

The owner password of the locked file is derived from a secret of this
module (`bf_document_protection_sign.owner_secret`, drawn at installation)
and the file's identifier, never stored. Not from `database.secret`: Odoo
draws that one again when a database is duplicated or restored as a copy,
and every locked document would then fail its integrity check. Deleting
the parameter has the same effect: keep it. The server reopens its own
documents with it: the integrity check of the request (`seal_ok`,
`content_ok`) still passes once the mandate's password has been renewed.

## What is protected

As for the reports (explicit list):

- a signature request whose **source is a project or a task** of a
  protected mandate: type « Signed document » (shipped: password, printing
  and copying allowed, modifying not), else the default type;
- a request whose document is **a report a document type lists**, on a
  record of a protected mandate: that type. The report is rendered **in
  clear** as the document to sign (the socle would otherwise lock it, and
  `bf_sign` refuses an encrypted document); the request keeps which report it
  was, and its type locks the signed document;
- a request of a **distributed document** (`bf_sign_document`, added on
  2026-12-12): the type of the e-mail attachments, as on the portal of the
  distributed documents, so the client opens it with the same password. Its
  mandate is the distribution's project, else its document's; the two
  naming different mandates, one of them protected, refuses the request.

A type that only puts a watermark leaves the signed document as it is (a
signed document carries none). Requests of other records (contacts,
resolutions, secure transfers…) are not touched.

A copy of a request keeps the report it was prepared from: its document is
locked by that report's type, as the original's.

## Refused rather than sealed in clear

Sending, then each signature, is refused, with the reason, when a protected
mandate:

- has a signer who is neither an employee nor a contact of the mandate's
  client (a counterparty, a subcontractor, a signer with no contact, or a
  mandate with no client): each signer receives the document locked with
  the client's password;
- has no password for the type;
- has no document type left;
- or when the server cannot encrypt (pyHanko missing).

A request sent under a protected mandate whose source record is deleted
before the last signature is refused too: its mandate is no longer known.

If locking still fails at sealing, nothing of the sealing is kept, the last
signature is undone, and the signer is told: the request stays to sign, and
no document sealed in clear leaves.

## Not covered

- The document to sign, while it is being signed: in clear, by design.
  The signing page serves it to the signers' links only. Once signed, the
  same link serves the locked signed document.
- Requests signed before this bridge: they stay as they were.
- Secure transfer NDAs (`bf_securetransfer_sign`): out of the explicit list.
- If the module's secret is deleted, it is drawn again at the next locking:
  documents locked before fail their integrity check. Keep the parameter.
