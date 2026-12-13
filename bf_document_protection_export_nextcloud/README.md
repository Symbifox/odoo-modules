# BF Document Protection - Registry export to Nextcloud

The registry export (`bf_document_export`) can deposit a copy of the policies
and procedures on Nextcloud (`bf_document_export_nextcloud`). With this
bridge, the documents of a protected mandate reach Nextcloud locked, and the
copy follows the protection when it changes.

## What it does

- **Locked on Nextcloud.** For each document whose project is a protected
  mandate (`bf_document_protection`), every PDF the export deposits (the
  document, its archived versions, an external PDF body) is locked with the
  mandate's password, by the profile of the *Nextcloud deposit* type
  (`bf_document_protection_nextcloud`). PDFs of other documents, and the
  indexes, are deposited as before.
- **Written again when the protection changes.** The deposit writes a file
  only when its fingerprint changed. The fingerprint of a protected
  document's file now includes the protection (an HMAC of the mandate, the
  type, its settings and the password): turning the protection on, renewing
  the password, changing the type, or turning the protection off writes the
  document again. A document that did not change is not written again, even
  though its locked bytes differ at every export.
- **The document's text is not deposited.** The sections in HTML and the
  record in JSON that a template exports (always, in the mirror layout), or a
  body rendered in HTML, carry the whole text of the document: for a
  protected mandate they are left out of the deposit (`.html`, `.htm`,
  `.json`), and the delivery log counts them. A copy deposited before stays
  on Nextcloud, moved to the archives folder (see below).
- **Files the user provided that are not PDFs** (a Word or OpenDocument
  body) and PDFs whose signature covers the whole file are deposited as they
  are. When a deposit writes such a file, an internal note on the document
  names it, once per deposit that writes it, not at every export.
- **Never in clear by mistake.** When a PDF of a document cannot be read or
  protected, or no document type is left, that document is not deposited: its
  files leave the deposit, what Nextcloud already holds of it is kept (not
  moved to the archives, when the file names start with the document's code,
  as by default), and the export's delivery is *partial*, its log naming the
  document and the reason.
- **The ZIP kept in Odoo** (and downloaded from the export) is not changed:
  only the copy deposited on Nextcloud is protected. A template without
  Nextcloud, a selection of documents, or an export run by someone else than
  the template's « Export as » person (none of which is deposited) is not
  touched.
- The export's delivery log says how many documents of protected mandates
  were deposited locked with a password.

Requires `bf_document_export` 18.0.1.1.5 or later: its manifest names the
document behind each file. With an older version, an export that holds a
document of a protected mandate deposits nothing.

## Copies already in clear

A document deposited before its mandate was protected stays in clear on
Nextcloud until the next deposit. That deposit replaces the file, but:

- Nextcloud keeps the replaced (clear) content among the file's
  **versions**;
- a file the registry no longer produces was **moved** to the archives
  folder, in clear;
- a file someone changed on Nextcloud since the last deposit is **left
  untouched** (the delivery log names it), so it stays as it is;
- a file deleted on Nextcloud sits in the **trash bin**.

To clear them, for each protected mandate: run an export (the files are
replaced, locked), then delete the versions of the replaced files (Files >
the file > Versions, or WebDAV `DELETE` on
`/remote.php/dav/versions/<user>/versions/<fileid>/<version>`), delete or
replace the files named *left untouched* and those in the archives folder,
and empty them from the trash bin. Nothing does this automatically: it
deletes history on the client's Nextcloud.

## Not covered

- What the deposit leaves untouched because someone changed it on
  Nextcloud: it stays as that person left it.
- The registry's indexes (master list, index, manifest, readme) name the
  documents and their versions; they carry no document text and are not
  protected.
- PDFs listed in a document type of `bf_document_protection` are already
  protected at printing, with that type's profile; the deposit leaves a PDF
  that needs a password as it is.
- A file present on Nextcloud that the export never wrote, and that differs,
  is left untouched (the log names it): it may be in clear. The same for a
  file someone changed on Nextcloud: the log does not say it belongs to a
  protected mandate.
- The export protects by the documents' mandates, not by its target folder:
  a template whose target lies in a protected mandate's folder deposits
  there in clear the documents that have no mandate.
- A version without attachment is read back from Nextcloud by the export:
  when that copy was deposited locked, the ZIP kept in Odoo holds it locked.
- Every export encrypts again every PDF of a protected mandate, even the
  ones it will not write (the fingerprint decides what is written).

## For developers

`bf.document.export.run._deliver` protects the files of each protected
mandate's document (`manifest["owners"]`, path to document id), seals their
fingerprints, withholds a document that cannot be protected (its code joins
`unread_documents`), then calls the parent with the new archive and
manifest. `_bf_nc_after_deposit` writes the log lines and the notes.
