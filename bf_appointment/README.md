# Symbifox Appointment (`bf_appointment`)

Public self-service booking pages, extending the Symbifox booking core
([`bf_booking`](../bf_booking)).

## Features

- **Public booking pages** per booking type, with slots computed from resource
  availability.
- **Client portal**: self-service confirmation, rescheduling and cancellation.
- **The assigned person keeps their answer.** The assigned person is the organizer
  of the calendar event, and Odoo resets the organizer to *needs action* whenever
  someone else writes the event's time, even unchanged. Saving a booking no longer
  sends the time to an event that already has the same slot (same start, same
  duration to the hundredth of an hour). A person chosen by hand is added as
  *accepted* and keeps their own answer; a real move still asks them again, and
  automatic assignment still leaves them to answer. After *Schedule* on a slot
  that does not fall on the minute (20 minutes), the event keeps the end drawn in
  the calendar while the client's `.ics` carries the booking's end, 12 s earlier.
  Since 18.0.3.3.5 (with `bf_booking` 18.0.2.2.7) the booking's end is on the
  minute too, so the event and the `.ics` give the same end.
- **The person who is no longer assigned leaves the event.** When the assigned
  person changes (combination rewritten, or automatic assignment picking someone
  else), the former one is removed from the calendar event, so it no longer sits
  in their agenda or their notices. In K-of-N only the retained resources count.
  They stay if they are also the requester, a guest or the organizer; an attendee
  added by hand stays unless they were also engaged by the booking. An event
  moved in the calendar catches up at the next save of the booking. Limit: when
  the new combination has several people, the former organizer stays organizer,
  hence attendee. Requires `bf_booking` 18.0.2.2.7.
- **A manager's override holds after the fact, not on creation.** A booking
  manager may place a booking outside the offered hours or on a taken slot by
  changing its time on the form or dragging it in the calendar. A single API call
  that creates several booking events is now checked once the whole batch is in
  place: two events at the same time for the same person no longer go through. A
  batch import of dated bookings, in automatic assignment and at the same time, is
  refused as a whole; two separate calls still go through. Writing the time of
  several bookings at once keeps the override (it is a move). A booking the manager
  placed on a taken slot can be saved again (add a participant, rename it); it was
  refused since 18.0.3.3.3, even to the manager. Confirming it is still refused.
- **Cancelling keeps the calendar entry.** A cancelled booking used to have its
  `calendar.event` deleted, and the reason was real: an event left behind kept
  blocking the slot, so the same resource combination answered "no availability"
  on a slot nobody was using. `show_as` settles that on its own — the slot
  generator counts an event as busy only when it is marked busy — so the event
  now stays where it is, struck through and marked Available. Measured on a real
  calendar before the change: *every* cancelled booking had lost its event,
  without exception, so the agenda kept no trace of a slot that had been held
  and then fell through.

  Cancelling from the backend also offers the **cancellation notice**. The
  branded message has always existed, but only the public confirmation page ever
  sent it: a booking cancelled from Odoo told nobody, and the person who did not
  show up was the one who never heard. The dialog asks first, unticked by
  default, and names the address that would be written to — a booking is
  cancelled both because a client phoned to move it (tell them) and because it
  was a duplicate or a test (do not). The organiser's own copy is a separate
  tick, off by default, since from the backend the organiser is usually the one
  cancelling.
- **Personal booking links** ("one-time booking"): generate a private link for
  one recipient, with an optional expiry and single-use lock. The link is not
  listed anywhere public. A link that has expired or has already been used says
  so on a proper page instead of silently redirecting. **A recipient who books
  through the public page instead of following their link resumes that link**
  rather than opening a second booking beside it: the title the organiser wrote
  stays, and no orphan link is left behind to produce a second meeting. This
  matters because a personal link never travels alone — the same email usually
  carries a generic booking link in the signature.
- **Additional guests, with the requester's confirmation.** The public form can
  offer an "other guests" field. Nothing is sent to those addresses until the
  requester confirms from their own inbox, so the form cannot be used as a
  relay. No contact record is created before that confirmation.
- **Quick link creation** from the email composer (insert into the message, or
  show it below the body ready to copy) and from a contact form. Both buttons
  reopen the composer on the draft you were writing: an action opened with
  `target: "new"` from inside a dialog *replaces* it rather than stacking on
  top, so anything else closes the email you are composing.
- **"Resend invitations"** on a booking sends the branded confirmation again —
  same template, same `.ics`, in each reader's language and time zone. It
  replaces the generic portal *Share* button, which mailed clients "X invited
  you to access the resource booking": the raw model name, no date, no
  attachment. `_bf_resend_invitations()` is the extension point for bookings
  with several recipients, such as an availability poll.
- **SMS reminders.** Each scheduled email can carry a channel — e-mail, SMS,
  or both — with its own short body. The body is screened against the GSM-7
  alphabet and a 150-septet budget when it is written, not when it is sent,
  because a carrier refusal comes back as a bare failure long after the
  author has moved on. E-mail is the fallback on every failure path: no
  number on file, a refused message, or the per-run budget running out. A
  reminder is never silently dropped. Requires an SMS transport module; the
  import is soft, so the channel simply never fires without one.
- **One bad booking no longer takes the run down.** The reminder cron isolates
  each booking: a write that raises — a scheduling constraint of the booking core, say — is
  caught and logged for that booking alone, instead of escaping the loop and
  stopping reminders for everybody. And a "X hours before" reminder is bounded
  on both sides, so booking inside its own window no longer fires it within the
  minute, and a catch-up run after an outage does not replay "reminder:
  tomorrow" two hours before the meeting.
