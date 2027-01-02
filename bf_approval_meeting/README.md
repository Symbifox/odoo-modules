# Approvals - Meeting notes

Lets the participants of a meeting, outside guests included, approve its notes.
It is installed automatically when Approvals (`bf_approval`) and Meetings
(`bf_meeting`) are both installed.

## What it does

**"Request approval from participants" on meeting notes.** The button opens an
approval request as a draft, with:

- the people who attended, every answer required; people marked absent or
  excused are left out, and so is the person asking. When no attendance was
  recorded at all, the named participants are used;
- the notes as a PDF, in the language the notes are sent in, which the request
  fingerprints when it is sent.

Review the approvers, choose how outside guests answer, then send. Clicking the
button again reopens the same draft, with the PDF made anew from the current
notes. Outside guests answer through their
personal link, or by signing if Approvals - Signature is installed.

**Everyone answers on the same text.** The PDF is fingerprinted when the
request is sent. Notes corrected afterwards need a new round: click the button
again once the request is closed; the new request takes the same people, and
answers a request for changes.

**Follow-up.** A button on the notes shows where their approval stands and
opens their requests. The notes' thread records when the request is sent,
approved, closed with changes requested or cancelled.

## What it does not change

- Sending the notes is not held back by the approval: sending them to the
  participants for comments is a normal step. The approval is a record of
  agreement, not a gate.

## Changelog

- **18.0.1.1.0**: an approval request sent for a report (not a draft, not cancelled) counts among
  the report's solicitations. The follow-up queue of `bf_meeting` 18.0.3.85.0 therefore does not
  also ask the same person for feedback about the same meeting.

## Requirements

- `bf_approval` and `bf_meeting`.

## License

Business Source License 1.1, see `LICENSE`. You may run it for your own
internal business operations; providing it to third parties as a hosted,
managed or resold service requires a written agreement. This version converts
to LGPL-3.0-or-later on 2029-01-01.
