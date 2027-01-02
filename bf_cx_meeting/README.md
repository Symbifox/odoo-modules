# bf_cx_meeting: post-report feedback

Auto-installs when both `bf_cx` and `bf_meeting` are installed. When a
meeting report is sent to the client, sends a 3-emoji feedback request
(rating module) to the project partner. Opt-in
(`bf_cx.meeting_feedback`, off by default) with the solicitation
guardrails applied: the per-contact anti-oversolicitation cooldown, plus a
per-meeting flag (`bf_cx_feedback_requested`) so that resending a report
does not trigger a second request.

## Who is asked, and when (v18.0.1.6.0)

The request no longer leaves at the moment of sending. A report sent **by Odoo** (direct send,
automatic send after review, email wizard) queues one feedback request in the follow-up queue of
`bf_meeting` (18.0.3.85.0), due 24 hours later. A report declared sent by hand, dragged to "Sent"
or written over RPC queues nothing.

When the request comes due, it goes to **each recipient of the report who belongs to the
project's client** (same commercial entity) and has an email: one rating request per person, in
their language (`bf_cx_rating_partner_id`), never to the client company itself. A person already
asked something else about the same meeting is not asked again, and a report already followed
up asks nothing more. The anti-oversolicitation cooldown of `bf_cx` still applies per contact,
and `bf_cx.meeting_feedback` stays the global switch. The email template (`noupdate`) now
addresses the person asked; a migration updates it.

## Who is asked (v18.0.1.5.0)

Both send paths count: the direct send and the email wizard
(`action_send_report`), which until this version asked nobody. In both, the
request goes out only if the report reached the client: one of its recipients
belongs to the same commercial entity as the project's client. A report sent to
the team alone asks nobody.

## Email layout (v18.0.1.4.1)

The feedback email carries its content only (title, text, the three smileys, the
unsubscribe link); the common layout `bf_onboarding_base.bf_mail_layout` (replaced by
`bluefox_branding`'s own layout when that module is installed) dresses it at send time.
It requires `bf_cx` 18.0.1.14.1 or later, which makes `rating_send_request` use the
template's layout instead of the core's light layout. The template is `noupdate`: on
upgrade an `end-` migration cuts the old shell out of every stored language, keeping a
local edit of the text, and leaves a template it cannot read untouched. A `pre-`
migration refuses the upgrade when `bf_cx` 18.0.1.14.1 or the common layout is missing.

## Languages (v18.0.1.3.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The feedback email is written in English in the template and its French ships in the catalogue. It is rendered in the contact's language, or the company's when the contact has none. On upgrade, a template that still holds the delivered French switches its English source; a template edited by hand is left as it is.