- **Optional organization field** on the public form, per booking type (off
  by default), stored as the booker's company name.
- **Consent checked on every path that creates a booking**, not only on the
  public intake form (`privacy_consent`). A booking can also be created from a
  personal link, from another module, or by hand in the back office, and none
  of those goes through the intake form. Where there is a page to ask on, the
  question is asked in place: the slot-confirmation dialog carries the consent
  the booking type requires, and carries nothing at all when it is already on
  file. Where there is no page — a poll closing itself, a back-office entry —
  the request goes out by email instead, with its own public reply link.
  Consent and its evidence are written by a single writer, so the record made
  from a personal link is the record made from the public form.
  - A missing consent never blocks the appointment. It blocks the recording.
    A refusal is an answer: it is stored, it is never asked again, and it does
    not cancel the meeting.
  - The consent state of each booking (on file, requested, refused, missing)
    is shown on the record, in the list and in the search filters, so bookings
    that are not covered can be found rather than discovered.
  - **Automatic consent request emails are off by default.** That path writes
    to a client with no human in the loop, on a plain confirmation, so it is
    opened deliberately per database with the `bf_appointment.consent_auto_request`
    system parameter. Asking in place and the consent state do not depend on
    it; neither sends anything.
- **Visitor time zone.** Slot times follow the browser's own zone, then the
  booking type's display window, then the company calendar — the contact record
  is read last, because that field is rarely filled in by the person it
  describes. The detected zone is stored on the booking, so the picker, the
  confirmation page, the emails and the `.ics` all state the same hour.
- **Visitor language.** A booker without an explicit language choice is sent
  once to their own language on the public pages, and the contact record is
  stamped with it at creation, so later correspondence keeps that language. An
  explicit choice always wins over a browser header.
- **Automatic task/project creation** at booking time.
- **Branded emails** with per-company header, brand colours and footer.
- **Portal home tile.** The Bookings tile on the customer portal home carries the
  app's own icon, served at 64 × 64 like its neighbours (v18.0.2.54.2).
- **Onboarding wizard** (`bf_onboarding_base`) to configure booking types.
- **Several people on one slot.** A booking type can declare how many bookings a
  single slot accepts (`slot_capacity`, v18.0.2.59.0). At the default of 1 the
  availability engine behaves exactly as before; above it, the slot stays on
  offer until the cap is reached, which is what an open house or a group intake
  needs. Taking a slot on such a type locks the type row for the duration of the
  write, so two visitors reading "two of three taken" at the same moment cannot
  both get in.
- **Satellite surface.** `_bf_candidate_slots()` accepts a `combination`
  argument (v18.0.2.59.0), so a companion module that publishes one page per
  bookable object answers with that object's availability rather than the union
  of every combination on the type.
- **Extra links, placed by a satellite.** `bf_extra_links()` returns a list of
  `{label, url, help}` and is empty here (v18.0.2.60.0); a companion module
  overrides it, and all four surfaces the booker sees render the result — the
  confirmation email and the four reminders, the public booking page, the
  description of the `.ics`, and the calendar event's own description. The
  method lives in this module rather than in the satellite on purpose: the mail
  templates call it from their `body_html`, so on a tenant without a satellite
  a missing method would raise while rendering and the booker would receive no
  confirmation at all. An empty fallback is the only safe shape. Both entry
  points are public (no leading underscore) because the QWeb of a `mail.template`
  is sandboxed and refuses to call a private method — it renders
  `'NoneType' object is not callable` rather than an error you can read.
- **"Reschedule this appointment" link** (v18.0.2.61.0). The module now fills
  `bf_extra_links()` itself with a link to the booking's own slot page, so the
  booker moves the appointment instead of cancelling and booking again. The link
  is offered only when rescheduling actually works (`bf_can_reschedule()`): the
  booking is not cancelled, its time is still ahead, the type's modification lock
  (`modification_lock_hours`) has not passed, and the link still opens the slot
  picker. It withdraws itself when the lock falls, with no setting to maintain. A
  missing access token is generated before the URL is written, so the link never
  leads to a 404.
- **A move is not announced as a new booking** (v18.0.2.61.0). When the booker
  picks a new time from their personal link, they receive the before/after change
  notice of `bf_calendar_invite` (soft dependency; without it, the usual
  confirmation is sent as before), and the organizer receives a dedicated
  **"Rescheduled"** email showing the previous time, instead of "New booking" for
  a meeting that already existed.
- **Staff can move a booking from the calendar or from the booking form**
  (v18.0.2.62.0), and both behave the same. Moving a booking outside the hours
  offered to clients used to fail with "Cannot schedule these bookings because
  no resources are selected for them": automatic assignment found no free
  resource at the new time, cleared the one in place, and the check then
  refused a booking with no resource. The resource now stays in place. An
  appointment manager (`bf_booking.group_manager`) can place the meeting
  anywhere; anyone else is refused with the real reason, in their language.
  The override applies to moves only: creating a booking outside the offered
  hours is still refused, even for a manager, and the public booking pages stay
  strict.
- **"Appointment" button on the calendar event.** A calendar event that holds a
  booking opens it from its smart-button area, cancelled bookings included.
- **One H1 on the public booking page** (v18.0.2.62.2): "Book a meeting" is the
  page heading, kept at its previous size.
- **Bounded rate limiter on the public forms** (v18.0.2.64.0). Past 10,000
  tracked addresses the limiter used to clear every bucket, which let a source
  erase its own block by cycling addresses. It now drops expired keys first, then
  the lightest ones; a blocked key goes last.
- **Emails go through the shared mail layout** (v18.0.2.64.0), see below.

## Emails and the shared mail layout

