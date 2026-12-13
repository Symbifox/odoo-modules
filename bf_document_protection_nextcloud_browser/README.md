# BF Document Protection - Nextcloud file browser

The Nextcloud file browser (`bf_nextcloud_browser`) sends files from Odoo to
Nextcloud. With this bridge, what it sends for a protected mandate
(`bf_document_protection`) leaves with its PDFs locked with the mandate's
password, by the profile of the *Nextcloud deposit* type
(`bf_document_protection_nextcloud`).

## Which files

A file is protected when either:

- it is sent **from a record of a protected mandate**: the project, one of
  its tasks, or any record that carries the project (a project document,
  one of its versions, a meeting record...);
- or it lands **in the Nextcloud folder of a protected mandate** (its
  *Nextcloud folder (browser)*, or any folder under it), whoever sends it
  and from wherever: the top-bar panel, the standalone browser, a contact,
  another project that shares the client's folder.

The deepest project folder holding the file decides, among all the active
projects, protected or not, and the archived protected ones (archiving a
mandate does not lift the guard of its folder; an active protected mandate
on the same folder takes it from the archived ones): an open project with its own subfolder sends in
clear, even inside a protected mandate's folder. Projects that share the
deepest folder (by default, every project of a client opens the client's
folder): if one is protected, its password applies, so **give a protected
mandate its own subfolder**, or PDFs dropped in the client's folder from the
top-bar panel or a contact are locked with its password. Two protected
mandates on the very same folder with different passwords: nothing is sent
there except from the projects themselves. Archived open projects do not
count.

## What it does

- **A file dropped in a folder**: a PDF (by its name, its type, or its
  header, whatever its name says) lands locked.
- **Attachments of a chatter copied into a folder**: each PDF is copied
  locked. The attachment kept in Odoo stays in clear.
- **Left as they are, with a note.** A file that is not a PDF, or a PDF
  whose signature covers the whole file and verifies, is sent as it is; an
  internal note names it, on the record it was sent from, or on the mandate
  whose folder received it. A PDF that already needs a password is sent as
  it is, without a note.
- A PDF that only an owner password restricts, and whose signature covers
  it whole, is sent as it is with a note (encrypting would break it).
- **Never in clear by mistake.** A PDF that cannot be read or protected is
  not sent: a dropped file is refused with the reason, a copied attachment
  is listed among the pieces that failed (the others go on). When no
  document type is left, nothing is sent.
- The caller's rights are checked first (the browser group, then the
  record): nothing is said, nor done, about a mandate one may not see.

## Not covered

- Moving, copying or renaming files already on Nextcloud: no new content
  leaves Odoo, and a file moved into a mandate's folder stays as it was.
- Files put on Nextcloud without Odoo (the Nextcloud client, its web
  interface, a share link).
- A mandate's folder is read from its *Nextcloud folder (browser)*; a
  mandate without one is protected by its records only.
- Deliberate workarounds stay possible and leave only the note: a PDF
  wrapped in an archive, renamed with a header pushed past the first
  kilobyte, or signed by the sender.
- Copies sent in clear before the protection was turned on stay as they
  were; see *Copies already in clear* in the README of
  `bf_document_protection_export_nextcloud`.
