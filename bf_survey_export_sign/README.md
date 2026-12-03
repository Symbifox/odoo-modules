# BF Survey Export - Signature

A bridge between `bf_survey_export` (the PDFs of a survey) and `bf_survey_sign`
(a Signature question signed in the survey itself). It installs itself when
both modules are installed.

## Why

`bf_survey_export` prints what a person answered. Without this bridge, a
Signature question printed only the name typed above the box: no signature,
no time of signing, and nothing to say whether the answers on the page are
still the ones that were signed.

## What it prints

**Export answers (PDF)**, on a response:

- the signature image, as signed with the pad (drawn, typed in a handwriting
  font, or uploaded);
- under it, the signer's name and the time of signing, in UTC (which is
  authoritative) and in the local time of `bf_sign.certificate_tz`, as on a
  `bf_sign` certificate;
- under the header, a warning when:
  - the answers were changed after the response was signed and submitted
    (the fingerprint taken at submission no longer matches), including when
    the signature line itself was removed; an image replaced alone does not
    get this warning, only the next one;
  - the signature image is no longer the one that was given (replaced
    afterwards), or cannot be found (erased, or its file missing from the
    filestore, which is not called a change): the image is then not printed;
  - a mandatory Signature question shown to the respondent has no signature
    (left out, skipped, or one of several), once the response is submitted;
  - the response was signed but not sealed when it was submitted (a live
    session closed by its host, a state written directly): a later change
    would not be detected;
  - the response is signed but not submitted yet, including when its
    signature image was replaced since (its status then says "Changed after
    signing", and the warnings above say what changed);
  - the response is a test response.

A name typed while the question was still a text question (before it was
converted to a Signature question) is printed as the text it is, marked as
not signed.

## What the warning covers

The warning covers what was recorded: the answers given and the signature.
It does not cover the wording of the questions and choices: the fingerprint
holds which choice was ticked, not its text, so a title or a choice reworded
after signing is printed as it reads now, without a warning.
Nor does it cover the header: the respondent, the organisation and the date
of submission are read from the response as it is now, and so is the flag
that marks a test response.

The fingerprint is keyed with bf_survey_sign's own key, which a copy of the
database keeps (the database manager's "copy", a restore as a copy):
changing or deleting that key makes every signed response read as changed,
and its PDF say that the answers were changed.

**Export questions (PDF)**, on the survey: a Signature question gets a box to
sign in, with the name field above it when the question asks for the signer's
name, under its own label.

## What it does not print

The IP address, the browser, the fingerprint of the image and the fingerprint
of the answers stay in Odoo, on the response and its answer line. The PDF is
often handed to the respondent's organisation or to a partner; the trail is
there for whoever needs to check a signature in Odoo.

## Rights

Nothing changes: the PDF is read as the person who prints it. Whoever can open
the response can print it, signature included; whoever cannot gets Odoo's
access error.

## License

Business Source License 1.1 (see `LICENSE`), like `bf_survey_sign`. Change
date: 2030-12-03, then LGPL-3.0-or-later.