The fifteen booking emails (acknowledgement, confirmation, reminders, follow-ups,
cancellation, organizer notices, guest emails) carry only their content: the shared
mail layout (`bf_onboarding_base.bf_mail_layout`, which `bluefox_branding` replaces
with its own when installed) dresses them with the logo, colours and footer of the
booking type's company. A booking and a guest have no `company_id`, so
`_mail_get_companies` names the booking type's company. Accents in the content, and
the extra-link buttons, use the company brand colours (`report_brand_*`), like the
layout. The contact sentence reads `res.company.bf_appointment_contact()`, which
skips the placeholder defaults (`service@example.com`, `555-555-5555`) for the
company's own email and phone, and hides the sentence when there is nothing to cite.
Footer notes that are not branding ("Notification interne", "Invitation transmise
via…") stay at the end of the content.

⚠️ The privacy and terms links now come from the layout footer, that is from the
company's brand settings (`brand_privacy_url`, `brand_terms_url` in
`bluefox_branding`). The appointment-specific URLs are no longer read by the
emails: copy them there if your company relied on them.

The templates are `noupdate`: migration 18.0.2.64.0 strips every stored language
with the same tool as the source, all or nothing per template, and leaves a body
rebuilt by hand as it is. "Rendez-vous : Rappel (ancien)" is unused and left
untouched.

## Meetings open without the Bookings group (18.0.2.64.2)

The former booking core (OCA `resource_booking`) put `resource_booking_ids` on the meeting form
without restricting it to a group. The web client reads every field of a view,
invisible ones included, so an internal user without the Bookings group got an
access error when opening any saved meeting. The field is now restricted to that
group (`views/calendar_event_booking_access.xml`).

## Meeting title, token pages and guests (18.0.2.65.0)

Every booking email names the meeting by its full title, the one the organizer's
calendar shows and the attached .ics carries: `resource.booking.bf_title()` (the
booking name, else the calendar event name, else the generated "Type - Organisation
x Brand"). It is the subject of the sixteen templates and the "Rencontre" row of
their body, in place of the booking type name ("Rencontre flexible"), which said
neither which meeting it was nor with whom. The .ics summary and description use
the same title.

The pages reached by the booking token (pick-a-time, confirmation, cancel, guests,
their page title, which a link preview shows when a booking link is pasted, and the
portal breadcrumb above them) and the Nextcloud Talk room name use
`bf_page_title()` instead. The public form
finds the contact by the email address typed, with no proof that the visitor owns
it, and sends the browser straight to the token pages: the full title, built on
the organisation of that contact, would show it to anyone who knows an address. A
booking made on the public form therefore stores `bf_public_title`, built on what
the visitor typed only (the typed company when the type collects it, else the
typed name), and those pages show it. The calendar, the emails (sent to the
address) and the .ics keep the full title. Personal links and bookings made by the
team have no public title: their pages show the full title. Bookings made before
2.65 without a source (the public form, but also bookings made by the team in the
backend) get the booking type name, as their pages showed it. Token
pages answer with `X-Robots-Tag: noindex, nofollow`; the landing and booking type
pages stay indexable. Both methods are `api.private`: templates call them, RPC
cannot.

The templates are `noupdate`: migration 18.0.2.65.0 rewrites every stored language,
replacing only the type-name expression and the label of the row that shows it, so
a subject or body customised on a tenant keeps its wording. A body's language is
read from its content, not its key ("Meeting" when it holds no French). Templates
created by hand, without an xmlid of this module, are left untouched.

The guest invitation goes to an address typed by the booker: it carries
`bf_page_title()` too.

Guests are confirmed with a key, not with the booking token alone. The public form
hands the token to the browser on the typed address only, so up to 2.64.2 anyone
could type someone else's address, add guests and send them invitations. The
confirmation request, sent to the booker's address, now carries
`bf_guest_key()` (an HMAC of the booking id with the database secret, nothing
stored), and `/guests/confirm` and `/guests/decline` check it in constant time on
GET and POST. Without it nothing changes and a neutral page says nothing about the
booking. Migration 18.0.2.65.0 adds the key to both links of the stored template
(left as is, with a warning, when it was customised) and marks the pending guests
whose request was already sent (`bf_confirm_by_token`): their old link keeps
working until the meeting ends, and no guest created later is ever marked.

The booking token also opened the portal of the former core
(`/my/bookings/<id>?access_token=…`), which has none of the guards of the token
pages: it shows the full title and the participants as they are in the address
book, and its `/confirm` and `/cancel` act on a plain GET, without the link expiry
check, the on-screen consents or this module's emails. When the token is the only
thing that opens the booking to the visitor, those four routes (page, schedule,
confirm, cancel) now redirect to the matching page of this module and do nothing
else. A signed-in user who could open the booking by their own rights kept the
portal; since 18.0.3.0.0 they are redirected too (see below).

The token no longer opens the booking's message thread either: Odoo's portal
chatter routes (`/portal/chatter_init`, `/mail/chatter_fetch`, `/mail/message/post`,
reactions, attachment upload, message avatars) accept the record token, or the
`hash`/`pid` signature, and showed the name and avatar of the contact found by the
typed address, or posted under it. `resource.booking._get_thread_with_access`
ignores both: only the visitor's own access rights open the thread. A signed-in
user with access keeps the chatter; the token pages of this module show none.

No brand is built in any more: the `appointment_brand_*` fields of the company have
no Blue Fox default (name, logo, website, privacy and terms links, tagline), and
the .ics organizer is the company name. A company that sets nothing sends under
its own name. Values already stored on a database are not changed. The booking
type description takes the site's text color instead of a forced white, which was
invisible on a light site, and the portal breadcrumb says "Rendez-vous" in French.

## Privacy: purpose, retention and anonymization (18.0.2.66.0)

The module already depended on `privacy_consent` for the two consents of the
public form (recording, newsletter). The booking itself was declared nowhere.

- **Purpose** "Prise de rendez-vous" (`appointment_booking`) in the record of
  processing, with a plain-language summary. No consent is asked: organizing the
  meeting the person just requested is the reason for the collection.
- **Retention rule RDV-001**: 3 years after the end of the meeting, then
  anonymization. Intake answers and guests follow the same deadline. A request
  never placed on the calendar counts from its creation. The duration is **read
  on the rule**: changing RDV-001 changes the cron, archiving it stops it, and a
  zero duration is refused.
- **Anonymization**, applied every night by the cron "Rendez-vous :
  anonymisation des réservations échues (RDV-001)", one booking at a time, each
  committed on its own:
  - what satellites copied is removed first, through the hook
    `_bf_privacy_anonymize_extra()` (the agenda's seeded topic and requester in
    `bf_appointment_meeting`, the originating poll in `bf_appointment_poll`);
  - intake answers and guests are deleted, with the emails sent to guests;
  - attendees are replaced by the contact "Personne anonymisée" (the field is
    required by the booking core), which takes over the requester's response, so a
    confirmed booking stays confirmed;
  - title, description, cancellation reason, video link, tokens and source are
    cleared, and the location goes back to the type's (an in-person booking
    without a fixed place carried the address the requester typed);
  - the chatter of the booking and of its calendar event (emails, notes,
    tracking), their attachments, ratings, activities, followers and email
    tracking are deleted;
  - the calendar event loses its external attendees, description, locations and
    the "before" values kept by `bf_calendar_invite`;
  - the Nextcloud or Google copy of the event receives the anonymized version
    (only a copy already pushed: nothing is created remotely), and the booking's
    own Nextcloud Talk room is renamed (never the shared fallback room);
  - classifications of the booking are archived and lose the old title.
  Type, organizer, resources, date, duration and state remain for statistics.
  Writes run without tracking, notification or `bf_calendar_invite` baseline, so
  the old name is not written back anywhere and no invitation goes out. Outbound
  calls come after the database writes and raise on failure: the booking is then
  left intact and retried the next night.
  Each anonymization writes a **partial** entry in the destruction register
  (method "anonymize", the removed fields named in `res_field`), with no trace of
  the old name, and the list of what is not covered.
