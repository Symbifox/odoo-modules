# Customer Experience (bf_cx)

A customer listening programme built into Odoo 18 Community: NPS, continuous
feedback, complaints and testimonials, with no external licence.

## Ecosystem

Sixteen `auto_install` bridge modules switch themselves on depending on what
else is installed:

| Bridge | Activates with | Brings |
|---|---|---|
| `bf_cx_helpdesk` | helpdesk_mgmt | Complaints team, tickets from a complaint or a detractor, optional automatic ticket |
| `bf_cx_privacy` | privacy_consent | Formal Law 25 consent for testimonials, propagated withdrawal, "Do not contact" list |
| `bf_cx_dashboard` | bf_dashboard | NPS tile, callbacks and open complaints on the dashboard |
| `bf_cx_meeting` | bf_meeting | 3-emoji feedback after a meeting report is sent (opt-in) |
| `bf_cx_digest` | daily_todo_digest | A "Customer experience" section in the daily digest |
| `bf_cx_crm` | crm | Post-loss survey plus NPS enrolment on won deals (opt-in) |
| `bf_cx_website` | website | Published testimonials rendered on `/temoignages` (instant Law 25 removal) |
| `bf_cx_appointment` | bf_appointment | 3-emoji feedback after an appointment (opt-in) |
| `bf_cx_hosting` | hosting_management | CSAT after a scheduled maintenance (opt-in) |
| `bf_cx_sign` | bf_sign | Micro-feedback after a signature (opt-in) |
| `bf_cx_sms` | bf_sms_archive | Survey invitations by SMS for contacts with no email (manual button) |
| `bf_cx_subscription` | bf_subscription | A "recurring revenue at risk" indicator on the tile |
| `bf_cx_onboarding` | bf_onboarding_base | The module's getting-started panel |
| `bf_cx_gamification` | bf_gamification | XP when a follow-up is completed and when a complaint is resolved |
| `bf_cx_mass_mailing` | mass_mailing | An option to exclude open CX loops from a mailing |
| `bf_cx_fundraising` | bf_fundraising_core | Post-donation donor experience survey (opt-in, for non-profits) |

A dedicated dashboard (date selector, NPS/satisfaction/complaints/response
rate, monthly trends, themes) ships as standard.

Client emails: content only (title, text, button, a signed unsubscribe link at the
end of the body), dressed at send time by the common layout
`bf_onboarding_base.bf_mail_layout` (replaced by `bluefox_branding`'s own layout when
that module is installed), and bilingual FR/EN content. See « Email layout ».

## Solicitation guardrails

Every outbound request — waves, post-meeting, post-loss, AND the core's own
rating requests (project ratings through the central `rating_send_request`
hook, ticket closing CSAT) — goes through
`res.partner._bf_cx_split_solicitable()`:

- a per-contact **cooldown** (`bf_cx.solicitation_cooldown_days`, 30 days by
  default; overridable per program through `cooldown_days` — 90 days
  recommended for a relationship NPS) with a `bf_cx_last_solicited` stamp
  (reminders stamp it too);
- the **email blacklist** (`mail.blacklist`) — `mail.template` sends would
  otherwise bypass it;
- **active dunning** (the Symbifox invoice follow-up module, detected at
  runtime through the `bf_followup_state` field): no "rate us" for a client on
  a second reminder or a formal demand;
- the **"Do not contact" list** from `privacy_consent` (through the bridge);
- the **account exclusion** (*Never solicit*, on the contact form's *Customer
  experience* tab): a decision your organisation takes about an account, with a
  reason, a date and the user who set it. Set on a **company**, it covers every
  one of its contacts, including those created later. It is not the "Do not
  contact" list — that one is the person's own objection and lives in the
  privacy register — and it touches neither invoicing nor that register. Only
  a Customer experience user can set or lift it (the fields are guarded on
  write, not just hidden on the form), and the date and author are always
  stamped by the server, changes tracked in the chatter. A searchable *Out of
  surveys* flag tells the truth on every contact, including the employees of
  an excluded company.

Deferred contacts are logged in the chatter and **picked up by the cron** once
the cooldown expires: a guardrail defers, it does not delete, otherwise it
biases the sample. Internal (360) programs are exempt, because the solicitation
budget is a client concept.

## Statistical honesty

The NPS on display (dashboard, digest, programs) uses a configurable rolling
window (`bf_cx.nps_window_days`, 365 days by default) and is **hidden below 10
responses** ("n too small"): below that the margin of error exceeds ±20 points.
The n is always shown next to the score.

## Complaints — ISO 10002

A real acknowledgement (email to the complainant + stored date + computed
delay), an automatic alert to the owner when the acknowledgement deadline
approaches, a root cause and corrective action required before resolution, and
**follow-up on the complainant's satisfaction after closure** (activity plus a
dedicated field).

