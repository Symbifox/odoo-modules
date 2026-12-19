# Document protection: secure transfer (`bf_document_protection_securetransfer`)

Bridge between `bf_document_protection` (a password on the PDFs of a mandate)
and `bf_securetransfer` (secure transfer). It installs itself when both are
present (`auto_install`).

## What it does

**1. The PDFs of a protected mandate's transfer leave encrypted.**

- A **"Send securely"** button on the project and on the task opens the send
  wizard with the **Mandate** (the project) and the client contact already
  filled in. The Mandate can be changed in the wizard, or picked from the
  secure transfer menu.
- Under a protected mandate, each PDF enters the transfer **encrypted with the
  mandate's password**, by the profile of the **"Secure transfer"** document
  type (shipped: password, no watermark, no restriction; a "Secure transfers"
  box on the type, one active type). Without that type the default type
  applies; without any type, sending is refused. A password set on the
  mandate for that type wins over the mandate's own.
- Same rules as e-mail attachments: a PDF **already encrypted**, a **signed**
  PDF (signature intact and valid) and a file that **is not a PDF** go as they
  are; an **unreadable** PDF is refused. The "Document protection" column of
  the Files tab says what was done.
- **When in doubt, refuse rather than deliver in clear:**
  - when the link leaves, every file must have been seen by the bridge for
    **this** mandate, with the **current** password and type (an HMAC
    fingerprint of the password is kept, never the password). A kept draft
    whose password was renewed since is refused: remove the file and attach
    it again;
  - clearing or **changing** the Mandate of a send opened from a protected
    mandate is refused (a file uploaded in the wizard has no mandate: another
    Mandate would have sent it in clear, or under another password);
  - files attached to a record of **another** mandate, when either is
    protected, are refused. Since 18.0.1.1.0 this also holds for the
    attachments of the origin record ticked in the wizard
    (`origin_attachment_ids`, `bf_securetransfer` 18.0.1.29.0): they go
    through the same mandate rule as uploaded files, are encrypted the same
    way, and the original stays on its record;
  - a PDF under another name ("contract.txt" starting with `%PDF-`) is
    refused: the attachment rule follows the name, it would have left in
    clear.
- The brand's download watermark does not touch an encrypted PDF (it could
  not open it) nor a signed PDF (it would break the signature).

**2. Handing the password to the client is prepared, never sent on its own.**

- When a mandate is **protected**, or one of its passwords **changes**
  ("Renew", typed in, a password per type), Odoo prepares **one** "message
  only" transfer draft for the address of the project's **client contact**.
  One draft waits per mandate. A note on the project says so; without an
  address, the note says that nothing was prepared.
- The draft carries **no secret**. The text (the mandate's password and those
  of its types, in the contact's language) is composed **on click**, with the
  passwords of that moment.
- It is sent in one click: the **"Send the password to the client"** button in
  the project's Document protection tab, or "Send" on the transfer. Reserved
  to **project managers** who are also secure transfer users; the sender
  becomes whoever clicks; the brand, its sender and recipient lists and the
  quota apply.
- The brand is the default brand **of the mandate's company** (else the
  instance's), never a drop page.
- It leaves only to the address **shown** in the banner ("It will go to …"):
  if the client contact's address changed since it was prepared, sending is
  refused; cancel it and prepare a new one.
- ⚠ It carries **every** password of the mandate, the mandate's and those of
  the types that have one: all of a mandate's documents go to its client. A
  per-type password meant for someone other than the client is not an
  intended use.
- The message **opens only once**, behind the **recipient's code**, sent **by
  SMS** when the contact has a mobile number and VoIP.ms is configured
  (otherwise by e-mail).
- Removing the protection cancels the pending hand-over. "Prepare a password
  delivery" makes one by hand. **Nothing is prepared when the bridge is
  installed** for mandates that are already protected.

## What zero knowledge protects here, and what it does not

The hand-over is a zero-knowledge "message only" of `bf_securetransfer` (see
its README): Odoo keeps only the ciphertext, the key is in the anchor of the
link sent to the client. But here **Odoo composes the text**: the server
knows the password (it already keeps it on the mandate), encrypts it itself
and holds the key in memory while sending.

- **Protected**: the transfer, its stored e-mail, the project's thread and the
  access log hold neither the password nor the key; after the single reading,
  even the ciphertext is erased. A leak of the database does not give the
  message away.
- **Not protected**: the password stays on the mandate (that is the model of
  `bf_document_protection`); an administrator or code present on the server
  while sending sees it pass; the client's mailbox keeps the full link, which
  the recipient's code (by SMS preferably) protects.

## Dependencies

`bf_document_protection`, `bf_securetransfer` 18.0.1.29.0 or later (encrypted
message, attachments of the origin record), `project`.

## Licence

Business Source License 1.1 (see `LICENSE`), like `bf_securetransfer`.