- **Not covered**, and said in each register entry: the contact records of the
  requester, confirmed guests and poll participants, and their consents (own
  regimes; a consent names the booking number); the meeting record and agenda
  (rule RENC-001), except what satellites remove; linked visits and outreach
  touches; the Talk conversation, its messages and guests (the room is only
  renamed); the video short link; event tags; Nextcloud and Google trash and
  history; backups until they rotate; copies of emails in mailboxes; SMS logs at
  the provider.
- A **destruction campaign** or **destruction request** cannot anonymize a
  booking: the generic method archives it without removing anything and the
  register would say "anonymization", so the campaign refuses and the request
  lists the booking as not destroyed, with the reason. "Delete" goes to the base
  as usual.
- `bf_privacy_anonymized_at` is set only by the anonymization, which runs as
  superuser (refused by hand, by RPC even with a forged context, and at
  creation). The contact "Personne anonymisée" cannot be deleted, archived or
  merged.
- `resource.booking` is **classifiable** (`_privacy_classifiable_models()`). Its
  answers and guests are not: they cascade from the booking, and a
  classification on the booking covers them.
- **Personal-information category per intake question**, chosen when the
  question is configured. "Email" and "Phone" fields are pre-filled with
  "Identification"; every other question stays empty until someone chooses,
  since a label is not enough to guess. The booking type shows how many
  questions have no category, and how many collect sensitive information.

## Resources and schedules editable without the Bookings group (18.0.2.66.1)

The booking core checks, whenever a resource's schedule, time
zone, type or linked user changes (and whenever a working schedule's hours or
time zone change), that no scheduled booking falls outside its availability. It
searched the bookings as the current user, so a user without a Bookings group
had no read access and got an access error: creating an employee, changing a
resource's time zone or schedule, or creating a company failed for an HR
manager or a second administrator. The administrator and OdooBot never saw it,
since they are made Bookings managers on install.

The check (`_check_bookings_scheduling` on `resource.resource` and
`resource.calendar`) now runs in full as superuser, on every booking concerned,
not only on those the user can see. A real conflict is still refused. The
refusal names the conflicting bookings (their customer and subject) only to a
user who can read all of them; anyone else gets a generic message asking an
appointment manager to move them first.

## Rescheduling keeps the video room (18.0.2.66.2)

When a customer moves their appointment from the personal link, the booking now
keeps its Nextcloud Talk room: the link they already received stays valid, and
the room is renamed to the new date and time. Before this version every
confirmation created a new room, so successive emails pointed to different
rooms for the same meeting.

A new room is created only when the old one cannot be reused:

- Nextcloud answers that the room no longer exists (404);
- the booking was on the generic fallback room, or on a fixed link of any
  appointment type (a shared room is never renamed);
- another booking carries the same room (rooms are compared by token);
- the host changes, for appointment types with several hosts: the room
  remembers the host it was created for (`video_room_host_id`) and its
  moderators belong to that host. A migration fills this field on existing
  bookings with their current organizer.

If the customer's link is the per-booking Shlink short URL, the short URL stays
the link and is repointed to the new room. A rename that fails for any other
reason keeps the room and its link; only the name is stale.

