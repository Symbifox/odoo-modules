# BF Survey Sign

A bridge between Odoo Surveys and the `bf_sign` electronic signature, by
[Les services de consultation Blue Fox, Inc.](https://symbifox.com)

Some questionnaires end with a commitment: an authorization to share results,
a statement that the answers are accurate. A "Filled and authorized by" text
field says little. This module adds a **Signature question type**: the
respondent signs in a box, on the survey page itself.

## What it does

- **The `bf_sign` pad, inside the survey.** Three ways to sign: draw with the
  mouse or a finger, type a name (rendered in one of `bf_sign`'s three
  handwriting fonts), or upload an image of a signature. The box carries the
  "X" line to sign on.
- **The signer's name**, asked above the box, under a label of your choice
  ("Name and title", for instance). It can be turned off.
- **`bf_sign`'s rules**: a readable PNG, under `bf_sign.max_signature_kb`, at
  most 4096 pixels a side. A name without a signature, or a box without ink
  (empty, or a blank image uploaded), is refused, in the browser before
  submitting and again by the server, following Odoo's rule for a mandatory
  question (see below). The image kept is re-encoded as a plain PNG with no
  hidden data, and stored as is: Odoo does not shrink it past 1920 pixels as
  it does an ordinary image, which would leave its fingerprint pointing at
  another image.
- **A trail with each signature**: the image, the method (drawn, typed or
  uploaded), the time, the IP address, the browser and the SHA-256 fingerprint
  of the image. The time is given as on a `bf_sign` certificate: UTC, which is
  authoritative, then local time in the `bf_sign.certificate_tz` time zone.
- **A fingerprint of the answers**, taken when the survey is submitted: an
  HMAC-SHA-256 keyed with the module's own key (`bf_survey_sign.seal_key`),
  which survey managers cannot read. The response then says "Changed after
  signing" if an answer, the signature, or whether there is a signature at all
  changed since. A signature image is also compared with the fingerprint taken
  when it was given, even before submission: an image replaced or erased shows.
  Before submission the response says "Signed, not submitted yet". An image
  whose file is missing from the filestore (the attachment points at a file
  that cannot be read, after an incomplete restore for instance) accuses
  nobody: the response does not say "Changed" for that. An emptied attachment
  points at no file at all: the signature is gone, and the response says
  "Changed after signing".
- **Only the submission writes the fingerprint.** Neither a survey manager nor
  an RPC client, whatever context it sends, can erase it, rewrite it or set it
  when creating a response: only the submission writes it, as superuser. The
  list of questions shown to a signed and submitted response cannot be edited
  either: removing a mandatory signature from it would hide it from the
  missing ones.
- **Only the pad writes a signature.** Outside superuser, nobody writes the
  image of a signature, its fingerprint, time, IP address, browser or method,
  turns an answer into a signature (or a signature into another answer), or
  moves a signature to another response or question: the pad goes through the
  survey routes, as superuser. Otherwise a signature forged by a survey manager
  would be sealed by the respondent's submission. Other answers stay editable
  by a manager (which, after submission, shows: "Changed after signing").
- **A signed and submitted response does not reopen**, sealed or not: reset
  and submitted again, a response "Signed, not sealed at submission" would pass
  for signed and sealed.
- **Who answered, and which survey, no longer change** once the response is
  sealed: the contact, email, nickname, test flag and survey of a signed and
  submitted response cannot be rewritten. "Signed" attests that the answers and
  the signature have not changed since submission, **not who signed**: the name
  is the one the person typed, and a public link does not say who opened it.
- **The questionnaire can be edited without touching signed answers.**
  Removing from the questionnaire a choice, or a matrix row or column, that a
  signed and submitted response chose does not delete it: it is taken off its
  question. It is no longer offered to respondents, the results page no longer
  counts it, and a question that was shown on that choice no longer depends on
  it (as after a deletion). The response keeps it, on its form and in its
  fingerprint: it stays "Signed". Without this, Odoo would empty the answer
  given and the response would read "Changed after signing". A choice nobody
  signed is deleted as before. Only someone allowed to delete the choice takes
  it off, by deleting it: emptying its question on its own form is refused.
  Survey officers keep read access to a choice taken off, through its original
  survey and under the same access restriction. A choice taken off cannot be
  moved to another question, any more than a choice still attached that a
  signed response chose.
- **A question answered in a signed and submitted response cannot be
  deleted**, even as superuser: Odoo would delete its answers with it. To
  remove it for good, delete those responses first.
- **A response submitted without a fingerprint says so.** A live session
  closed by its host, or a state written directly, ends a response without
  going through submission: the response then says "Signed, not sealed at
  submission", as a warning, since nothing would show a later change.
- **The key survives a copy of the database.** Odoo's database manager copy
  (or a "copy" restore) regenerates `database.secret`, not this key: signed
  responses stay intact. The key is always random, created at installation (or
  at the first submission if it is missing), and never taken from
  `database.secret`: it travels with every copy of the database, and
  `database.secret` also protects payment tokens, unsubscribe links and
  sessions. When a database on version 1.0 is upgraded, whose fingerprints were
  keyed with `database.secret`, those that still verify are taken over with the
  new key; the others are left as they are, so "Changed after signing".
  ⚠️ Changing or erasing the key makes every response signed before it look
  changed: without the key, nothing shows they are intact.
- **A mandatory signature follows Odoo's rule.** When the respondent cannot go
  back (or the survey fits on one page), the page does not leave without it.
  Otherwise they can move on, and Odoo brings them back to the box before the
  end. A response submitted without it by a forged request is not refused, so
  as not to lock anyone out: it says "Submitted without its mandatory
  signature". The same goes for a mandatory signature skipped (left empty), and
  for a second mandatory signature missing from a response otherwise signed and
  intact.
- **The fingerprint is taken once**, at the first submission, and never
  rewritten: a response reset (which only the superuser can do) and submitted
  again keeps the first one, and looks changed.
- **One status on the response**, the most serious: "Changed after signing",
  then "Submitted without its mandatory signature", then "Signed", "Signed,
  not sealed at submission" or "Signed, not submitted yet". An unsealed
  response that also misses a second mandatory signature therefore says
  "Submitted without its mandatory signature"; the PDF of the
  `bf_survey_export_sign` bridge gives every warning.
- **The printed page** shows the name, the signature and the time, and at the
  top the status when it warns (changed, mandatory signature missing,
  unsealed). The image appears only while it is still the one given: replaced,
  erased or unreadable, it is not shown, and the page says why. Printed blank,
  the questionnaire carries a line for the name and a box to sign by hand.
- **The results page** lists who signed, and when, following the page's filter
  (a response started but not submitted yet appears too).

## Going back to a page already signed

A respondent who goes back to a signed page sees their signature and keeps it
as is, or chooses "Sign again". Keeping it changes neither the time nor the
fingerprint of the signature. A name typed before the question became a
signature does not count as one: going back to the page, the person signs.

## Turning an existing text question into a signature

A question already in use can change type: responses already open see the
signature box, since a question's type is read when the page is displayed.
Answers given before the change keep the typed name, and the printed page
presents it as such.

## What it does not do

It is not a `bf_sign` request: there is no sealed PDF document, no chained log
of the request, no one-time code. For a document that must carry those
guarantees, use `bf_sign`'s "Send for signature".

What the fingerprint does not see:

- **Before submission (or without a fingerprint), an image replaced together
  with its fingerprint.** What shows outside the seal is an image replaced
  without its fingerprint; whoever rewrites both is not detected. A response
  submitted without a fingerprint says so ("Signed, not sealed at
  submission").
- **What is set at the survey level.** The wording of questions and choices is
  not in the fingerprint: a question reworded after signing reads as it is now.
  Unticking "Mandatory" on a Signature question, or making it conditional, is
  not traced on the response: the missing signature simply stops being counted
  as missing.
- **Changing the type of a Signature question, or deleting a Signature
  question that no signed and submitted response answered**, is not traced
  either: the missing signature stops being counted as missing.
- **Deleting the whole survey** deletes its responses, signed ones included:
  that is Odoo, and this module does not prevent it. Uninstalling a module that
  ships the questions of a survey can delete them too: the refusal does not
  apply during an uninstallation.
- **Printing a response follows the questionnaire as it is.** A matrix row
  taken off no longer appears in the printed answers; a simple or multiple
  choice taken off may still appear, depending on the printing module. The
  response form always shows the answer given.
- **A question that was shown on a choice taken off is shown to everyone**, as
  after a deletion: if it is a mandatory signature, signed responses that did
  not have that choice turn to "Submitted without its mandatory signature".
- **A choice taken off stays in the database** while an answer points at it,
  and after: deleting the signed responses later does not delete it.
- **Conversely, a question made mandatory afterwards** turns to "Submitted
  without its mandatory signature" the sealed responses that did not answer it,
  although they were complete when submitted.

## Uninstalling

Signature questions become text questions again, and each signed answer keeps
the signer's name (or "[signature]" if there is none). Signature images are
deleted (database and filestore), and the trail (time, IP, browser,
fingerprints) goes with its columns, as does the fingerprint key. The choices
the module had taken off their question are deleted, as Odoo would have done:
the answers that pointed at them lose that choice, and the results page holds
without the module.

## Requirements

- Odoo 18.0, `survey`
- `bf_sign` (Symbifox, published in this repository): the signature pad, its
  fonts and its size rules

To print signatures in the survey PDFs, install `bf_survey_export` too: the
`bf_survey_export_sign` bridge then installs on its own.

## Languages

The interface is written in English and ships a French (`fr_CA`) translation,
respondent's page included.

## Licence

BUSL-1.1, Change Date **2030-12-03**, Change Licence LGPL-3.0-or-later. Internal
use stays free; reselling or hosting it for a third party needs a written
agreement. See `LICENSE`.
