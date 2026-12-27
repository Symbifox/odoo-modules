# Calendar: guests' consent to recording (`bf_calendar_privacy`)

Bridge between `bf_calendar_invite` and `privacy_consent`, installed by itself
(`auto_install`) when both are present. On an existing database, `auto_install`
does not install anything by itself: run `-i bf_calendar_privacy`.

## Why

Consent to recording was only asked of people who book through the appointment
pages. The guests of an ordinary calendar meeting were never asked anything.

In Canada, recording requires the consent of a single party. Asking the other
parties is a courtesy, and Quebec's Law 25 requires informing people of the
collection. So the module informs and offers to decline, and never blocks
anything: declining means "no recording", never "no meeting".

## What it does

1. **On each outside guest's invitation page** (`/calendar/meeting/view?token=…`,
   the token being the guest's own), a block asks whether they agree to the
   recording, with the purpose's plain-language summary under "Details". The
   answer goes to the consent register with its evidence (address, browser,
   notice version), exactly as an answer given on the consent's public page.
   A pending request is answered, never duplicated.
2. **Two days before the meeting** (organizer's calendar day), the
   `privacy_consent` request email goes to each outside guest who has not
   answered yet: one email per person, each with their own link. A guest invited
   to two meetings gets one request. Switch:
   `bf_calendar_privacy.consent_auto_request` (system parameter), **off by
   default**.

## Who is concerned

- Meetings the organization holds itself, organized by an active internal user. Its
  guests may be someone else's otherwise, so these are excluded: an invitation
  RECEIVED (recognized by `bf_calendar_invite`: by email, or accepted in a
  calendar app and stored with its outside organizer), a meeting imported by a
  calendar sync whose organizer the sync did not read or is not the internal
  organizer itself (`x_sync_organizer`, read by `calendar_nextcloud_sync` from
  18.0.2.33.0), and any meeting whose organizer is missing, OdooBot, a portal
  user or an archived user. Cancelled and past meetings are excluded.
- Outside guests only (`_bf_outside_guests`), who have not declined and have an
  email address.
- Nobody is asked again once they answered (valid consent, refusal,
  withdrawal) or while a request is pending. The recording consent is general:
  an answer stands for later meetings. Only the latest answer counts: a consent
  that expired, ran out or was withdrawn without a refusal is asked again, even
  after an older refusal.
- The reminder honours contact preferences: "do not contact", service emails
  refused, and the global blacklist when no preference record exists.

## Known limits

- The invitation page's token is the guest's identity: whoever holds it answers
  for them, as for core's Accept and Decline. A forwarded invitation hands that
  to someone else, unless they are signed in as another user (`auth="calendar"`
  refuses them, as core does).
- Many invitations are not sent by Odoo. A meeting created in Teams, or
  imported from Nextcloud or Google before the sync read the organizer, gets
  neither the page nor the two-day request: it cannot be told apart from an
  invitation received. Create the meeting in Odoo for its guests to be asked.
- The request goes through `privacy_consent`, which opens a silent portal
  account for a guest who has none. When the address is already another
  contact's login, no account is opened; the emailed link is enough to answer.
- An SMTP failure does not raise: `privacy_consent` writes it on the consent's
  chatter and the request stays pending, so it is not re-sent by itself.
- Meetings without a calendar event (impromptu calls) cannot be asked ahead.

## Notice mode (18.0.1.2.0)

A per-company setting, **Settings > Calendar > Recording of meetings > Consent
mode**, switches from asking (the behaviour above, the default) to informing:

- The invitation carries the text of the sealed recording notice, in the
  guest's language, and a personal link to refuse. The text is read from the
  current `privacy.notice.version` of the `recording` purpose: two parts are
  expected in its body, `<section class="bf-notice-invitation" lang="..">` and
  `<section class="bf-notice-refusal" lang="..">`. No mail template is written:
  the block is added when the invitation is posted, and rebuilt for each
  recipient when it is sent.
- The invitation page shows the refusal conditions and two choices (no meeting
  report, or a meeting report written by hand). A click records a refused
  consent with the choice, the proof of the request and the version shown. The
  guest may change the choice, or agree after all (an express consent).
- When the invitation is sent, the guest's line keeps the date, the version and
  the language shown. Once the meeting has started, a guest who was informed
  before, did not decline and did not refuse gets an implied consent
  (`_privacy_grant_implied`), dated from the start of the meeting.
- `calendar.event.bf_recording_blocked` and `bf_recording_refusal_details` say
  whether an external guest's latest word is a refusal, of the recording or of
  the transcription. `bf_recording_block_lookup(event_id, talk_token, start,
  stop, emails)` answers the same question over XML-RPC, for internal users.
- The organizer gets an internal notification when a guest refuses, a banner on
  the meeting form, a reminder in the hour before the meeting, and a button to
  record a refusal said aloud.

The mode stays off, without an error, until the company's setting is on, the
current notice version carries both parts, and the `recording` purpose does not
require an express opt-in. The settings page says which of these is missing.

Limits of the mode: an invitation that Odoo does not send (a meeting created in
Nextcloud or elsewhere) carries no notice, so its guests get no trace and no
implied consent; the banner names them. A refusal of the transcription alone
blocks the meeting, and the page's "I agree" then only lifts the refusal of the
recording.
