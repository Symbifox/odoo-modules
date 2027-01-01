# Symbifox — Electronic signature (`bf_sign`)

**Native Odoo 18 Community** electronic signature (with no dependency on Odoo
Enterprise's `sign` module), instrumented to **hold up under Quebec law**. A
provable, tamper-evident simple electronic signature (SES), with an optional
**PAdES digital seal** (a "signed / not altered" document in a PDF reader, the
way DocuSeal does it).

- **Version**: `18.0.3.33.2` — see [`CHANGELOG.md`](CHANGELOG.md).
- **Licence**: **BUSL-1.1**. Production use is allowed for your **own internal
  business operations**; providing the module as a product or service to third
  parties (hosted, managed or resold) requires a written agreement. Converts to
  **LGPL-3.0-or-later** on **2029-01-01**. See [`LICENSE`](LICENSE). It does not
  cover embedded third-party works (typefaces): see
  [`THIRD-PARTY.md`](THIRD-PARTY.md).
- **Threat model & non-guarantees**: see [`SECURITY.md`](SECURITY.md).

---

## Overview

`bf_sign` lets you have a PDF signed **from inside Odoo** by one or more
signers, through a **personal tokenised public link** (no Odoo account
required), then produces a **sealed document plus a completion certificate**
with a **tamper-evident audit trail**. The goal is a signature that "holds up in
court": explicit consent, a signer↔document link, verifiable integrity, and a
presumption of integrity that shifts the burden of proof.

Beyond manually uploading a PDF, any other module (Sales, Purchasing, …) can
**send its own document for signature** through the `bf.sign.mixin` mixin; the
signed document is then **posted back into the source record's thread**.

## Legal framework (Quebec / Canada)

- Electronic signature is valid in principle: **art. 2827 C.C.Q.** (the
  signature manifests consent, handwriting is not required) and the *Act to
  establish a legal framework for information technology* (**LCCJTI**), the
  functional equivalence principle.
- Three conditions for enforceability: **consent**, a **signer↔document link**
  (LCCJTI s. 39), and **verifiable integrity** (LCCJTI s. 5-6).
- **Presumption of integrity** (**art. 2840 C.C.Q.**): it is the party
  contesting the document who must prove the breach — the burden is reversed.
- Case law: *Bennington Financial Corp. c. Dufour* (Court of Québec) — a
  DocuSign signature was recognised on the strength of a completion
  certificate, an audit trail and the circumstances surrounding the signature.

> **Scope.** This module produces a **simple electronic signature (SES)**, not
> an advanced (AES) or qualified (QES) signature in the eIDAS sense. There is no
> QES regime in Canada, and notarial acts remain out of scope. The PAdES seal
> strengthens the final document's **tamper evidence** but remains a self-signed
> organisational seal (see "Digital seal" below). The `signature_method` field
> offers only `native_ses`: no AES tier is implemented, and the module therefore
> does not offer one.

---

## Features

### Signing
- **Multiple signers**, in parallel or in sequence (the next one is chased automatically in sequential mode).
- **Visual field placement** (signature / initials / date / text / name / email / number / checkbox / boxed cells / choice list) by drag and drop on the document (OWL widget + PDF.js), with coordinates in page fractions, independent of resolution.
- **A magnetic grid** with edge-alignment guides against neighbouring fields, **separate from showing the grid** (the ruling is off by default — Alt suspends the magnetism entirely), continuous placement, keyboard nudge, duplicate, and a properties bar that assigns the signer *after* the field is dropped.
- **Signer-fillable fields** with a `signer` / `fixed` / `auto` fill mode; `auto` resolves the signing date, the signer's name and their email. Preset values and the required flag are editable on the field itself.
- **A field order you control**: the sequence the signer is presented with is editable, defaulting to reading order.
- **Boxed cells for pre-printed forms**: a `cells` field spans a row of printed boxes (a postal code, a licence number, a phone number) and stamps one character per box. The box count drives the spacing, and the signing page caps the entry at that count so the limit is felt while typing. No grid is drawn on top of the document: the boxes already belong to the form underneath.
- **Choice lists**: a `select` field offers a fixed set of answers, rendered as a real dropdown on the signing page and refused server-side if the submitted value is not one of them.
- **Reusable field templates** (`bf.sign.field.template`) storing the layout **per signer rank**. Each pad also carries a **page anchor**: `Page fixe` keeps the stored number, `Dernière page` is resolved against the document at stamping time, so one saved layout fits documents of different lengths and follows the document if it is replaced. Existing layouts stay on `Page fixe`.
- **Start from a template**: a « Partir d'un modèle » dropdown sits above the document upload. The chosen template brings its PDF when the request has none yet (an uploaded PDF is never replaced), and lays its pads once, on save, as soon as the request has as many signers as the template has ranks. A template keeps its document only when asked (template form, or « Enregistrer comme modèle »), so a signature block reused on different contracts never carries the last one along.
- **A branded, responsive public signing page**: a rendered preview of the document with **numbered placement markers** (reading order), a live mirror of the signature and fields, explicit timestamped consent, and the option to **refuse**.
- **Signing in place** (3.33): fields are filled inside their zone on the document, the signature is drawn in a bubble next to its zone, a fixed bar leads from one zone to the next, and « Signer maintenant » shows the steps the server actually runs. See "Signer experience" below.

### Signer identity
- **A personal tokenised link** per signer (UUID, constant-time comparison), sent by email — the proof is control of the inbox.
- **Optional code verification (OTP)**: the signer enters a 6-digit code sent to their email **before** viewing and signing (proof of inbox control *at the moment of signing*). Can be enabled globally and/or per request. Time-limited code, capped attempts.
- **The signing link is never exposed to the requester**: `access_token` and `signing_url` are readable by administrators only; a sign manager gets a link solely through the **"Copy link"** action, which is **written to the audit trail** first, and the revealed link is visible to that manager alone.

### Integrity & evidence
- **PAdES digital seal** (pyHanko) *(optional)*: an invisible cryptographic "organisation" signature on the final document, so a PDF reader (Adobe and others) shows "signed / not modified".
- **SHA-256 hashes** of the original document, the stamped (timestamped) content and the sealed bundle.
- **A chained append-only audit trail** (hash chain): UTC server timestamp, IP, user agent, identity method (`email_link_token` / `email_otp` / `internal_user`), before/after hashes — `write`/`unlink` blocked at ORM level.
- **A public verification page** any holder of the document can reach, which **recomputes** the proofs at each visit rather than showing a stored verdict. It discloses no email address and never serves the document.
- **A drop zone on that page that checks the holder's own copy**: they pick or drag their PDF and get a plain verdict, instead of being told to run `shasum` themselves. The file is hashed **in the browser** (WebCrypto `crypto.subtle`) against `hash_signed` and is never uploaded — the page takes in no file, so the public route gains no intake to abuse. A mismatch names the legitimate causes (a PDF re-saved by a viewer, a scan of a printout, the certificate delivered separately) before pointing at tampering. Browsers without WebCrypto get the `shasum` / `Get-FileHash` commands instead of a zone that silently does nothing.
- **An optional verification QR stamped on the document itself** (choice of corner and pages), drawn as vector geometry so it survives printing, and **clickable** — the whole card is a link annotation, because on screen nobody wants to scan a code they could click.
- **Structural locking**: recipients and fields frozen once the request is sent (editable only in "draft").
- **Reset to draft starts from a blank page**: a request that is not signed can go back to draft (the form offers it once the request is cancelled, expired or refused), and every signer starts over (signature, consent, code and open tracking cleared, typed values emptied) with a **new personal link**, the old one stops working. A signature already given is never stamped on a document its signer has not seen; the audit trail keeps a "reset to draft" entry naming the signatures set aside. An expiry date already past is cleared, so the next send sets a fresh one.
- **Certificate times that do not depend on who renders it** (3.29): every time on the completion certificate (finalised, each signature, the time attested by the TSA) prints in **UTC, which is authoritative**, then in local time with its zone named, e.g. `2026-10-20 07:40:46 UTC` over `2026-10-20 03:40:46 HAE (UTC−04:00)`. The verification page lists the same times.
- **Later signers see what earlier ones filled in** (3.30): in sequential order, the signing page shows the document with the marks already settled by the signers before (values, ticks, signatures), built on request and never stored, so the original's hash is untouched. In parallel order everyone sees the original. The form of a sent request gains a **Valeurs saisies** (filled values) tab where the preparer reviews what has been entered so far; it does not hold back the next signer's invitation.
- **Repeat a pad's value elsewhere** (3.30): the **Recopie d'un autre pavé** (copy of another pad) fill mode makes a pad repeat another pad of the same request (a name or an address asked on page 1 and again on page 3), chosen pad by pad in the placement editor or on a template line. A tick repeats a tick, written text repeats written text. The link is explicit because a label is not unique: a form can carry several "Postal code" boxes. Sending refuses a copy whose value would not be known yet when its signer signs, and a row of boxes shorter than a value already known.
- **RFC 3161 trusted timestamping** *(optional)*: a TSA token over the signed content, **shown in the certificate**, giving independent proof of date.
- **The verification link and a QR on the completion certificate**, so the pointer to the proof travels inside the signed bundle even when the QR on the document pages is off (it is, by default). Embedded as a `data:` URI, so rendering never depends on an HTTP callback into the server.
- **"Share the verification link"** from the Proof tab, which opens a prefilled composer. It refuses to mint a token for a request finalised before the verification page existed, rather than quietly altering a signed record to make a button work.
- **One-click integrity verification**: recomputes the log chain, the sealed document's hash, the PAdES seal and the timestamp token, and posts the verdict to the request's chatter as a formatted note (bold heading, one line per proof; 3.33.2).

### Integration & experience
- **Sending for signature from other modules** through `bf.sign.mixin` (Sales, Purchasing, … — see "Integration"), with the **signed document posted back** into the source record's thread.
- **A branded PDF completion certificate**, merged into the document or **kept as a separate file** (`append_certificate`) — the evidence is identical either way.
- **Automatic reminders** to signers who have not signed, counted from each signer's own invitation, capped and turn-aware, plus a one-shot alert when a signer has never even **opened** the document.
- **Opening tracked on the record** (first/last seen, count) and rolled up on the request as a status shown in the list, so "has this person looked at it" does not mean reading the journal.
- **Branded emails** (invitation, completion with attachments, refusal, OTP code) through `bf_onboarding_base` (company colours/logo) plus `bf_lexend`.
- **Automatic link expiry** (daily cron), a **reminder cron**, and an **onboarding wizard** (`bf_onboarding_base`).
- **The people inside learn that a document was signed** (3.32): see "Internal notice of signature" below.

---

## Data model

| Model | Role |
|---|---|
| `bf.sign.request` | The signature request: document, settings, signers, fields, hashes, signed artefacts, `res_model`/`res_id` link to the source record. |
| `bf.sign.signer` | A signer: email, `access_token` (administrators only), state, signature/initials image, OTP fields. |
| `bf.sign.field` | A placed field (type, page, fractional position, fill mode, preset value, presentation order). |
| `bf.sign.field.template` (+ `.line`) | A reusable field layout, per signer rank. |
| `bf.sign.log` | The chained append-only log (immutable). |
| `bf.sign.seal` (AbstractModel) | The PAdES sealing layer (certificate generation, `seal_pdf`, `verify_pdf`, Fernet key handling). |
| `bf.sign.mixin` (AbstractModel) | "Send for signature" on any model. |

---

## Integration: sending a document from another module for signature

The module exposes a factory and a mixin to wire signing into any Odoo model
that has a PDF report.

**Factory** — `bf.sign.request.create_from_record(record, report_ref=…,
document_file=…, signers=…, field_template=…, send=False)`: renders the record
as a PDF (through `ir.actions.report._render_qweb_pdf`) or accepts PDF bytes,
creates the **linked** request (`res_model`/`res_id`), adds the signers, applies
a field template where relevant, and sends if asked to.

**Mixin** — `bf.sign.mixin` adds to a model:
- the **"Send for signature"** button (`action_send_for_signature`) — creates a
  linked draft request and opens it to place the fields and then send;
- a **"Signatures" smart button** (`action_view_sign_requests`);
- customisation points: `_sign_report_ref()`, `_sign_default_signers()`
  (the record's `partner_id` by default), `_sign_document_filename()`.

**Posting back** — on full signature, `_notify_source_signed()` copies the
signed PDF plus the certificate onto the source record and posts a note in the
thread (no state change).

**Bridge modules provided** (install as needed, each with its own
dependencies):

| Module | Target | Report |
|---|---|---|
| `bf_sign_sale` | `sale.order` (quotations / orders) | `sale.action_report_saleorder` |
| `bf_sign_purchase` | `purchase.order` | `purchase.action_report_purchase_order` |
| `bf_sign_account` | `account.move` (customer invoices / vendor bills) | `account.account_invoices` |
| `bf_sign_privacy` | `privacy.consent` (Law 25 consents) | `privacy_consent.action_report_consent_certificate` |

Wiring a new model comes down to: `_inherit = ["<model>", "bf.sign.mixin"]`,
overriding `_sign_report_ref()` (return the PDF report's xmlid), and adding the
`action_send_for_signature` / `action_view_sign_requests` buttons to the view.

---

## Emails and the shared mail layout (3.27)

The four emails (invitation, reminder, document signed, refusal) and the
verification code carry only their content: the shared mail layout
(`bf_onboarding_base.bf_mail_layout`, which `bluefox_branding` replaces with its
own when installed) dresses them with the company's logo, colours and footer.
The completed and refusal notices go through `send_mail`, which reads the
template's `email_layout_xmlid`. The invitation, the reminder and the code are
sent as bare `mail.mail` so that the signing token never lands in a stored
message; `models/mail_layout.py` dresses them in code with the same context
`send_mail` gives a layout, in the language the template was rendered in, and
only when the template declares a layout, as `send_mail` does. The
verification code email now escapes the signer and document names, which used
to enter its HTML as typed by the requester.

The templates are `noupdate`: migration 18.0.3.27.0 strips every stored
language with the same tool as the source, all or nothing per template, and
leaves a body rebuilt by hand as it is.

## Certificate times (3.29)

Before 18.0.3.29.0 the completion certificate printed its times through Odoo's
`t-field`, which converts to the time zone of the session rendering it: the last
signer if they were logged in to Odoo at sealing, or whoever reprinted it. The
labels nevertheless said "(UTC)", so a certificate could contradict its own
audit trail (which has always been UTC). "Finalised on" also came out empty,
because the date was written after the certificate was rendered.

- Times are formatted by the module, never by `t-field`: UTC first, then the
  local time in a fixed, configured zone, never the viewer's.
- The finalisation date is written **before** the certificate is rendered, so
  "Finalised on" is filled in. If the rendering fails, the date is cleared again.
- The **"date" field** stamped on the document carries the signer's local day in
  the certificate's zone, not the UTC date: a signature at 21:00 in Montreal
  (01:00 UTC the next day) carries the day it was signed.
- **Certificates already sealed are not modified** (doing so would break their
  hash and seal). A proof field, `cert_times_utc`, tells the two apart: for an
  older certificate, the public verification page says that its "Finalised on",
  "Signed on" and "Attested time" headings may show local time, and that the UTC
  times listed on the page are authoritative.

## Internal notice of signature (3.32)

A request signed through a public journey (a form on the website, a secure
transfer's confidentiality agreement) is created by the public user, who has no
address. The note posted in the request's thread is an internal note, which
notifies no follower: the document was signed and sealed, and nobody inside
learned it.

- At finalisation, the internal people who answer for the request receive an
  **addressed email** (template "Signature : avis interne de signature") with the
  sealed document, its certificate and a link to the request. An email, not a
  thread comment: a thread notice only goes out by email to people whose
  notifications are set to "email".
- **Who is notified**: the creator when they are a reachable internal person,
  otherwise the person the source record designates through the
  `_sign_notice_users(request)` hook (default on `bf.sign.mixin`: the source
  record's creator, nothing else). "Reachable" excludes share accounts,
  deactivated accounts, accounts without an address, and `__system__`.
  `_sign_notice_label(request)` lets a bridge choose what the notice names.
- Whoever the "Document signé" email already reaches (signers, the creator in
  copy) does not get a second notice. The **refusal** notice follows the same
  rules, in each recipient's language.
- Neither the signature nor the refusal falls if the notice fails (savepoint).
- The copy of the "Document signé" email is computed at sending time by
  `_notice_completion_cc()` and never names `__system__`. ⚠️ The shipped template
  is not rewritten (it is `noupdate`), so its `email_cc` is now **ignored**;
  `email_to` stays the tenant's and is read.
- A `res_model` naming an abstract or transient model designates nobody instead of
  raising `UndefinedTable` during sealing.

Also in 3.31: the signer list says "Signé le" for its signature date, no longer
offers "Relancer ce signataire" to a sequential signer whose turn has not come,
shows the identity method by its label in the audit trail (the stored code, part
of the hash chain, is untouched) and no longer truncates names and addresses; on
the signing page a pad's label no longer slides under its numbered badge.

## Signer experience (3.33)

The public signing page is built around the document rather than around a form
at the bottom of the page.

- **Fields filled in place**: text, date, checkbox and choice-list fields are
  typed inside their zone on the document. A zone too small to write in opens a
  small bubble next to it instead. A checkbox ticks or unticks from a click
  anywhere in its zone, numbered badge included, with a 10 px margin around it,
  and ticks in place on a phone too.
- **Signature and initials in a bubble** next to their zone (a bottom sheet on a
  phone). A signature adopted once fills every signature zone of that signer.
- **A fixed bar** with progress, « Suivant » (next) to the next zone left to
  fill, then the consent box and « Signer maintenant ». « Refuser » (refuse) moves
  to the ⋯ menu and opens a confirmation dialog in the company's colours.
- **On sending**, the screen blurs and lists the steps the server really runs for
  this signer (integrity check, recording, audit trail, stamping, timestamping,
  certificate, seal, sending the copy or inviting the next signer, depending on
  the request's settings), paced so each is readable; the last one stays in progress until the server
  answers. An error brings the signer back to the page with nothing lost.
- **Messages on the page** instead of browser alerts, pages rendered as they load
  and again after a rotation, zoom, a warning before leaving a page with unsent
  entries, and text entries kept in the tab's `sessionStorage` across a reload
  (never the signature). Keyboard and screen-reader labels throughout; the
  confirmation shows the signer's local time.
- **French or English pages**: `?lang=`, then the language of the signer's
  contact, then the browser. Emails and the sender's own text (consent wording,
  field labels) are not translated.
- **"Download to read"**: `/sign/<id>/<token>/preview` serves a copy watermarked
  « NON VALIDE POUR SIGNATURE » / "NOT VALID FOR SIGNATURE" on every page, behind
  the same gates as `/document`, never stored. It is a reading copy, not a
  cryptographic guarantee.
- **Without JavaScript** the original cards remain, with a note that drawing the
  signature needs it. If the page script fails, or the PDF does not load within
  25 s, the page falls back to those cards rather than staying inert.
- **The server now refuses** a signature or initials with no visible pixel (or
  with dimensions no pad can produce), and requires initials when the signer has
  an initials pad. Both used to rest on the browser alone.
- **Branding**: the page takes the colours (`report_brand_primary`,
  `report_brand_dark`) and the logo of the request's company, through
  `bf_onboarding_base`, so each company of a multi-company database signs under
  its own brand.
- ⚠️ The version adds a Python file (`controllers/i18n.py`): restart Odoo after
  the upgrade.

## Dependencies

**Odoo modules**: `mail`, `portal`, `bf_lexend`, `bf_onboarding_base`.

**Python libraries**
- *Required* (shipped with the Odoo image): `Pillow` (PIL), `reportlab`, `PyPDF2`.
- *PAdES seal (optional)*: `cryptography`, `pyHanko` (+ `asn1crypto`,
  `pyhanko-certvalidator`). Without them the seal stays inactive; everything
  else works.
- *RFC 3161 (optional)*: `requests`, `asn1crypto` (imported lazily, only when
  enabled).

---

## Configuration

*Settings → Electronic signature*:

- **Encryption key (sealing)** — the Fernet key protecting the sealing
  certificate. **Generate** a key (stored in the database) or **import** one. A
  key set in `odoo.conf` / the environment always takes **precedence** (see
  "Digital seal" and `SECURITY.md` for the database trade-off).
- **Digital seal (PAdES)** — a **"Generate the sealing certificate"** button
  (self-signed, "<Company> — Signature seal"). The seal becomes active as soon
  as a certificate exists; the checkbox acts as a kill switch.
- **Code verification (OTP)** — enable, by default on every new request,
  verification through a code sent to the signer's email. Adjustable per
  request.
- **Default deadline** (days) before a link expires.
- **Size limits**: caps on signature images (KB) and the uploaded document (MB).
- **Default consent text**.
- **Local time zone of the certificate** — system parameter
  `bf_sign.certificate_tz` (default `America/Toronto`). Set it to `UTC` to print
  UTC only. An unknown zone falls back to UTC only and is logged; sealing never
  fails because of it.
- **RFC 3161 timestamping**: enable plus the **TSA URL**. Off by default (it
  adds a synchronous network call at finalisation).

### Choosing a timestamping authority (TSA)

- **Notarius** (Quebec) — aligned with the C.C.Q./LCCJTI framework.
- **DigiCert** (`http://timestamp.digicert.com`), **Sectigo**
  (`http://timestamp.sectigo.com`) — recognised commercial authorities.
- `https://freetsa.org/tsr` — free, **for testing only** (its root must be
  distributed in order to verify the tokens).

### Digital seal: setting it up

1. **Fernet key**: set it in `odoo.conf` (`bf_sign_fernet_key = …`) or the
   environment (`BF_SIGN_FERNET_KEY`) — recommended and hardened; **or**
   generate it from Settings (stored in the database, self-service). The key
   encrypts the sealing certificate in `ir.config_parameter`.
2. **Certificate**: click "Generate the sealing certificate". Every finalised
   document is then sealed automatically.
3. Because the certificate is **self-signed**, Adobe shows "valid but not
   trusted by a CA". For the green check, anchor it to a recognised PKI (a
   future tier).

> Changing an already-active Fernet key while a certificate exists is
> **refused** (the certificate would become unreadable); delete the certificate
> first.

---

## How it works (life cycle)

1. **Creating** a request (an uploaded PDF **or** one sent from another module),
   adding the signers, placing the fields.
2. **Sending**: PDF validation, computing `hash_original`, the deadline, and
   sending the personal links (all of them, or the first one in sequential
   mode).
3. **(Optional) OTP verification**: the signer enters the code received by email
   before accessing the document.
4. **Signing**: the signer views the document, consents, signs — or **refuses**.
   Images are validated (PNG, size, integrity) before acceptance.
   A cancelled, expired or refused request can be **reset to draft**: signers
   start over with new links, and the old links stop working (see Features).
5. **Finalisation** (last signer): stamping, optional RFC 3161 timestamping,
   certificate rendering, merging, the optional **PAdES seal**, hashes, logging,
   a confirmation email (signed document plus certificate), and **posting back**
   to the source record where relevant.
6. **Verification, later and by anyone**: whoever ends up holding the PDF opens
   the verification page (from the QR on the document, or from the URL on the
   request's Proof tab), sees the proofs recomputed live, and can drop their own
   copy in to confirm it is byte-for-byte the delivered one.

---

## Security model (summary)

- **Token-based access**: a UUID `access_token` per signer, compared in constant
  time (`hmac.compare_digest`), readable by **administrators only** (the requester
  cannot sign on the signer's behalf); a sign manager reaches a link only by
  revealing it, which is **logged**, for a signer they may read, and sees only
  the links they revealed.
- **The signing flow alone writes the signing state**: outside administrators,
  a signer's token is drawn at creation (a supplied value, a context default, a
  personal default or a copy is ignored), and the flow's fields (state,
  signature, consent, IP, verification code) cannot be written by hand. The
  same holds for the request's state and proof (hashes, timestamp, seal,
  verification token, signed files) and for the values signers type into pads.
  The document and its conditions are frozen once sent, including through their
  attachments, and every signature checks that the document still matches the
  imprint taken at first send. The flow writes all of this under sudo, after
  its own checks.
- **Email OTP** (optional): proof of inbox control at the moment of signing;
  expiry plus an attempt cap; the `/document`, `/submit` and `/refuse` routes
  are blocked until verified.
- **Refusal passes the same gates as signing**: refusing cancels the whole
  request, so it requires an open request, the email code when the request
  requires one, and the signer's turn in sequential mode. A forwarded link is
  not enough to cancel a request.
- **Closed requests stop serving the document**: once a request is cancelled,
  expired or refused, `/document` returns 404; a completed request keeps it.
- **Anti-brute-force**: per-IP rate limiting of token failures (in memory, per
  worker — see `SECURITY.md`).
- **Integrity**: SHA-256 hashes plus a **chained append-only log**; the PAdES
  seal plus **RFC 3161** anchoring (an independent TSA) for off-platform proof.
- **Verifiable by the other side**: the public page recomputes the proofs on
  every visit and lets a holder hash their own copy **in their browser**, so
  the counterparty never has to take our word for it — and never has to hand
  their file to us to find out.
- **Tamper evidence**: a signed document cannot be deleted; log entries can
  neither be modified nor removed.
- **Secrets**: the sealing certificate/key are Fernet-encrypted; the Fernet key
  can stay out of the database (env/`odoo.conf`) — the trade-off is documented
  in `SECURITY.md`.

See **[`SECURITY.md`](SECURITY.md)** for the detailed threat model, the scope of
the public routes and the non-guarantees.

---

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2029-01-01, this version converts automatically to
  **LGPL-3.0-or-later**.

Embedded third-party works (typefaces) remain under their own licences: see
[`THIRD-PARTY.md`](THIRD-PARTY.md).