Submitting the same time slot again (a double click, the back button, a page
left open) no longer does anything: no new room, no second confirmation to the
customer, no second "new booking" email to the organizer. Consent boxes ticked
on that page are still recorded, without any emailed request.

Known limit: a booking moved from the back office keeps its room but the room
is not renamed.

## Personal booking links, listed (18.0.2.68.0)

A personal booking link **is** a pending booking carrying its own token: the
wizard writes the meeting title on that record, not on the booking type. The
mechanism had existed for a while and nothing listed it, so an open link could
only be read one record at a time, by whoever knew which one to open.

A *Personal booking links* menu now sits under *Bookings*, next to the wizard
that creates them, and opens on the links that are **asleep**: pending, no slot
chosen.

The other states live in a **single filter group** (*Active link*, *Link already
used*, *Expired link*, *Booking taken, link still open*, *Cancelled*): ticking
them **adds** them to what is shown, and dropping the "Still open" facet leaves
the chosen state alone. Separate filters would be intersected, and three of them
would then return nothing at all while the screen claimed an absence.

`link_state` is computed, not stored, because it depends on the time of day; it
is searchable through `_search_link_state`, which returns a plain SQL domain, and
it is deliberately not groupable. The list offers neither creation nor deletion:
a link is made by the wizard, which sets the title, the token, the expiry and the
guests.

## Language of the token pages (18.0.2.68.1)

The pages reached from a personal link or from a booking email
(`/appointment/b/<id>/<token>/…`) carry no language prefix in their URL, and the
site's default language cannot carry one either: Odoo answers
`/fr/appointment/b/…` with a redirect back to the bare path. On those pages the
`frontend_lang` cookie set by the language selector is therefore the **only**
carrier a deliberate choice has, and it is now read **before** the browser's
`Accept-Language` header.

Before, the header overwrote the choice. A visitor on an English browser switched
to French, the page came back in English, and it came back in English on every
later visit: French was unreachable for them.

The order, from the most explicit to the weakest:

1. the **URL prefix** (`/en/appointment/b/…`);
2. the **`frontend_lang` cookie**, that is, the last click on the selector;
3. the **`Accept-Language`** header, for a first visit;
4. the site's default language, asked of `ir.http._get_default_lang()` rather
   than hardcoded, since one database can serve several sites.

Every step is validated against the languages the **site publishes**
(`res.lang._get_frontend()`, through `ir.http.get_nearest_lang()`) and not
against the languages active in the database. The two differ, and the difference
is visible: a redirect aimed at a language that is active but unpublished lands
on a 404, and a cookie naming such a language would serve a page the selector
cannot leave.

A cookie is visitor-supplied text, so it never reaches SQL: a single NUL byte in
it used to raise out of psycopg2 and turn a public page into a 500. An unreadable
cookie is now treated as an absent one.

On a site that publishes a single language there is no selector, hence no toggle
to hold, and the page comes out in that language as before. One thing does change
there, and it is not visible on the page: the language written on a **contact**
created by the public form is brought back to the languages the site publishes.
That language then decides the language of every email for the booking, and a
site that does not offer English has no reason to write to its visitors in
English.

## Attendance confirmation (18.0.2.69.2)

The 2-day and 1-day reminders carry a **Confirm my attendance** button. It
exists for an advisor who drives out to meet a client: a round trip to a meeting
nobody shows up to costs a day.

`resource.booking` gains `bf_attendance_state` (`pending`, `confirmed`,
`declined`) with `bf_attendance_confirmed_at` and `bf_attendance_declined_at`.
Both timestamps can coexist, for someone who confirmed and then withdrew: the
state decides, not the presence of a date. The state shows as a badge on the
form and the list, with three search filters kept in one filter group, so
ticking two of them adds rather than intersects.

The `GET` of `/appointment/b/<id>/<token>/attendance` decides nothing: it renders
a page with the two choices, and only the `POST` that page sends records the
answer. A link prefetched by a mail scanner would otherwise mark an attendance
"confirmed" with nobody having clicked, and the advisor would take the road on
the strength of it. A false confirmation is worth less than no answer at all.

"No answer" is not a refusal: most people never reply. The organizer is told
instead of having to guess. An `appointment.email.schedule` flagged
**`bf_only_if_unconfirmed`** is skipped once the requester has confirmed, and the
`mail_template_organizer_attendance` template, addressed to `object.user_id`,
says either "nobody has confirmed" or "X has just withdrawn". A withdrawal sends
it at once, without waiting for that schedule: it is the signal that saves the
trip.

The 2-hour and 1-hour reminders do **not** carry the button: confirming an hour
before no longer saves the trip, which is its only purpose.

The reminder templates are `noupdate`, so an upgrade rewrites neither the source
nor the other stored languages. The `18.0.2.69.0` migration inserts the call
after the `bf_extra_cta_html()` marker in each stored language, all or nothing
per template, and skips a language that already has it: a replay does not add a
second button. It also fills `bf_attendance_state` on existing bookings, as a
safety net for rows written in raw SQL.

`bf_attendance_cta_html()` and `bf_attendance_open()` are **public**, without an
underscore: the QWeb of a `mail.template`, like that of a public page, refuses to
call a prefixed method. Written private, the first gave a reminder that reached
nobody and the second broke the whole "Manage my appointment" page. The tests
render the template and the page for that reason.

## Wizards are owner-scoped (18.0.2.69.2)

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.appointment.cancel`
- `bf.appointment.onetime.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## No consent box on the booking page (18.0.2.70.0)

