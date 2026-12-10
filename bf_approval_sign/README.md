# Approvals - Signature

Lets outside guests answer an approval request by signing the document with
Sign. It is installed automatically when Approvals (`bf_approval`) and Sign
(`bf_sign`) are both installed.

## What it does

**A choice per request.** On an approval request, "How approvers answer"
offers:

- *Approve or request changes*: outside guests use the light page of
  Approvals (the default);
- *Outside guests sign the document*: each outside guest signs the attached
  PDF with Sign.

Colleagues answer in Odoo either way, from their activity. The choice is fixed
when the request is sent. Signing needs a PDF attached to the request: the
request is refused at sending otherwise.

**One signature request per outside guest.** When the approval request is
sent, each outside guest receives their own signature request, on the PDF
fingerprinted at sending, from Sign's usual email. "Ask outside guests for a
code" and "Remind outside guests" carry over to the signature request.

- Signing approves their line. The thread says so with the fingerprint
  (SHA-256) of the signed document. The signed PDF and its certificate stay
  with the signature request, in Sign: they are not copied to the approval
  request's thread, where every approver would read the guest's address and IP
  address (on the certificate), and where the requester could replace or
  delete them.
- Declining to sign records a request for changes, with the reason given (or
  "Declined to sign, without giving a reason"). The refusal stays on that
  person's line: Sign cancels only that person's signature request, and the
  others still answer.

**Follow-up.** The approvers list shows each guest's signature request and its
status. "Send the link again" sends the signature request again (Sign allows
one reminder an hour; with several guests, nothing goes out if one of them was
just reminded). If the contact's address was corrected, an approvals manager
sends a new signature request to the new address, and the old one is
cancelled. If the signature request expired or was cancelled in Sign, "Send
the link again" sends a new one.

An hourly job, "Approvals: follow outside guests' signatures":

- records a signature or a refusal that Sign completed but that the approval
  request missed (two guests signing at the same moment can make the first
  attempt fail), with the same guards;
- tells the requester once, by a note and an activity, when a signature
  request expired or was cancelled in Sign without an answer.

**What cancels a signature request.** Cancelling the approval request, closing
it while an optional guest has not signed, removing an approver, or replacing
them with someone else.

## Guards

- The signature requests are created by the system, not by the requester: a
  requester who is a plain Sign user cannot open them, nor reveal the signing
  link.
- A signature counts only if it is the very signature request the line sent,
  left as it was sent: one signer, the approver, at the address the request
  was sent to, on the document fingerprinted when the approval request was
  sent; its link never revealed and the request never reset to draft in Sign
  (pads and the code only change in draft); and, when the request asks for a
  code, the code was used.
  The approval request must still wait for that answer. Otherwise the thread
  says the signature is "not counted", and the line still waits. A Sign
  manager therefore cannot answer in the guest's place, whether by revealing
  the link, or by reopening the signature request to change the signer, the
  address, the code or the file.
- A signature request made by hand towards an approval request is not
  counted either, and the thread says so.
- The personal link of Approvals does not open a line that answers by
  signature, and no reminder of Approvals goes to it: Sign sends its own.
- Only the system writes which signature request belongs to a line.

## Requirements

- `bf_approval` 18.0.1.1.0 or later (the outside-guest channel hooks).
- `bf_sign` 18.0.3.32.0 or later.

## Not yet

- Colleagues do not sign: they answer in Odoo.
- Sign's emails are written in the language of whoever created the signature
  request, here the system (French by default), not in the guest's language as
  the emails of Approvals are.
- The guest signs without a placed signature pad: the signature is recorded on
  the certificate appended to the signed PDF, always appended here even when
  Sign is set not to append it.

## License

Business Source License 1.1, see `LICENSE`. You may run it for your own
internal business operations; providing it to third parties as a hosted,
managed or resold service requires a written agreement. This version converts
to LGPL-3.0-or-later on 2030-12-10.
