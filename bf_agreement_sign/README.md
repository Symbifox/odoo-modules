# Service agreements signed with bf_sign (`bf_agreement_sign`)

A bridge between Service agreements (`bf_agreement`) and Electronic signature
(`bf_sign`). It installs itself when both are installed.

## What it adds

- **Send for signature** on a draft agreement. It runs the same checks as
  « Mark as sent » (clauses or a prepared PDF, no merge field left without a
  value), marks the agreement sent and opens the signature request. The
  document is the prepared PDF when one is attached, otherwise the printed
  agreement.
- The signer offered is the client's signatory, or the client when there is
  none.
- When every signer has signed, the agreement becomes **signed** by itself,
  dated from the signature. It is not put in force: that stays a decision,
  since it arms the obligations and fills the project's hours.
- A refusal is recorded on the agreement, which stays sent. The signature
  notices go to the agreement's responsible person.
- Agreement users get the right to use Electronic signature. Uninstalling the
  bridge takes that right back from the group; users already in the signature
  group stay in it.

## Not in this version

- The firm's own signature: only the client's signatory is invited, and the
  firm's block of the printed agreement is signed by hand.