The purpose "Prise de rendez-vous" is declared without consent: organizing the meeting
the person asks for is the very reason for the collection. The public page nevertheless
required a checkbox ("I agree that … may keep my name, email and the information I
provide"), a consent nobody could refuse without losing the booking, which would also
blur the real consents of the form.

- The checkbox is replaced by an information notice (`#bf_privacy_notice`) that says
  what the details are used for, with the privacy-policy link.
- The server no longer requires `bf_consent`; a request without it books normally.
- The recording and newsletter consents are unchanged, and so is their evidence.

Tests: `tests/test_mention_sans_case.py` (the page carries the notice and no box; a
request without the box creates the booking).

## Register entries in the register's language (18.0.2.70.2)

Anonymising a booking writes its register entry (description, booking type, personal
information categories) in the register's language, not in the language of whoever runs
it. Category labels come from `privacy_consent`, whose source is now English; they are
read translated, so the register no longer receives English labels in a French house.

## The browser no longer decides the language (18.0.3.0.0)

When in doubt, or with nothing to go on, the site speaks its default language. Many
French speakers run an English browser, so the browser's `Accept-Language` header says
nothing reliable about the reader, and it used to send a whole booking through in
English (a bare `GET /appointment` answered 303 to `/en/appointment`, and the contact
was born `en_CA`). The three fallbacks on that header are gone: the personal-link pages
(`_apply_locale_from_request`), the language of a new contact (`_visitor_lang`) and the
redirect of the landing and type pages (`_maybe_redirect_to_visitor_lang`). Only the URL
prefix, then the `frontend_lang` cookie, decide; otherwise the site's default language.

One deliberate exception: on the links of booking emails (calendar, confirmation,
cancellation; `GET` only, with no prefix and no cookie), the language of the booker's
**contact** sends them to its prefix. The server knows that booker reads English; that is
not a doubt. Odoo itself may still redirect an English browser to `/en/…` through the
session language on some sites, so the module's tests use a robot user agent, which the
platform never redirects.

## A booking core of our own (18.0.3.0.0)

The module no longer extends OCA's `resource_booking` (AGPL-3). It now depends on
[`bf_booking`](../bf_booking), the Symbifox booking core, written for this family with
the **same models, tables, fields and XML identifiers**: existing bookings, links and
discussion threads carry over. Only the dependency and the prefix of references change
(`resource_booking.group_manager` is now `bf_booking.group_manager`). A database that
had `resource_booking` installed is renamed first; see *Upgrading from the former core*
in the `bf_booking` README, and its `tools/rename_resource_booking.sql`.

- **One portal path.** The core keeps only a minimal list and sheet under
  `/my/bookings`. This module now sends **everyone** who passes the access check on
  `/my/bookings/<id>…`, by token or by their own rights (a signed-in requester, the
  team), to the matching page of this module, minting the token after the check when it
  is missing. No portal route acts, by `GET` or otherwise.
- **One calendar identity per booking.** Every `.ics` this module sends for a booking
  carries the same `UID`, `bf-appointment-<id>@<host>`, and a `SEQUENCE` that never goes
  back (`bf_ics_sequence`, raised on every move and cancellation), so a moved meeting
  replaces the old entry in the attendee's calendar. The module also exposes that
  identity as a soft link, `calendar.event._bf_ics_identite_imposee`, for the change
  notices of `bf_calendar_invite`. ⚠️ The `bf_calendar_invite` published in this
  repository does not read it yet: with both installed, its own change notice still
  goes out under the calendar event's `UID`, and a moved meeting can show twice in a
  guest's calendar until that module catches up.
- **Cancellations remove the meeting.** The cancellation notices (to the requester, the
  organizer and, now, confirmed guests) carry an `.ics` with `METHOD:CANCEL`.
- **Guests in the booker's language.** A guest's invitation goes out in the language of
  the person who booked, with the `.ics`, and no longer greets them by the local part of
  their email address.
- Migration 18.0.3.0.0: the onboarding data (`noupdate`) names the action of booking
  types under its new prefix, in each language.

Tests: `tests/test_ics_reservation.py`, `tests/test_k_parmi_n.py`, and the portal cases
of `tests/test_titre_complet.py`.

## No default accent colour (18.0.3.0.1)

A new appointment type no longer starts with Odoo's purple (`#714B67`) as its accent
colour. The field is now empty by default, and an empty field lets the public page use the
organisation's primary colour (*Settings → General → Brand identity*). Before, every new
type came out purple until someone changed it by hand. Existing types keep the colour they
have.

## Recording consent text per company (18.0.3.1.0)

The recording checkbox of the booking pages used to describe one fixed set-up, a local
transcription where "your voice never leaves our infrastructure". That is false for an
organisation that records through a third-party service. The *Case d'enregistrement*
setting (*Settings → Appointments*) now holds the text per company, in French and in English. Filled in,
it replaces the original text word for word. Left empty, the original text stays; an empty English text
falls back to the French one when that one is filled in.

## Public form settings per appointment type (18.0.3.2.0)

Five settings on an appointment type (*Appointments → Types*). Each one is inert at its
default: a type that does not use them serves the same page as before.

| Setting | Section | Effect | Default |
|---|---|---|---|
| Organisation required | Consents | The "Organization" field becomes mandatory, on screen and on the server | No |
| Organisation above the name | Consents | The "Organization" field moves above the full name | No |
| Form title | Public appointment page | Replaces "Your details" in the form header (translatable) | Empty |
| Guests field label | Consents | Replaces "Other guests (optional)" entirely (translatable) | Empty |
| Requester's meeting link | Form fields, on a Text field | The answer becomes the meeting's video link | No |

The form header takes the type's accent colour (or the organisation's primary colour),
with a white title. That white is now set on the title itself: inherited from the
header, it gave way to a website theme that colours its headings. This is the only
change of the release that touches a type without settings.