## Pulse and QR

When a program's survey is set to public access, the program exposes the
permanent URL, an HTML snippet to paste into email signatures, and a
downloadable QR code (requires the `qrcode` Python library in the container —
imported lazily, so its absence never blocks installing the module).

## What the module does

### Unified feedback register
Every measured signal lands in `bf.cx.feedback`, whatever the channel:

- answers to program surveys (the `survey.user_input._mark_done` hook);
- email ratings from the core `rating` module (projects, tickets and so on),
  ingested on consumption;
- manual entries (meeting, phone).

Each entry carries the type (NPS, CSAT, comment, internal 360), the score, the
verbatim, the originating program/wave, the project and the follow-up owner.

### NPS programs and waves
A **program** ties an Odoo survey (a 0-10 "Scale" question) to a measurement
intent. **Waves** send the survey in batches: one individually tokenised answer
per contact (`_create_answer`), an invitation through a mail template, and an
automatic reminder to non-respondents (daily cron, per-program delay). The NPS
score (% promoters − % detractors) is computed per program and per wave.
Campaign attribution (`utm.campaign`) is carried by the wave, since the
survey ↔ campaign link does not exist in core.

**Resend one invitation.** An invitation that was deleted or never received is
resent line by line from the wave, on the **same** answer link: the *Resend*
button reaches that one person and nobody else, and moves neither the wave
counters, nor the collective reminder, nor the solicitation cooldown. It refuses
a contact who has already answered, one past the wave's deadline, one without an
email, a blacklisted or excluded one, and a closed wave. A test entry skips the
blacklist and exclusion checks, like the test send it came from.

**Send a test.** Every wave carries a *Send a test* button that mails the real
invitation to a single test contact and to nobody else (Settings → Customer
experience → Tests). It is deliberately outside every outbound guardrail, since
a test you can only run once is not a test: the cooldown, the blacklist and the
do-not-contact list are not consulted, and the contact is never stamped as
solicited. The answer is created as a survey **test entry**, which is what keeps
it out of the wave counters and out of the feedback register, and the wave
itself does not move — no state change, no send date, no recipient added.

What a test proves, and what it does not: the email leaves for real, in the
recipient's own language, with a live answer link that opens and submits exactly
like a client's. It does **not** exercise the register write or the closed loop,
since suppressing those is the whole point. Proving those needs a real send.

### Closed loop
A detractor (NPS ≤ 6) or a dissatisfied rating (< 3/5) automatically creates a
follow-up activity assigned to the account owner (can be switched off in the
settings). Bridges can extend this behaviour (helpdesk ticket).

### Complaints
A standalone register: sequential number (PLT####), severity, acknowledgement
deadline (configurable delay), root cause analysis and corrective action. The
`bf_cx_helpdesk` bridge (auto-installed when `helpdesk_mgmt` is present) adds
linked ticket creation.

### Testimonials
Candidates are detected from surveys, and publication is blocked until consent
is recorded (verbal, written, survey, or formal through `privacy_consent` with
the `bf_cx_privacy` bridge). Withdrawal ("Pull") reminds you where the
testimonial is being used.

The default NPS survey asks "Could we quote your comments as a testimonial?"
with **two** yes answers, and the program maps each one:

- **"Yes, you may quote me with my name, title and organization, no need to
  contact me"** is the consent itself. The testimonial is created straight away
  in *Consent obtained*, with the *Survey* consent mode, and the owner gets a
  *publish* activity (when testimonial activities are on; the testimonial is
  created either way). The proof records the answer number, when it was
  submitted and through which channel, and the wording the respondent ticked,
  in the contact's language. Because the wording is the proof, it names everything the published
  quote may show.
- **"Yes, contact me to confirm"** only flags a candidate: the owner gets an
  activity to get back to the respondent, and nothing can be published until
  consent is recorded.

The box only counts as consent when it arrives the way a client's answer
does: the answer must belong to a wave that invited that contact, and be
submitted through their personal invitation link (or by their own user). Like
any link-based consent, this proves which link was used, not who held it: a
forwarded invitation still counts. An answer filled in from the back
office, or outside any wave, is at most a candidate. A detractor, or a
dissatisfied rating, is never quoted without a conversation first, and neither
is a respondent who ticks the box but leaves no comment: all three fall back to
the second path. On existing databases the
18.0.1.12.0 migration creates the new answer, and wires it, only where the
default program still uses the module's own "contact me" answer; anywhere else
the answer is not created, so no respondent sees a choice that does nothing.
It translates only that answer: templates and survey wording you have edited
are left as they are.

### Internal feedback (360)
"Internal" type programs use the same survey mechanics, but the entries are
about a person rather than a service, so three rules apply:

- a wave carries a **subject** (`subject_user_id`), and the resulting entries
  are filed under the person being **reviewed**, not the respondent. A subject
  is refused on a non-internal program, otherwise client answers would end up
  filed under an employee's name;
- `hide_respondent` (on by default) keeps the respondent out of the register,
  so lists, groupings and exports never name them. This masks the register, not
  the database: a manager still has technical access to the survey response
  itself, and in a small team a comment stays recognisable by its content. Say
  so before asking people to answer;
- a person's average **refuses to display below three responses**
  (`MIN_360_RESPONSES`), the same honesty rule as the n=10 NPS threshold,
  tightened for the smaller population a 360 draws from. Wave summaries are
  grouped per wave, so two rounds on the same person do not blend.

Entries remain restricted to the Manager group (record rule). A ready-to-use
"Rétroaction 360" program and survey ship with the module, along with a
dedicated invitation template that names the person being reviewed and carries
no unsubscribe link, since pointing an employee at `mail.blacklist` would block
them for client mail too.

### Colors

Themes and feedback carry a free color from `bf_color` (any hex instead of
Odoo's twelve; each user can keep their own color for a theme by selecting its
badge on a feedback or a complaint). The theme tags of a feedback
or a complaint show the theme's color, and a feedback card's edge shows the
feedback's color, which an automatic rule can set (by theme or by channel,
for instance). `bf_color` is a dependency.

