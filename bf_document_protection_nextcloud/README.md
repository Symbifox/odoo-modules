# BF Document Protection - Nextcloud

Nothing of a protected mandate reaches Nextcloud in clear when Odoo deposits
it there. This bridge between `bf_document_protection` and
`bf_document_nextcloud_sync` holds what the Nextcloud deposits share, and
covers the upload wizard of project documents. Two more bridges build on it:
`bf_document_protection_export_nextcloud` (the registry export) and
`bf_document_protection_nextcloud_browser` (the file browser).

## What it does

- **A document type « Nextcloud deposit »** (Project > Configuration >
  Document types): the password, no watermark, nothing restricted. A type
  marked *Nextcloud deposits* decides how a deposited PDF is protected; only
  one active type can be marked. Without one, the default type does. An
  archived type is never used.
- **Which records.** Any record whose mandate is protected: the project
  itself, any record that carries it (a task, a project document, one of its
  versions, a meeting record), and a project document without project whose
  matrix belongs to one. Unlike e-mails, a deposit sends nothing to a
  supplier: a record that carries a protected project is protected. Records
  without a project (a contact) deposit as before; the file browser bridge
  also protects what lands in a mandate's folder.
- **Upload a new version** (project document > Nextcloud): a PDF lands on
  Nextcloud locked with the mandate's password (or the password the mandate
  sets for the *Nextcloud deposit* type). It is judged by the name it takes
  on Nextcloud and by its header: a PDF under another name is a PDF all the
  same. A document of an open mandate written into a protected mandate's
  folder (the path is typed in the wizard) is locked too: the deepest
  project folder decides, as in the file browser. The version kept in Odoo
  stays in clear.
- **Left as they are, with a note.** A file that is not a PDF, or a PDF
  whose signature covers the whole file and verifies (encrypting it would
  break the signature), is uploaded as it is; an internal note on the record
  names it. It notifies nobody. A PDF that already needs a password or a
  certificate to open is uploaded as it is, without a note.
- **Never in clear by mistake.** When a PDF cannot be read or protected, or
  no document type is left, nothing is uploaded and the user sees why. The
  wizard's guard lets through only the file the wizard writes.
- **Deposits by tools outside Odoo** (Gen's assistant tools: writing a file
  on Nextcloud, exporting a document or a meeting record or agenda to
  Nextcloud). Before writing, the tool sends the path, the file and the
  record it was made from to `bf_nc_guard_deposit`, under the identity of
  the person it works for. The same rules apply (the record's mandate, else
  the folder's): a PDF comes back locked and is deposited locked; an HTML or
  JSON file of a protected mandate is not deposited, nor any other rendering
  the tool makes itself (a meeting record or agenda in Markdown or ODT,
  sent with generated); any other file is
  deposited as it is, and an internal note names it once it is on
  Nextcloud. The password never leaves Odoo. Internal users only; a record
  or a protected mandate the person cannot read is refused, not used. Files
  larger than 32 MB of a protected mandate are refused. Without this module
  (or when Odoo does not answer), see the tool's own documentation.
  Stricter than Odoo's own deposits on two points: a record of a protected
  mandate sent into another protected mandate's folder is refused (Odoo's
  wizard and file browser lock it with the record's mandate instead), and so
  is any folder of a mandate the person cannot read. A matrix follows the
  protected documents that point to it, whatever its own project. The reply
  says whether the copy needs a password (`password`), never the password;
  the tool checks the locked copy before writing it.

## Not covered

- A file put on Nextcloud without Odoo (the Nextcloud client, the web
  interface, a share link) and without asking Odoo first: Odoo does not see
  it. What the file browser of
  `bf_nextcloud_browser` sends is covered by
  `bf_document_protection_nextcloud_browser`.
- Copies deposited in clear **before** the protection was turned on stay as
  they were until the next deposit writes them again; Nextcloud then keeps
  the clear copy among the file's **versions**, and a moved or deleted file
  in its trash bin. See *Copies already in clear* in the README of
  `bf_document_protection_export_nextcloud`.

- Files Gen writes by other means than its Nextcloud tools (a script of its
  own): only its tools ask Odoo first.
- Moves inside Nextcloud (the file browser's « move »): no file is written,
  nothing is asked.

## For developers

- `bf.document.protection._bf_nc_mandate(record)`: the project whose
  protection a deposit of the record's files follows;
  `_bf_nc_protected_record(record)`: the record (as superuser) when that
  project is protected, else `None`. The caller checks access first.
- `_bf_nc_folder_mandate(path)`: the protected mandate whose Nextcloud folder
  holds `path` (deepest project folder among all active projects, and the
  archived protected ones: archiving a mandate does not lift the guard of
  its folder, unless an active protected mandate shares it, which then
  decides; refuses two protected mandates with different passwords on one
  folder).
- `_bf_nc_plan(record)`: the plan of the *Nextcloud deposit* type (raises
  when no type is left); `_bf_nc_seal(plan)`: an HMAC (key: the database
  secret, refused when empty) of the mandate, the type, its settings and the
  password, for fingerprints;
  `_bf_nc_protect_file(name, content, mimetype, plan)`: `(state, bytes)`,
  raises when a PDF cannot be protected; `_bf_nc_note(record, files)`.
- `bf_nc_guard_deposit(path, content_b64, res_model, res_id, mimetype)`
  (RPC): `{"action": "deposit" | "protected" | "refuse", ...}`, see its
  docstring; nothing is written. `bf_nc_note_deposit(token)` (RPC) writes the
  note of a file deposited as it is, from a token signed with the database
  secret for the same user, good for one hour.
- `models/nc_tools.py`: `guarding_puts(guard)` makes every
  `nextcloud.document.config._webdav_put` inside the block send
  `guard(path, content, content_type)`. A ContextVar, not a context key: an
  RPC call cannot set nor clear it.