### The meeting link given by the requester

Only one field per type can carry the option, and it must be a Text field. The page then
serves it as a URL field.

- **Nothing entered**: the type's provider gives its room, as before.
- **The `https` link of an allowed video-conferencing service** (see below): it becomes
  the booking's video link (confirmation page, emails, `.ics`, calendar event). The
  provider is not called: no Talk room, no Meet requested from Google. A note in the
  booking's chatter tells the host. The link survives a reschedule, takes precedence
  over the type's fixed link, and takes the booking out of the nightly room repair,
  which would otherwise rewrite it.
- **Anything else** (no `https://`, free text, a host outside the list): the request is
  refused on screen, with the reason. Dropping the input silently would give the person
  our link while they believe theirs was kept.
- **The person already holds an active personal link for this type**: the public page
  sends them to it, and that booking keeps its own answers. The notice says the meeting
  link entered was not kept and should be sent to the host. It is never copied onto the
  personal booking: the match rests only on the typed address, and a stranger could
  plant a link there.

🔴 The address comes from a public form and goes back out under the "Join the meeting"
button of branded emails, to the typed address and then to the guests that person
confirms. Any host would turn it into a phishing relay. Two checks, on input and again
when the booking reads it:

- **the shape**: anything other than `https`, a host without a domain or given as an IP
  address, credentials before the host, spaces, control characters and any non-ASCII
  character are refused;
- **the host**: only the video-conferencing services of the built-in list
  (`MEETING_LINK_HOSTS` in `models/_meeting_link.py`: Teams, Zoom, Webex, Google Meet,
  GoTo, RingCentral, Whereby, public Jitsi), themselves and their subdomains, pass.
  `teams.microsoft.com.example.com` does not.

To allow one more provider, add its host to the system parameter
`bf_appointment.meeting_link_hosts` (hosts separated by commas or spaces). An entry that
is not a full host name is ignored. Never put a domain broader than a video service
there (`google.com`, `microsoft.com`): their open redirects would reopen the relay.

The creation rate limiter (5 requests per 10 minutes per IP address) does not bound
this risk: it lives in memory per process and falls with a change of address. A
requester's link is never taken for the booking's Talk room, even when it points to the
organisation's own Nextcloud: nothing renames it.

Known limits: if the answer is removed or the option unticked after confirmation, a
reschedule gives back the provider's room; a link pasted by hand by the host on the
booking is replaced by the requester's at the next reschedule. The field exists only on
the public form: someone booking through a personal link sees only the slot page,
without the field, and gets the provider's room.

Tests: `tests/test_formulaire_par_type.py`, `tests/test_lien_du_demandeur.py`.

## Meeting consents and the booking page (18.0.3.3.0)

**Québec Law 25 consents of the meeting.** The person who booked finds the consents that
concern this appointment: recording and transcription when the type requires them, the
newsletter when the type offers it. For each one: its state (granted, withdrawn,
refused, expired, pending), its date and the notice version.

The booking page opens with its token, and that token reaches third parties: the
description of every `.ics` (organiser, guests, poll participants), a public meeting page
when a companion module serves one, the subscribers' portal. Hence three rules.

| Who | What they see |
|---|---|
| The proven person: logged in to their account, or whose browser created the booking (the `/book` form, a session marker) | "Your consents for this meeting": states, dates, versions. Logged in: "Manage my consents" (`/my/privacy/consents`); otherwise "Email me the link" |
| Anyone else holding the link | "Consents (Quebec's Law 25)", a sentence in the conditional and "Send the link". The same block whether or not anything is on file |
| The booker's emails (confirmation, reminders, through `bf_extra_cta_html()`) | The states AND each consent's token link, to view or withdraw it. Every email extends that link by 90 days. No email template changed |

* **Never a consent token link on the page**: it allows withdrawing a consent, or
  answering it in the person's place. Neither in the `.ics` nor in `bf_extra_links`.
* **"Send the link" / "Email me the link"** (POST, CSRF, route `/appointment/b/<id>/<token>/consents/send`)
  sends the `privacy_consent` link to the address ON FILE (a minor's guardians
  included), never to whoever clicks. Per consent: at most one sending every 10
  minutes and 3 per 24 hours, every sending of the link included; the row is locked
  while counting.
* **An unambiguous booker**: `partner_ids` minus the guests must come down to a single
  person, the one the emails go to (`partner_id`). Otherwise (polls, bookings for
  several people), nothing is shown.
* The most recent consent prevails, whatever its state: a withdrawal shows too. Drafts
  do not count; the type's company, or none.
* The page writes nothing. `bf_extra_cta_html`, `bf_meeting_consents` and
  `bf_send_consent_links` are `@api.private` (closed to RPC).

**The booking page.** One button to change the time: "Reschedule" is gone, "Move this
appointment" leads to the same page and only shows when moving is possible. The long
date capitalises its first word only ("Mardi 5 janvier 2027"). On the slot page, the day
reads "5 janvier" / "January 5" and the booking window gives the full date, instead of
the language's short format.

Tests: `tests/test_finitions_et_consentements.py`.

## Notes on the confirmation links

Booking, cancellation, guest-confirmation and attendance links travel by email and by
calendar invitation, so they are clicked with a `GET`. None of those `GET`
requests changes anything: each one renders a page that asks, and only the
resulting `POST` acts. Mail scanners and link previews follow URLs in messages,
so a `GET` that decided would cancel meetings, or send invitations, with
nobody having clicked.

## Dependencies