### Public survey page

The public survey page no longer carries Odoo's "Powered by Odoo" promotion
(18.0.1.13.1): `survey.layout` calls the brand promotion message directly, out
of reach of a portal debranding module. The customer answers their supplier,
not a software publisher. The frame only keeps the survey navigation, and is
left out when there is none and when printing.

## Languages (18.0.1.13.2)

The module is written in English and ships a complete `fr_CA` catalogue: a French-speaking user
reads it in French, an English-speaking one (`en_US`, `en_CA`) in English. Before this version the
source was French, so English-speaking users read it in French whatever the catalogues said.

- Email templates (invitation, reminder, 360 invitation, complaint acknowledgement), the NPS
  survey and the default programs exist in both languages. A contact with no language receives
  them in the company's language.
- Activities and chatter notes (closed loop, testimonial, complaint closure, acknowledgement
  alert, unsubscription) are written in the language of the person responsible, or of the
  company, not in the language of the public visitor or the scheduled job that triggered them.
- Program names are translatable. On upgrade, the migration switches templates, surveys,
  programs and scheduled jobs to the English source only while they still carry the text the
  module shipped; anything edited by hand is left as it is, and its French stays readable.

## Email layout (18.0.1.14.1)

The invitation, the reminder, the complaint acknowledgement and the 360 invitation no
longer draw their own shell (background, 600 px card, header with the logo and title,
company footer, bottom band). Each keeps its content, the header title becomes an `<h2>`
at the top of the body, and the template names `bf_onboarding_base.bf_mail_layout`,
which `send_mail` applies. The button sits on the accent darkened just enough to carry
white text (`res.company._brand_primary_on_white`, from `bluefox_branding`), else on the
dark brand colour: white on the raw default accent reads at 2.6:1.

Rating requests: the core sends every `rating_send_request` under
`mail.mail_notification_light`, whatever the template says. A template that names its
own layout (the bridges `bf_cx_appointment`, `bf_cx_hosting`, `bf_cx_meeting`,
`bf_cx_sign`) is now sent under that layout. The request stays a note (followers are
not mailed), but the layout is not told so, so its hidden preview does not read
"Internal communication:" to the client, and it gets no record header (access button,
record name): the email already carries its own buttons. A template without a layout
keeps the core's light layout.

On upgrade, the templates are `noupdate`: an `end-` migration cuts the shell out of each
stored language with `bf_cx.coquille`, the same tool that cut the source, so a local edit
of the text survives. All or nothing per template: a language whose shell cannot be read
leaves the whole template as it is, rather than send one language framed twice. Replayed,
it finds no shell and changes nothing. A `pre-` migration refuses the upgrade when the
common layout is missing from the database.

## Architecture

- No hard dependency on the helpdesk or on the privacy module: the links live
  in the `auto_install` bridge modules (`bf_cx_helpdesk`, `bf_cx_privacy`).
- The NPS does NOT go through `rating.rating` (the core's 0-5 SQL constraint):
  it lives in the module's own register, fed from `value_scale`.
- Survey ingestion is idempotent (row lock plus per-answer deduplication), as
  `_mark_done` can be called again by core.

## Security

- `group_bf_cx_user` (Operator): manages programs, feedback, complaints and
  testimonials; does not see internal 360 entries.
- `group_bf_cx_manager` (Manager): everything, including the 360 and the
  configuration.
- Multi-company on all five models.
