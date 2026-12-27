# Documents - Native Signature (`bf_sign_document`)

Bridge between `project_knowledge_matrix` and `bf_sign`. Auto-installs wherever
both are present.

## The gap it closes

`project.document.distribution` has carried a **Signature required** checkbox and
a **Signature date** since it was written. Nothing ever filled them. The only
gesture on offer was *Mark acknowledged*, in the back office, and again in
an acknowledgment portal for the recipient. A policy that *required* a signature got
an acknowledgment, and the checkbox stayed an intention.

`bf_document_approval` inherited that gap in its own manifest, which promises
"l'accusé de réception et, au besoin, la signature que
`project.document.distribution` gère déjà". It did not.

The distinction matters for a document that binds. An acknowledgment says *I
received this*. A signature says *I agree to this*. Only the second produces a
completion certificate, a hash of what was signed, and a sealed audit trail:
something an auditor can open.

## What it does

`project.document.distribution` inherits `bf.sign.mixin`, the same entry point
already used by `bf_sign_sale`, `bf_sign_purchase`, `bf_sign_corporate` and
`bf_sign_privacy`.

* **Send for signature** on the distribution. The recipient gets a `bf_sign`
  signing link for the version that was distributed to them.
* **A completed signature is the acknowledgment.** `_sign_on_signed` stamps
  `signature_date`, moves the distribution to *acknowledged* at the signing
  time, and records who.
* **Declining does not move the state.** A refusal is posted to the chatter and
  the distribution stays pending. It is not a recall, and moving it elsewhere
  would hide it from the queue of whoever has to act on it.

## The lock is in `write()`

While a distribution requires a signature and has none, **no path** can move it
to *acknowledged*: not the back-office button, not the portal, not a scheduled
job, not XML-RPC.

That placement is deliberate. An acknowledgment portal writes the state through
its own `_portal_acknowledge()`, and this module does not depend on it. A lock
attached to the buttons we know about is bypassed by the ones we do not. Placed
on the write, it holds whatever the path.

`_sign_on_signed` passes because it writes the signature date in the **same
write** as the state. That is what separates *signed* from *someone clicked*.

**Wet-ink signatures remain valid.** The original field's help text says
"signature électronique ou manuscrite", and a policy signed on paper exists. The
lock therefore does not require `bf_sign`: it requires a **signature date**. It
comes from `bf_sign` with its certificate, or it is entered by hand by whoever is
holding the paper, on their own responsibility.

## What gets signed

The PDF sent for signature is **the one the recipient reads**, by the same rule
an acknowledgment portal applies: the body written in Odoo when the document
has one, otherwise the version's PDF attachment. Diverging would produce two
documents for one distribution, the one read and the one signed, which is
precisely what evidence is supposed to rule out.

A non-PDF attachment (a DOCX) is rejected up front with a sentence that says so.
`bf_sign` refuses anything not starting with `%PDF-` at send time; without that
filter the failure would land after the request was created, phrased in bytes.

**The evidence is the PDF sealed inside the request**, not a pointer back to the
record. `bf_sign` keeps the exact bytes and their SHA-256. If the document body
is edited afterwards, what was signed stays readable as it was signed. The send
is also logged to the distribution's chatter with the body hash of the day, so
drift can be stated without reopening the sealed PDF.

## What it does not do

* **It does not make approvers sign.** `bf_document_approval` names who must
  weigh in on a version and blocks release until the round is complete; that
  round stays an internal vote. Making the approvers themselves sign is a
  separate decision, not a consequence of this one.
* **It removes no path.** A distribution that requires no signature is
  acknowledged exactly as before, by button or by portal.
* **Starting a signature requires `bf_sign` rights.** The ACL on
  `bf.sign.request` is reserved to `bf_sign.group_sign_user`, so the *Send for
  signature* button is only shown to accounts that can actually use it. An
  account with Documents rights but not signature rights sees the notice, can
  record a wet-ink signature date, but cannot launch a send. Found by walking
  the journey on production as a non-system role. On the bench, everything runs
  as an account that bypasses ACLs, so the button looked fine.
* **The portal does not offer signing yet.** When a signature is required,
  an acknowledgment portal still shows its *J'accuse réception* button; the click
  now does nothing and the recipient is not pointed at their signing link. The
  portal wording is the outstanding piece.

## Tests

`odoo -d <db> -u bf_sign_document --test-enable --test-tags /bf_sign_document`

20 checks. They assert **invariants** ("no write reaches acknowledged without a
signature") rather than button journeys, because a verified journey lets through
the one nobody thought to write.