`bf_booking`, `portal`, `mail`, `project`, `privacy_consent`,
`bf_onboarding_base`, `bf_timezone`.

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2029-01-01, this version converts automatically to
  **LGPL-3.0-or-later**.

## A guest's calendar file (18.0.3.3.1)

An additional guest used to receive the booker's `.ics`: the booker's token links
("View my appointment", "Change the time", "Cancel") and the booker's form answers. The
"Reschedule this appointment" link also went into the calendar event's description, which
every participant receives. A guest could therefore move or cancel someone else's
appointment.

* `_generate_ics_data(audience="guest")` and `_get_ics_attachment(audience="guest")`:
  the guest's file, without those links, and without the answers unless the type shares
  them (`guests_see_intake`). A guest's invitation and cancellation use it. Every other
  caller keeps the booker's file (the default).
* A `bf_extra_links()` entry marked `booker_only` only appears on the booker's own
  surfaces: never in the event's description, never in a guest's `.ics`. A link that
  carries the booking's token is treated the same way, marked or not.
* `partner_id` (the booker) leaves confirmed guests out. The core took `partner_ids[:1]`,
  in alphabetical order: a guest whose name sorted before the booker's received the
  booker's emails (confirmation, reminders, cancellation) with their links.
* Poll participants (`bf_appointment_poll`) are all bookers of the booking: their `.ics`
  does not change.
* No migration: when this version was released, no upcoming event carried a booking
  token link in its description, and no booking had a guest first in `partner_ids`.

## The booker follows the stored requester (18.0.3.3.2)

Requires `bf_booking` 18.0.2.1.0, where the requester (`partner_id`) is stored: the first
participant added, kept for as long as they remain a participant.

* The fallback, used only when the requester is removed from the participants, still
  leaves confirmed guests out: a guest whose name sorts first never becomes the booker.
* The one-time link wizard and the composer's "insert / copy the booking link" actions
  address the booker (`partner_id`), no longer the first participant by name.

## Languages

The interface, the booking emails and the messages written in the code are in English; French
(Canada) ships in `i18n/fr_CA.po` (and `fr.po`). Each person reads the module in their own
language: users by their preference, bookers and guests by the language of their contact. The
public booking pages keep their hand-written English and French branches. The privacy register
data (`data/privacy_appointment_data.xml`: purpose, retention rule, plain-language summaries) stays
in French until its English wording has had a legal review.

## English source (18.0.3.4.0)

Odoo never translates into its source language, `en_US`: while the source was French, a user set
to English read this module in French, and an English-speaking booker received French emails.

* Labels, help texts, menus, wizards, the booking email templates (name, subject and body) and the
  messages written in the code are now English, with the French in the catalogue. The former
  `en_CA.po` is gone: its keys were the French source.
* The name of a scheduled email ("2 day(s) before (email + SMS)") and the SMS screening messages
  are written in the language of whoever triggers them; the screening helper takes the caller's
  `env`.
* Migration (`end`): the catalogue is reloaded, overwriting, and each `noupdate` template and
  scheduled action switches to English only while it still holds the delivered French text; a
  template customised on a tenant keeps its wording.
* Not in this version: `bf_booking`, the booking core, keeps its French source, so the labels it
  declares on the booking form (combination, tags, default reminders…) still read in French in
  English.

## Recording: inform and offer to refuse (18.0.3.5.0)

A per-company setting, **Settings > Appointments > "Recording of meetings: consent mode"**
(`res.company.bf_recording_consent_mode`, the same field as in `bf_calendar_privacy`),
switches the booking pages from the mandatory tick box to information. It is off by
default: nothing changes while it is.

In "notice" mode, for a type that records, whose notice has a current version in two
parts (`<section class="bf-notice-invitation" lang="..">` and
`<section class="bf-notice-refusal" lang="..">`), and as long as the `recording` purpose
does not require express consent:

- the mandatory box disappears from the public form and from the slot page;
- the page shows the text of the version the booking records, in the page's language,
  and names that version;
- a panel offers to refuse, with two choices (no minutes at all, or minutes written by
  hand): the refusal is recorded with its choice, the proof of the request and the
  version shown;
- without a refusal, the booking keeps the date and version of the information
  (`bf_recording_informed_at`, `bf_recording_notice_version_id`), copied onto the
  meeting's invitation: no consent is written at booking time, and the consent request
  email is not sent to that person. The booking's consent state then reads
  "Informed, no refusal".

If any condition is missing, the page keeps the tick box, without an error.

In both modes, the public route `/appointment/_consent_check` no longer returns the date
of a consent (`{"recording": {"active": bool}, "marketing": {"active": bool}}`), and the
two "already on file" banners no longer quote a date.

A refusal given on the page by someone already known to the database applies to that
meeting only: their consent file is left unchanged, and the confirmation page says so.

The confirmation email to the person who booked carries the notice and a signed refusal
link that applies to all meetings only when `bf_calendar_privacy` is installed (it signs
the link and records the refusal). Without it, the email carries neither, and the
confirmation page asks the person to contact you to make the refusal apply to all
meetings; it points to the link in the e-mail only when the e-mail carries it. Install
`bf_calendar_privacy` with the "notice" mode to give them the link.

Limits: a booking created without a page (back office, satellite module) stays on the
consent-request path. After booking, a refusal is recorded by the organiser, with the
"Record a verbal refusal" button of the meeting (`bf_calendar_privacy`).

## A guest's role in the calendar file (18.0.3.5.1)

When `bf_meeting` gives each guest a role (required, optional, for information), the calendar
file of a booking carries it as the iCalendar `ROLE`, and a guest invited for information is not
asked to reply (`RSVP=FALSE`). Without `bf_meeting`, every guest stays required, as before.
