# Meetings (bf_meeting)

An Odoo 18 Community module covering the full life of a meeting: agenda,
calendar event, structured report, decisions, attendance, and two-way links
with tasks and knowledge matrices.

## Use case

Letting a project team plan, hold and document its meetings from inside Odoo,
with no external tool: preparing the agenda from open tasks, emailing it to
participants, taking structured notes, producing a branded PDF report, and
tracking decisions as knowledge matrix lines.

## Features

- **Agendas (`meeting.agenda`)** — title, date, project, participants, planned topics, email delivery to recipients
- **Reports (`meeting.record`)** — topics covered, decisions, structured JSON notes rendered as safe HTML, PDF report, send tracking
- **Existing tasks discussed (`discussed_task_ids`, v18.0.3.59.0)** — tasks that were already open before the meeting and that the meeting talked about. They keep the report that created them (`meeting_id` is never rewritten) and appear in the PDF, the email and the client portal next to the action items the meeting produced. A single filter, `_discussed_tasks_for_report()`, feeds all four surfaces: it drops cancelled tasks and never repeats a task already listed as an action item
- **Decisions (`meeting.decision`)** — decision-makers, context, optional transfer into the knowledge matrices
- **Attendance (`meeting.attendance`)** — status (present / absent / excused) and role per participant
- **Tasks to discuss** — four ways of attaching a `project.task` to an upcoming meeting:
  - *Pinned*: an explicit link to one specific agenda
  - *Next client meeting*: appears on the client's next eligible agenda
  - *Next project meeting*: appears on the project's next eligible agenda
  - *All client/project meetings*: appears on every eligible agenda while the task stays open
- **Dynamic resolution** — tagged tasks are computed every time the agenda is opened (form, PDF, email) and disappear as soon as they are closed
- **Cancelling an agenda** — hard-linked tasks with no soft tag get a "To do" activity due today so they can be reassigned; tagged tasks roll over automatically to the next eligible agenda
- **Transfer to the report** — `action_create_meeting_record` moves hard-linked tasks into `meeting.record.task_ids` and clears the soft tag
- **Smart buttons** — next meeting on the task, reports and agendas on the project and on the calendar event, tasks to discuss on the agenda
- **Emails** — templates for sending the agenda and the report, with a dedicated section for tasks to discuss
- **PDF report** — branded rendering of the agenda with an "Action items to discuss" section
- **Brand colours taken from the company on the document** (v18.0.3.56.0): the agenda and report PDF templates read `doc.company_id.report_brand_primary` / `report_brand_dark`, as the logo and footer already did. They used to read `env.company`, that is the ACTIVE company of whoever triggers the printing: on a multi-company database, a meeting belonging to a secondary company came out with its own logo but in the main company's colours as soon as the main company sat first in `allowed_company_ids`, which is the case whenever both companies are ticked, and in any printing triggered by an email or a cron. Three CSS rules of the agenda additionally carried a hard-coded blue that no company colour could displace. ⚠️ `env.company` is the **first** of `allowed_company_ids`, not a member: `action_send_report_direct` built that list from a `set()`, which put the main company back in front and silently undid its own `with_company()`
- **The logo survives the trip to the reader** (v18.0.3.57.0): the agenda email, the report email and the public contribution page go through a shared route, `/brand/logo/<company>[/<variant>]` (provided by `bf_onboarding_base`), instead of `/web/image/res.company/...`. The latter only serves the real image for companies the anonymous user may read, that is the single company of the website; for any other one Odoo swallows the AccessError and returns its grey placeholder **with an HTTP 200**. A secondary company's logo therefore vanished from emails with no error code to show for it, while the PDF, rendered server-side with an internal user's rights, stayed correct. The route reads in sudo, as Odoo's own `/logo.png?company=` already does, and resizes to 120 px high (the source field is an `image_1920` that can weigh over a megabyte). ⚠️ A **variant** (`meeting`, `brand`) travels in the URL, never a field name: without that allowlist the route would become an arbitrary sudo read of `res.company`
- **Report follows its project's company, and stays readable on the dark banner** (v18.0.3.62.0): a report whose project belongs to a company takes that company's brand (logo, colours, footer), at creation and when the project is set later, instead of the brand of whoever created it. The "MEETING REPORT" overline on the dark PDF banner is lightened step by step until it reaches 3:1 against the banner (WCAG AA for large text) when the company's primary colour is too dark; the primary colour itself is left untouched everywhere else. `report_accent_on_dark()` is `@api.private`
- **Default report recipients and opt-in automatic sending, per project** (v18.0.3.62.0): a project can carry default report recipients (`meeting_report_recipient_ids`), copied onto its reports while their own recipient list is empty, including when the project is only assigned after the report was created. `meeting_autosend` is an allowlist on the project, unchecked by default: only then may `action_send_report_auto()` send a report without a human click, and it still refuses a report with no recipient or one already sent, and leaves a note in the chatter when it does send
- **Sending language without a hard-coded `fr_CA`** (v18.0.3.62.2): the email templates, the reports and the language compute used to fall back to `fr_CA`, and sending raised "Invalid language code: fr_CA" on a database that does not have it. The fallback is now the client's language, then the working user's, the company's and the first active language; nothing is kept that is not active
- **Bounded public rate limiters, without reset** (v18.0.3.62.2): past 10,000 addresses the two limiters of the contribution page used to `clear()`, so cycling through enough addresses erased one's own block. Expired keys now go first, then the lightest ones: a blocked address is evicted last
- **Composed SQL** (v18.0.3.62.2): the dashboard query, the responsible-person realignment and the `meeting_dashboard_line` view go through `odoo.tools.SQL` (quoted identifiers, bound parameters) instead of a formatted string. Same result
- **Quiet assignment notices for tasks born from a report** (v18.0.3.63.0): a per-company setting, `meeting_task_assign_quiet`, shown when the assistant module (`bf_claude_chat`) is installed. When ticked, a task created together with a meeting report (by the meeting processor, by the assistant's review or by hand) does not send its assignee the "You have been assigned to" email; the assignee stays a follower and gets the rest of the thread. A reassignment made later still notifies. Off by default
- **Automatic assistant review of meeting reports, with a notice to the organiser** (v18.0.3.67.0): a per-company setting, `meeting_auto_refine`, shown when the assistant module (`bf_claude_chat`) is installed and off by default. When ticked, the meeting processor asks Odoo for the review once it has finished a draft, by calling `meeting.record.action_auto_refine()` at the end of the draft rather than at creation, because the tasks and the matching note are written after the `create` and the review reads them. The review is the one behind the « Raffiner avec Gen » button (same bridge, same rights, same model), runs once per report, and only on a draft that was never refined. Nothing starts unless the assistant is in service on the instance (`bf_claude_chat` installed and `bf_claude_chat.enabled` true), whatever the setting; the automatic agenda pre-fill follows the same rule. When the review ends, the organiser gets a **« Réviser le compte rendu »** activity (labels are in French; the module ships no translation yet), notified by email or in Odoo, per the organiser's preference, even when the bridge writes under the organiser's own account; it closes when the report is sent. The notice is read from the report, never from the bridge's signal alone: moved to « Révisé », it is ready; left in draft, the activity says so and points to the review's note in the chatter; in error, it gives the cause. A review that cannot start (bridge unreachable, tenant not declared) is reported the same way, and the scheduled action « Rencontres : passes Gen automatiques perdues » (every 15 min) declares lost a review that stays silent beyond the staleness limit. The button refuses a second review while one is running. The setting is read on the report's company at draft time. The review state (`refine_state`, `refine_date`, `refine_message`) can only be written by a meetings manager or as superuser, and the `refine_auto` flag only as superuser, whether through `write`, `create` or `copy`. The tenant announced to the bridge now comes from `bf.ai.bridge.tenant()`, with no default, for reports and agendas alike; the staleness limit becomes 35 min, for both
- **Emails dressed by the shared mail layout** (v18.0.3.63.0): the agenda and report emails used to carry their own shell (background, card, header with the document title, footer), and the composer wrapped it again in `mail.mail_notification_light`: two layouts nested, with an Odoo banner and footer in French even in English emails. The templates now keep only their content and point to `bf_onboarding_base.bf_mail_layout` (`email_layout_xmlid`), which `bluefox_branding` replaces with its own layout when installed; the direct send, the composer and the automatic send all go through it. The document title becomes a small eyebrow above the meeting name. Shorthand styles that the composer's sanitizer drops (`background`, `border-left`) are written in their long forms, so the topics table header and the contribution button no longer come out white on white through the composer. A migration does the same for the translations stored in the database: copies of the source become the new source again, real translations lose their shell. If the layout is missing it logs an error rather than blocking the upgrade
- **Agendas and reports in the readers' language** (v18.0.3.68.0): everything the client receives is now written in English in the source, with the French in `i18n/fr_CA.po`: both email templates (subject and body), both PDF reports, the PDF file names (`Agenda_…` / `Minutes_…` in English, `OdJ_…` / `CR_…` in French), the second time zone shown next to the date, the "Source" column of the action items to discuss and the "what changed since the last send" box. Each PDF renders in its document's sending language (`t-lang`), not in the language of whoever prints it. The sending language is chosen, in order, as: the language picked by hand on the record, the project client's, the external readers' (participants and recipients, plus attendees for a report; internal users and company records do not count; when they all share a language it is theirs, when they are mixed it is English), the organiser's (else the record creator's), then the company's. It follows the readers as they are added until someone picks it by hand (`lang_manual`), and it no longer changes once the document is sent. The upgrade marks existing reports as chosen by hand, so their language does not move, and realigns only the agendas not yet sent
- **Deadlines as the reader's date** (v18.0.3.68.1): the task deadlines in the report and the agenda PDFs are printed as a local date in the reader's language, no longer as a raw UTC date and time, and the day is the reader's: the client's time zone, else the default one (the same as the header), never that of whoever sends the document
- **Cancelled meetings leave the dashboard and the daily digest** (v18.0.3.70.0): a meeting whose agenda is cancelled, or whose calendar event is marked cancelled (`bf_event_status`, set by `bf_calendar_invite`), no longer appears on the meetings dashboard, in its list, or in the "Meetings" block of the daily to-do digest, unless its report has already been drafted: a meeting held despite the cancellation still has a report to finish. When several agendas point at the same event, a live one is preferred over a cancelled one. `bf_calendar_invite` is not a dependency: the dashboard view reads the cancellation status only when its column exists, and is rebuilt when the registry loads if that column has appeared or disappeared since (Odoo drops the column of a removed field with `CASCADE`, which would otherwise take the view with it). **The calendar badges follow the cancelled agenda** (v18.0.3.71.0): with no report, both badges go to "not required"; with a report already written, the agenda badge goes to "not required" and the report keeps its progress. A live agenda wins over a cancelled one, and archived agendas and reports are ignored, as in the dashboard view. Only the cancelled **agenda** is read: the calendar's own cancellation (`bf_event_status`) does not touch the badges, since this module does not require `bf_calendar_invite`. The badges are stored, so the 18.0.3.71.0 migration rebuilds the values already written for cancelled agendas.
- **Projects open without the Meetings group** (v18.0.3.69.1): the "Meeting reports" button of the project form carries the Meetings user group. The web client reads every field of a form, hidden ones included, so an internal user without access to meeting reports could not open any project.
- **One list of action items on every surface** (v18.0.3.69.0): the PDF, the email, the tenant-to-tenant copy and the client portal now read the same list, `meeting.record._action_tasks_for_report()`, built on one rule, `_is_action_item()`. A cancelled task is no longer a commitment and is left out; so is the task that carries the report itself (it receives the meeting's time), recognised by its stage « Comptes rendus de rencontres », or by its name when it still matches the meeting's. Completed tasks stay listed, since they say what was delivered. Before this version the portal already filtered these out while the PDF and the email listed every linked task, so a client could read two different lists of the same meeting; the KPI count of the PDF follows the same list. The email template is translated as a whole, which a module upgrade does not rewrite: the upgrade rewrites the two places of each translation that read `object.task_ids`, and leaves a hand-edited translation as it is, with a log line
- **Documents tab in the email and the PDF** (v18.0.3.72.0): the agenda and the report now list the documents of their **Documents** tab, with a link for each, in the email and in the attached PDF. They appeared nowhere: an agenda went out without the links its organiser had prepared. A document goes out when its **Sent to participants** box is ticked (`ir.attachment.bf_meeting_document`: ticked by default for a document added in the tab, unticked for everything else), when its window fits (agenda: always, before, custom; report: always, after, custom; "during" never) and when it is visible at rendering time. Chatter attachments (including a file dropped with the paperclip, which Odoo puts on the record without a message), the report's exchange copy `compte-rendu-<…>.json` and images of a rich-text field carry the same `res_model` / `res_id` and show in the tab, box unticked: they only go out once ticked. A URL goes out as is (http or https only); an uploaded, non-empty file goes out through a `/web/content` link carrying an `access_token` (created at first rendering, stable afterwards), the only way for a recipient without an account to open it. ⚠️ That link opens the file for whoever holds it, and the visibility window does not close it: the window only applies to internal users. Resending an agenda reports the documents added or removed since the last send, by window rather than by clock: a pre-read that expires when the meeting starts is not "removed" (a snapshot taken before this version does not compare documents). The snapshot compares names: a link replaced under the same name is not a change. The migration ticks only the LINKS already in place (the chatter only creates files), except those of a report already sent (the portal would show them as if they had gone out with it); a file from before this version is ticked by hand. It also adds the section to the translations of both emails. The report PDF served by the portal (`bf_meeting_portal`) is regenerated when read: it lists the documents ticked at that moment
- **Exchange between tenants** — the report email can carry a machine-readable
  copy (a `.json` file) that another Symbifox tenant imports into its own
  Meetings app without retyping. Off by default, per company and per report
- **Unifying agenda ↔ report ↔ calendar event** — one `calendar.event` can carry both an agenda and a report; creating a report from an event that already has an agenda links the two automatically (`meeting.agenda.meeting_record_id`) and propagates the project
- **"Needs an agenda" flag** — on `calendar.event`, a computed `bf_needs_agenda` field (true when the meeting falls within the preparation horizon, has no agenda and is not exempted; the horizon is the `bf_meeting.needs_agenda_horizon_days` system parameter, 30 days by default, `0` for no bound — v18.0.3.73.0); an alert banner on the form and a dedicated filter in the search view
- **Per-meeting opt-out** — a `bf_skip_agenda` checkbox on `calendar.event` for short or recurring internal meetings
- **Opt-outs right from the quick create** (v18.0.3.66.0) — clicking the calendar grid opens a quick create that carries the two opt-outs as toggles, "no formal agenda" and "off the dashboard", for members of the Meetings group. There is no need to create the meeting, reopen its popover and click "No preparation" any more. "More options" hands them to the full form through the module's own context keys, read only by `calendar.event.default_get`, so they never reach a record of another model (a contact or a project also carries a `bf_skip_dashboard`) opened from that form
- **Opt-out by calendar tag** — the same two exemptions (`bf_skip_agenda`, `bf_skip_dashboard`) also sit on `calendar.event.type`, so a whole category is waived once instead of meeting by meeting. Follow-up works by exception — a meeting is presumed to deserve an agenda and a report — and on a real calendar the exceptions are a routine: weekly stand-ups, focus blocks, reminders. The tag's value is **copied onto the meeting**, not computed from it, so an individual meeting stays editable independently of its tag afterwards
- **Meeting preparation on the calendar event** — the agenda and report links, the two opt-outs and the two responsible-person fields sit in the event's own notebook page, each with its label. Whether an event already has an agenda and a report is readable without opening it: two badges ride **inside** the tile's title, ahead of its text, so they take width from a title that truncates rather than a line of their own — on a half-hour tile a badge row of its own pushed the title out of sight entirely
- **Automatic pre-meeting reminder** — a daily `_cron_remind_unsent_agenda` cron creating a "To do" activity due today on the organiser (internal users only) when the meeting is within the next 7 days and the agenda has not been sent; idempotent through the activity's `summary`
- **Agenda send indicator** — stored computed `send_state` field (not sent / send unconfirmed / sent / sent by hand), rendered as a banner on the form and a badge in the list, and available as a filter and a group-by. `sent_date` only records that a send was **started** — it is stamped as soon as the composer opens, because the public contribution block derives from it; `email_sent_date` records the **actual departure**, stamped after `send_mail()` or by `_message_post_after_hook` when the composer posts a message to explicit recipients. A composer opened then closed therefore reads "send unconfirmed" instead of counting as sent, and `email_sent_date` is what the reminder cron and the dashboard now read
- **Send declared by hand** — a "Mark as sent by hand" button on the agenda (`sent_manually`) and on the meeting report (`report_sent_manually`, which forces `report_state` to sent) for transmissions made outside Odoo: pasted into a mail client, dropped in a chat thread, handed over in person. The action is logged in the chatter with its author, and is reversible
- **What changed since the last send** (v18.0.3.55.0) : when an agenda actually departs, the module freezes a **baseline** of its communicated surface (`sent_snapshot_json`, `sent_snapshot_date`), built from `_get_report_data()`, the very source the PDF attached to the email consumes. The form then shows a banner detailing what has moved since (topic added, removed, renamed, duration or presenter changed, context changed, order changed, date, location, duration, participants, action items added or removed), a **per-topic badge** (`change_since_sent`) in the topic list, and a "Changed since send" filter.
  - The baseline is taken on **all three** real-send paths (button, composer, manual declaration) and is retaken on **every** departure: recipients hold the last copy they received. It is not taken when the composer merely opens, where only `sent_date` moves.
  - It compares **content, not timestamps**, and that choice is measured. On a real fleet of 53 agendas that actually went out before their meeting, a "the record was written after the send" flag lights up on 51 of them, and "a topic row was written after the send" on 18, while only 11 saw their communicated content change. One gesture explains the gap: `action_start_meeting` pre-fills `live_notes_html` on **every** topic, touching 66 rows without changing a word of what recipients received. A check that fires 51 times out of 53 checks nothing.
  - The baseline carries **no body text**: objectives, context, preparation and each topic description travel as a truncated `sha256` digest. It can say that a context changed, never what it said. Topic **names** travel in clear, because without them no removal can be named.
  - The **action items** section falls silent as soon as `agenda_task_ids` resolves nothing (agenda not active, or date passed). That list empties itself, and comparing it to the baseline would announce their wholesale removal at the minute the meeting starts. The `_carries_agenda_tasks()` predicate is shared by the task resolution and by the diff so the two cannot drift apart.
  - An agenda that went out **before** this version has no baseline, and the send banner says so (`sent_baseline_missing`), so that showing no changes is not read as "nothing changed".
  - **Optional block in the resend email** (`resend_include_changes` on the agenda, `meeting_resend_changes_default` on the company, both **unchecked by default**) : a re-sent agenda can carry a "what changed since the last send" panel. It is rendered **before** the new baseline is taken, so it compares against the copy recipients actually hold. It stays silent on a first send, where there is nothing to compare.

- **Public contributions from recipients** — after an agenda in draft has been **sent** and **until it is confirmed**, the email includes a public tokenised link (`/meeting/agenda/<token>`) letting recipients (even without an Odoo account) **propose topics** and **leave comments/notes**. The window opens and closes automatically (`contributions_open ≡ (sent OR pre-opened) AND draft state`); confirming closes the link. Proposed topics arrive in **moderation** (`source='contributed'`, `moderation_state='pending'`) and enter neither the PDF nor the email until a manager accepts them; comments are posted to the chatter and the organiser receives a review activity
- **Contributions can open before the send** (v18.0.3.58.0) — `contributions_preopened` opens the public page without waiting for an agenda email to go out. It exists for modules that hand the link out themselves: the first one is appointment booking, where the agenda is created the moment a meeting is booked and the link rides along in the booking confirmation. At that point the agenda is empty, and that is precisely when "what would you like to discuss?" is worth asking. ⚠️ The flag widens the window only at the **bottom**: it still closes when the agenda is confirmed, and `allow_contributions` still closes it outright. The access token, previously minted at send time, is minted on demand instead — the page still exposes nothing beyond the title, the date, the objectives and the **accepted** topics
- **The contribution page is bilingual** (v18.0.3.58.0) — both it and its "window closed" twin follow the agenda's own language rather than the browser's. The link can arrive inside a booking confirmation rendered in English, and a French page would then contradict the email that brought the reader there
- **Attachment visibility window** — an attachment on an agenda or a report can be visible only before, during (± 2 h) or after the meeting, or over a custom range (`bf_visibility_window`, `bf_visible_from`, `bf_visible_until`). Choosing a relative window computes the bounds from the linked meeting's date; the window filters access for `group_meeting_user`, while `group_meeting_manager` always sees everything. Attachments on other models, and any call made under `sudo()`, are untouched. Since **v18.0.3.45.0** the window is enforced from Python (`ir_attachment._bf_visibility_domain`, wired into `_search` and `_check_access`) rather than by an `ir.rule`: an `ir.rule` domain is cached by `ormcache` on `(uid, su, model, mode, allowed_company_ids)`, with no time component, so a timestamp written into `domain_force` was evaluated once and then frozen until the cache was invalidated — an attachment stayed readable past its `bf_visible_until`. `_search` covers searches, list views **and** direct URL reads (`/web/image`, `/web/content`), because `fetch()` routes reads through `_search`; `_check_access` covers writes, unlinks and the `has_access` / `_filtered_access` callers
- **Assistant pass indicator** — the optional assistant pass (agenda pre-fill, report refinement) writes its progress on the record itself: `refine_state` (not started / running / done / error), `refine_date` and `refine_message`, surfaced as a banner on both forms. `refine_in_progress` only stays true inside the window where the pass can still return (`bf_meeting.refine_stale_minutes`, 35 by default), so a pass killed mid-flight stops hiding the launch button and is reported as "no news" instead of silently looking busy forever
- **Calendar colors** (v18.0.3.64.0) — the agenda and report calendars take the color set on each project, through `bf_color`. Two default automatic rules (« Ordres du jour selon le projet », « Comptes rendus selon le projet ») follow the project's own color, and each person can keep their own color for a project. A project with no color keeps the calendar's usual per-project color
- **Scheduling a meeting from an agenda** (v18.0.3.65.0): the event's **Agenda** field only offers agendas still **to schedule** (draft or confirmed, with no live meeting: none, archived, or cancelled), and it now sits at the top of the calendar's quick-create form (Meetings group only). Picking one in a **new** event fills what is empty: the title (without "Agenda" or the date), attendees, duration, location or video link, and a description made of the objectives and the **accepted** topics only (never context or preparation). Attendees added this way get the invitation when the event is saved. An event already saved is left alone: it usually comes from a synced calendar or a booking whose guests were already invited. Linking, from either side, moves the agenda's date and duration onto the meeting, and the date in its title follows. **Postpone** on the agenda replaces cancelling when the meeting does not happen on that date: the agenda leaves its meeting, goes back to draft, keeps its topics, pinned tasks and contribution link, and returns to the agendas to schedule. "More Options" keeps the chosen agenda. An agenda received from a peer through federation is never moved.
- **A meeting opens without the Meetings group** (v18.0.3.65.2): everything the meeting form reads from agendas and reports (buttons, banner, the "Meeting preparation" section) is restricted to the Meetings group. The web client reads every field of a view, invisible ones included, so an internal user without that group got an access error when opening any saved meeting.
- **The report email points to the PDF instead of copying it** (v18.0.3.72.3): the body of the minutes email used to reproduce every topic and every bullet under them, which made a short meeting arrive as a wall of text. Measured on ten real reports: a median of 1011 words and 51 bullets, up to 2472 words and 110 bullets. The topics now leave the body and the opening line points to the attached PDF, which carries them in full; the summary, decisions, action items, documents, attendees and the tasks the meeting discussed all stay in the email. Same ten reports after the change: a median of 467 words and 8 bullets. Because `mail.template.body_html` is translated **as a whole**, a module upgrade only rewrites the `en_US` source — so a migration rewrites every other translation too, and leaves alone (with a log line) any translation that does not carry exactly one topics block. The PDF takes its topics from `structured_notes_json` and now **falls back** to the record's own `meeting.topic` rows, sorted by sequence, when that JSON carries none: before this version such a report sent a PDF with no topics at all while the email listed them.
- **The dashboard exclusion screens stop stealing every default view** (v18.0.3.72.3): the module declares five standalone primary views for its "excluded from the dashboard" screens. `ir.ui.view._order` is `priority, name, id`, so at equal priority the **name** decides — and at 16, `project.project.dashboard.exclusion.list` sorted ahead of `project.project.list`. Three of those five views were therefore serving as the default screen for the whole database, for any action that does not pin its own view: Projects came up as a three-column list with a search panel holding no filters, Customers and Vendors lost their entire search panel, and a meeting opened from an opportunity came up as an editable four-column list with an "Exclude" toggle. The five views move to priority 99. The module's own exclusion screens are unaffected: their actions pin their views through `view_id` / `search_view_id`, which does not depend on priority.
- **Meeting participants can read their agenda** (v18.0.3.73.0): a third record rule opens an agenda, **read-only**, to the internal users invited to its meeting, either listed on the agenda or invited to the linked calendar event. Before, the only doors were the Meetings manager group and project membership, and `project_id` is required on an agenda, so a colleague invited to a team meeting could not open its agenda. Reports are untouched (they stay per project and per recipient), and a portal user listed as a participant still reads nothing: the model ACL is the door, the rule only filters.
- **"Needs an agenda" stops covering all of the future** (v18.0.3.73.0): the flag only looks at the next `needs_agenda_horizon_days` days, in the compute and in the search alike. Without a bound, recurring series running decades ahead kept the "Needs an agenda" filter from being a work list. The dashboard keeps its own per-user horizon and follows meetings with at least two participants, team meetings included, plus those that already carry an agenda or a report (v18.0.3.77.2).
- **The agenda link in what leaves Odoo** (v18.0.3.73.0): `calendar.event._bf_agenda_link(partner=None)` is the single place that decides whether a link to the live agenda may be shown. With a partner, it answers for that recipient (an internal account); without one, it answers only when **every** attendee is internal, for one-message-for-all surfaces such as an `.ics`. The calendar grid popover carries an **Agenda** button when the user can read it. The method checks `has_access('read')` first: a read on a model without ACL raises, and would otherwise have stopped the invitation email for everyone.
- **The agenda link in the Nextcloud calendar** (v18.0.3.74.0): linking, moving, cancelling, archiving or deleting an agenda pushes the `URL` property (RFC 5545 §3.8.4.6) of the matching VEVENT through `calendar.event._bf_nc_pousser_url()`, or removes it. Linking an agenda writes no field on the event, so nothing on the event side would have noticed otherwise. The gate is the owner of that calendar: Nextcloud copies are written with `x-nc-scheduling: false` and reach one person only. Both modules hold each other through soft links (`hasattr`), with no manifest dependency; a failed push is logged and never blocks saving the agenda.
- **The internal invitation says what to prepare** (v18.0.3.75.0): invitations and day-before reminders sent to colleagues carry the agenda's objectives, context and preparation, only the parts that are filled in. The block never reaches an external guest: it uses the same gate as the link. Plain-text objectives are escaped; the HTML fields come already sanitised, and an empty `<p><br></p>` does not count as content.
- **A test that depends on another module checks what that module actually installed** (v18.0.3.76.0): the outgoing-link tests read the stored view of `bf_calendar_invite` and skip when it does not carry the surface they measure, rather than going red on a database where that module is one version behind.
- **Action item deadlines travel as the reader's date** (v18.0.3.76.1): in the tenant-to-tenant copy and the report email alike. A bare `strftime` printed the UTC day, i.e. the day **after** the deadline wherever deadlines are normalised to midnight UTC. The PDF report was already right.
- **Web addresses become links, and the video call gets its own field** (v18.0.3.77.0): an `http(s)://` address written in a point, an open question, a deliverable or the summary becomes an `<a>` in the PDF, the email and `notes_html` — **escaped first, then linked** (`models/linkify.py`); everything else stays text, `<script>` and `javascript:` included, and an existing link is left as is. Agendas and reports gain a `videocall_location` field, as on `calendar.event`, filled from the linked meeting and shared through `bf.meeting.link.mixin`; a migration moves an address standing alone in the location into it, translations of the two emails first.
- **Replies to an agenda or a report reach the thread** (v18.0.3.77.1): Odoo only routes a reply by finding the original Message-Id in `mail.message`, and both templates carry `auto_delete`, which took the message away with the sent `mail.mail`. The two direct sends now keep the email, forced in code rather than in the template, which each tenant can edit. The contribution token no longer opens the chatter (`/mail/chatter_fetch`, `/mail/message/post`): it travels in every recipient's email, and recipients would otherwise read each other's replies. An inbound email no longer subscribes its author either. Emails sent before the upgrade still have nothing to attach a reply to.
- **Mark as sent by hand, in bulk** (v18.0.3.77.4): the meeting report list carries a **Mark as sent by hand** button in its header, with a confirmation. Ticked reports in **Draft** or **Reviewed** move to **Sent**, flagged as sent by hand. **Nothing goes out**: no email, no notification, even when recipients are preloaded — only an internal note in each report's chatter. A report already sent, by Odoo or by hand, is left untouched: no new date, no second note. The form button disappears once a report is sent.
- **Two version lines rejoin** (v18.0.3.77.5): the 18.0.3.73.0 → 77.4 line had started before 18.0.3.72.2 and lost three of its changes: the dashboard exclusion views at priority 99, the report email that points to the PDF instead of copying its topics, and the PDF's fallback to the record's own topics. 18.0.3.77.5 carries them again. The translation migration of 72.3 is replayed under the 77.5 number; it does nothing on a database where the topics block is already gone. Two fixes ride along. The 77.0 migration required the topic-points anchor in every translation of the report email, an anchor 72.2 had removed: on a database that went through 72.2, that translation was left without clickable addresses or the video link line, and the video link stayed in the location of every record. The anchor is now optional, and the 77.5 migration replays 77.0 wherever a translation still lacks its marker, and nowhere else. In the PDF topics fallback, a named link keeps its address: "See <a href=…>the document</a>" becomes "See the document (https://…)", clickable, since the email no longer carries the topics.
- **The report exists as soon as the recording is picked up** (v18.0.3.78.0): between the end of a recording and the birth of its report, the app showed nothing, often for an hour or more. A meeting processor can now open the `meeting.record` when it queues the recording, move it through its stages (queued, transcribing, correcting, writing) and **fill it in place** at the end, keeping the same id throughout. The **Meeting reports** menu carries a badge with the number of reports in progress, red when one has failed, updated over the bus. A failure stays red until someone acknowledges it (**Acknowledge the failure** archives the record). Nothing but the processor can touch a record in progress: no write, no report action (send, review, refine, PDF), and no topic, decision, attendance, task, agenda or knowledge item can attach to it before it is filled, context defaults included. Only meeting managers see such records. A processor that does not use the new methods creates its reports as before. Fixed along the way: a service account that belongs to one company could not create a report for a project of another company (the company's machine-copy preference was read with the account's own rights).
- **Agenda and report emails fit on a phone** (v18.0.3.78.2): an address shown as text (the video call link, links in the text) carries a style that lets it wrap, set on the link alone so ordinary words never break. The columns of the agenda's "Topics" and "Tasks to discuss" tables move from fixed widths (their sum already exceeded the content width at 360 px) to percentages close to the desktop rendering, and cell side padding drops from 10 to 6 px. The stored fr_CA translation of the agenda email follows, through a migration that rewrites a translation only when every anchor is found exactly as many times as expected. Known limit: **Send with options** goes through `message_post`, whose body is sanitized (`sanitize_style`) and loses the wrap style; the direct send keeps it.
- **The Gen pass shows in the lists, and an agenda can be pre-filled again** (v18.0.3.79.0): the state column of reports and agendas says **Refinement in progress** (**Pre-filling** on agendas) while a pass runs, and **interrupted** or **failed** on a draft whose pass went wrong (widget `bf_refine_state_badge`); cards show the in-progress badge, and two filters list the passes **in progress** and **to resume**. `refine_in_progress` can now be searched: without a search method, Odoo returned the whole table. On an agenda, changing the project of a draft relaunches the pre-fill for the new project (reason "project"), and the button opens an instructions wizard, as on reports (reason "manual"). See *Re-filling an agenda* below. "Raffinage" becomes "Raffinement" throughout the French interface.
- **Speaking time per participant** (v18.0.3.80.0): a report shows, for each person in its transcript, their share of the speaking time, their minutes, their number of turns, their longest turn and the questions they asked, in a **Speaking time** tab of the form and, when the company ticks **Speaking time in the report PDF and email** (`res.company.meeting_speaking_time_in_report`, unticked by default), in the PDF and the email. See *Speaking time* below.
- **Exact speaking time** (v18.0.3.81.0): when the meeting processor sends the speaking segments that produced the transcript (`speaking_segments_json`), speaking time and the longest turn come from the recording itself rather than from the transcript's timestamps. A transcript edited afterwards (a name changed, two names swapped, a turn moved) falls back to the approximate figures. See *Exact speaking time* below.
- **Dashboard** — an OWL view aggregating agendas and reports to follow up into KPI tiles and a 30-day completion rate, with per-user horizons (`bf_meeting_dashboard_lookahead_days` / `lookback_days`, capped at +90 / -180 days) and optional exclusion per contact (`bf_skip_dashboard`)

## Technical architecture

### Models

| Model | Role |
|---|---|
| `meeting.agenda` | Agenda (project, date, topics, tasks, recipients, state) |
| `meeting.agenda.topic` | A planned topic in an agenda (sequence, duration, presenter) |
| `meeting.record` | Structured report (project, date, JSON notes, PDF report) |
| `meeting.topic` | A topic covered in a report (key points, verbatim) |
| `meeting.decision` | A decision taken in a meeting (context, decision-maker) |
| `meeting.attendance` | A participant's attendance (status, role) |
| `project.task` ↔ `meeting.record` | `discussed_task_ids`, a many-to-many kept separate from `task_ids`: the latter is the inverse of a single field, so writing it would tear an existing task away from the report that created it |
| `project.task` (inherited) | Meeting attachment fields (`meeting_id`, `bf_meeting_agenda_id`, `bf_discuss_tag`, `bf_next_agenda_id`) |
| `project.project` (inherited) | "Reports" smart button, default report recipients, automatic report sending allowlist (`meeting_autosend`) |
| `calendar.event` (inherited) | "Reports" and "Agenda" smart buttons, `meeting_agenda_ids/id/count` fields, `bf_skip_agenda` (opt-out), `bf_needs_agenda` (computed), creation of an agenda or a report from the event |
| `project.knowledge.item` (inherited) | Many2many link to the reports referencing the item |
| `ir.attachment` (inherited) | Visibility window for meeting attachments (`bf_visibility_window`, `bf_visible_from`, `bf_visible_until`, `bf_is_visible_now`) and the **Sent to participants** box (`bf_meeting_document`) |
| `res.company` (inherited) | `meeting_logo` — logo shown on the dark banner of PDFs (falls back to the company's standard logo; emails carry the shared layout's logo) ; `meeting_task_assign_quiet`: silence the assignment email for tasks created with a meeting report ; `meeting_auto_refine`: automatic assistant review of the processor's reports, with a notice to the organiser |
| `res.partner` (inherited) | `bf_skip_dashboard` — excludes this contact's meetings from the dashboard |
| `res.users` (inherited) | Personal dashboard horizons (`bf_meeting_dashboard_lookahead_days`, `bf_meeting_dashboard_lookback_days`) |
| `bf.meeting.link.mixin` | Shared web-address rules: `videocall_location` compute (from the linked meeting), and linkify helpers for the PDF, the email and `notes_html` |
| `bf.meeting.document.mixin` | Shared **Documents** tab: computed One2many over `ir.attachment` (`res_model`/`res_id`), with the inverse that materialises new lines and deletes removed ones |
| `meeting.dashboard` | RPC entry point for the OWL dashboard — an `AbstractModel`: no field, no table, no SQL view, methods only |
| `meeting.dashboard.line` | SQL view aggregating the agendas and reports to follow up; the source of every dashboard row |
| `meeting.exchange` | Builds, validates and applies the portable copy of a report (`AbstractModel`: no field, no table) |
| `meeting.agenda.refine.wizard` | Free instructions before re-running the pre-fill of a draft agenda (meeting managers; owner-scoped) |
| `meeting.exchange.import.wizard` | Upload, check and import a report exported by another tenant (manager group only) |

### Dependencies

| Module | Role |
|---|---|
| `project` | Projects, tasks, meeting attachment |
| `mail` | Chatter, activities, mail templates |
| `calendar` | Link with Odoo calendar events |
| `project_knowledge_matrix` | Knowledge matrices fed by decisions |
| `bf_onboarding_base` | Guided welcome panel (a configuration step), the `report_brand_{primary,dark,logo}` brand fields on `res.company` (palette for PDF reports and emails) and the `bf_mail_layout` email layout (v18.0.2.1.1 or later) |
| `bf_timezone` | Displaying dates/times in the recipient's time zone |
| `bf_color` | Free colors resolved per user, per company and by automatic rules: the calendars' colors (v18.0.3.64.0 or later) |
| `bf_ai_bridge` | The single Unix-socket transport used to reach the assistant; the module used to carry two copies of that helper inline |

The white-label module `bluefox_branding` is **not** required: it exposes
and styles the `report_brand_*` fields, which have belonged to
`bf_onboarding_base` since its v18.0.2.0.0, and, when installed, replaces the
base module's email layout with its own. Without it, reports and emails
render with the company's palette, or with Odoo's default colours
(`#714B67` / `#212529`) when none is configured.

### Security

- The `group_meeting_user` group — view and edit meetings of the projects the user has access to (through `project.message_partner_ids`)
- The `group_meeting_manager` group — full access to every report, agenda, decision and attendance record
- `ir.rule` rules on `meeting.record`, `meeting.agenda`, `meeting.topic`, `meeting.decision`, `meeting.agenda.topic`, `meeting.attendance` (one user/manager pair per model)
- **Participant door on `meeting.agenda`** (v18.0.3.73.0) — a read-only rule for `group_meeting_user` members invited to the agenda or to its linked event; rules of one model combine with OR, so it adds to the project rule and never narrows it. `perm_write`, `perm_create` and `perm_unlink` stay off: being invited does not entitle anyone to rewrite somebody else's agenda
- **No `ir.rule` on `ir.attachment`** — the visibility window is enforced from Python (`ir_attachment._search` / `_check_access`) precisely because an `ir.rule` domain is frozen by `ormcache` and cannot depend on the current time (see above). The restriction targets only non-manager members of `group_meeting_user`, only on `meeting.record` / `meeting.agenda` attachments, and lifts entirely under `sudo()`
- `ir.rule` rules on `meeting.dashboard.line` — one global multi-company rule, plus the user/manager pair modelled on `meeting.record`. ⚠️ The SQL view aggregates **every** meeting in the database: `get_dashboard_data()` reads in raw SQL, outside the ORM, so neither the ACLs nor these rules apply there and it **reimplements the same guardrails by hand**. Any change to one must be mirrored in the other
- **Reports in progress** (v18.0.3.78.0) — a global rule hides a `meeting.record` whose `processing_state` is set from everyone but `group_meeting_manager`: such a record has no project yet, and the project-member rule would otherwise show its title to every Meetings user. Writes, report actions and child records are refused in Python while it is in progress (`models/meeting_record_processing_children.py` guards topics, decisions, attendances, tasks, agendas and knowledge items, defaults resolved before the check)
- No ACL on `meeting.dashboard`: the model is abstract (no table), so `ir.model.access` is never consulted for it. Its RPC methods carry their own scoping, in SQL (see the previous bullet)
- Standard ACLs declared in `security/ir.model.access.csv`

### Scheduled jobs

| Cron | Model | Frequency | Role |
|---|---|---|---|
| `ir_cron_remind_unsent_agenda` | `meeting.agenda` | daily | Creates a "To do" activity on the agenda for the organiser when the meeting is within 7 days and the agenda has not been sent |
| `cron_meeting_dashboard_daily_digest` | `meeting.dashboard` | daily | Daily meeting digest (legacy, shipped **disabled**; the `_cron_send_daily_digest()` method is kept for ad hoc triggering). Its buckets come from `_get_digest_buckets()`, which `daily_todo_digest` also consumes: the "agendas to prepare" section **excludes agendas already sent** — an agenda that left but stayed in draft has nothing left to prepare, and its confirmation shows on the dashboard |
| `ir_cron_processing_stale` | `meeting.record` | hourly | Declares a report in progress interrupted when it has shown no sign of life for 12 hours (48 hours while still queued): the record moves to **Failed**, so its badge can always be switched off by an acknowledgement |

### Safe HTML rendering

The structured JSON notes (topic title, points, open questions) are rendered to
HTML through `markupsafe.escape()` before concatenation, to prevent injection
when the content comes from an external source (AI transcription, user paste).

### Exchange between tenants

Two Symbifox tenants that meet each other exchange an email and a PDF: readable,
but not reusable. The report email can therefore carry a machine-readable copy of
itself, and the receiving tenant imports it in one step. Three rules hold the
whole design:

- **The payload carries only what the PDF already shows.** The exchange is not a
  new disclosure, it is the same content in another shape. The raw transcript,
  the review notes, the refine state and the attachments stay with the sender.
- **The payload carries no markup at all.** Topic bullets are reduced to text
  lines on export and re-rendered on import through the module's own escaped
  template, so no tag coming from a file ever reaches the importer's browser.
  This removes the whole question of sanitising imported HTML.
- **The payload carries no reusable identifier.** The two databases are separate
  and their ids overlap; people travel as a name and an email address.

The importer matches **existing** contacts only, by normalised email: it never
creates a contact from a file received by email, and anyone it cannot match is
named in a "Received copy" panel on the report, so nothing is lost and nothing is
invented. Action items are imported as text, not as tasks. The copy lands in
**draft**, with no recipient and no sent date, because the portal opens a report
to a client as soon as it is marked sent — a copy that inherited the sender's
state would surface in the importer's own client portal.

The file is untrusted input: it is refused above 512 kB (a real report weighs
around 5 kB), refused outright on a structural mismatch rather than repaired
silently, capped on every list and string, and the import itself is restricted to
the manager group.

### Existing tasks a meeting discussed

`task_ids` is the inverse of `project.task.meeting_id`, a single field: a task
can belong to one report only. When a meeting talks about work that is already
under way, filing it under `task_ids` would tear that task away from the report
that created it. `discussed_task_ids` is a separate many-to-many, so the task
keeps its own history and the new report still lists it.

`_discussed_tasks_for_report()` is the one filter behind the four surfaces — PDF,
email, portal, tenant-to-tenant copy. It applies the action-item rule
(`_is_action_item()`, v18.0.3.69.0): cancelled tasks, which are no longer
commitments, and the report's own task are left out, and a task already shown
as an action item is never repeated.
Four filters written separately drift, and the client would read two different
lists of the same meeting.

⚠️ The email template translates **as a whole**, not term by term: every language
key other than `en_US` is a complete template that a module upgrade leaves
untouched. The migration for 18.0.3.59.0 therefore inserts the new section into
each existing translation rather than relying on the upgrade, and translates its
heading for the English ones. The PDF report, an `ir.ui.view`, translates term by
term and only needs its new heading translated.

### Reports in progress (v18.0.3.78.0)

A meeting processor drives the record over XML-RPC with six methods, all
reserved to meeting managers (the processor's account must be one):

| Method | Role |
|---|---|
| `bf_processing_open(vals)` | Opens a record in progress for a recording (`filename`, title, project) and returns its id. A recording already picked up gets its own record back; one that already has a real report gets 0 |
| `bf_processing_stage(stage)` | Moves it to `queued`, `transcribing`, `correcting` or `writing` |
| `bf_processing_fill(vals)` | Fills it in place with the finished report; the record becomes an ordinary report |
| `bf_processing_fail(error)` | Marks it **Failed** with the reason; it stays red until acknowledged |
| `bf_processing_discard()` | Removes it when the processor drops the recording |
| `bf_processing_find(filename)` | Returns the id of the record opened for a file, or 0; used when the answer to the opening was lost. Opens nothing |

Anything that reacts to the birth of a report (an automation, a webhook) should
listen to `report_state` leaving empty rather than to the creation: a record in
progress is created empty.

### Agenda "sent" state and internal notes (v18.0.3.78.1)

An internal note with an @mention in an agenda's chatter has recipients, but it
is not a send: it no longer sets *Sent on* (`email_sent_date`) and no longer
resets the baseline of the changes since sending. Only a message that is not internal
counts.

### Re-filling an agenda (v18.0.3.79.0)

Pre-filling rewrites the objectives, context and preparation of a draft from its
project, without touching the topics. Re-running it on a project change therefore
rewrites what a person may have written, so it is guarded more tightly than the
pass at creation:

- one agenda per write: a bulk edit, an import or a server action never starts
  one paid pass per row;
- meeting managers only, like the button;
- never on an agenda created without an automatic pass (`refine_auto_excluded`:
  a booking whose public link is sent at once, an interview workbook), nor on a
  federation mirror; a migration sets the flag on existing agendas from the
  columns those modules write, when they are installed;
- a pass already running is not doubled: a **Project changed** note says to
  re-run it by hand.

The **Project changed** note, naming the old and the new project, is posted once
the pass is launched; the request itself leaves only after the commit, so a fast
answer from the bridge never finds the row still locked and a cancelled request
never starts a pass. An import never starts one either.

### Public contributions — security

The public controller (`controllers/main.py`, routes `type="http",
auth="public", csrf=False`) follows the `bf_sign` model:

- **Token = capability** — `secrets.token_urlsafe(32)` (256 bits), `copy=False`, `readonly`, `index=True`, restricted to the `group_meeting_user` group, so never serialised into a portal/public read. Minted on **send**, not on creation (minimal exposure surface).
- **No IDOR** — the URL carries only the token (no record `id`); resolution happens by token through `hmac.compare_digest` (constant time). A forged/expired token returns an indistinguishable `404`.
- **The window is re-checked server-side** — every GET and POST revalidates `contributions_open` after resolution: a tab left open cannot write after confirmation.
- **Sanitisation** — all free text goes through `markupsafe.escape` with strict caps (title ≤ 200, description/comment ≤ 4000, name ≤ 120, email ≤ 254). Topic creation uses an explicit dictionary (`source`/`moderation_state` cannot be driven from the POST).
- **Rate limiting** — two per-IP limiters: token failures (10 / 300 s) and POST volume (5 / 60 s). The IP used is **the socket peer's**, never `X-Real-IP` / `X-Forwarded-For`: those headers are forgeable if the endpoint is directly reachable, and reading them ourselves would make the limiter bypassable. Under `proxy_mode = True`, werkzeug (ProxyFix) has already rewritten `remote_addr` from a trusted hop count.
- **Read allowlist** — the public page receives only the title, the formatted date, the objectives (text) and the **names of accepted topics**. No context, preparation, notes, tasks, attachments, participants, chatter, or another contributor's proposal.
- **Writes under `sudo()`** — the public user has no ORM rights; every write is explicit with safe dictionaries. Notes are posted with `author_id=False` (the contributor's identity lives in the body, never forged into a `res.partner`).

### Speaking time (v18.0.3.80.0)

The figures are read from the report's transcript (`verbatim`), with no extra
service: `models/speaking_time.py` is pure Python and the tests exercise it
without a database. They are stored on the report (`speaking_stats_json`,
`speaking_time_source`) and rendered as one inline-styled HTML table, the same in
the form, the PDF and the email.

- **Timed transcripts** (`**[12:34] Name:** text`, or `[00:12:34] Name : text`
  for a transcript imported as text): a turn lasts until the next one, capped at
  its word count at a slow speaking rate plus five seconds, so a silence is not
  counted as speech. The last turn, and a turn without a time after the first
  timed one, are estimated from their words; the table says how many.
- **Transcripts without times** (older formats, such as `Name  00:04` on its own
  line or `Name: text`, read only when no other format matches): only the
  **shares** are shown, because minutes estimated from words alone run well
  below the real duration. The footer says so.
- **Labels that are not people** — diarisation labels (`Speaker 2`,
  `Intervenant 3`, `Unknown`), a phone system, a voicemail — are shown greyed
  and in italics, and the footer reports how many turns are not
  attributed to a named person. Speaker recognition can mix people up, which the
  table also says.
- A question is a `?` outside a web address.
- In the email, each person is a stacked card rather than a table row, so the
  block fits a phone screen.
- **The company decides** whether the table leaves Odoo: the box is unticked by
  default and the form always shows it. Untick it when speaker recognition is
  not reliable enough to show a client.

The migration adds the table's line to the translations of the report email
only where its anchor appears exactly once, and logs a hand-edited translation
it leaves alone. The stored figures are computed for existing reports when the
column is created.

### Exact speaking time (v18.0.3.81.0)

The meeting processor can now also send the **speaking segments** that produced
the transcript (`speaking_segments_json`: speaker, start and end in seconds).
The figures then become **exact**:

- speaking time and the longest turn come from the segments; questions are
  still read in the text and joined by name;
- the names of the segments and those of the transcript must be the same (case
  and accents ignored), and the **sequence** of speakers in the transcript must
  be the one it had when the segments arrived (fingerprint
  `speaking_turns_sig`). A transcript edited afterwards (a name changed, two
  names swapped, part of the turns of "Speaker 2" given to "Marie", the end of
  a turn cut and given to the next person, the time of a turn moved) no longer
  matches the segments: the figures go back to the approximate computation,
  from the corrected text. Editing the text alone changes nothing;
- an emptied transcript, or one without a readable turn, keeps neither names
  nor times;
- a turn counts the speaking time it covers, silences excluded: the longest
  turn never exceeds the total;
- the name shown is the transcript's spelling (the processor's glossary may
  have corrected it);
- with one audio track per connection to the call, two voices are not mixed
  up, except two people on the same device: the table's footer says so;
- the field is written over RPC: beyond 2 MB (in bytes), 30,000 segments or
  200 names, it is refused whole, and the computation stays under a second.

The processor only sends the field to a database that knows it (`fields_get`),
so the two can be upgraded in either order. A transcript uploaded as a text
file, or a skipped or failed diarisation, has no segments.

### Meeting page in agenda and report emails (v18.0.3.82.0)

A computed field `meeting_page_url` on the agenda and the report holds the
address of the meeting's page. It is filled by `bf_meeting_landing`, which
overrides `_bf_meeting_page_url`; without that module it stays empty. It is
never stored: it follows the linked meeting and the page's switch.

- The agenda and report emails show a short « Page du rendez-vous » link where
  they showed the raw video-call address, with one sentence saying what the
  page gathers (the room, the agenda, the report).
- The place no longer repeats the room (« Nextcloud Talk — <room> » next to
  the room's link): `place_without_links`.
- Without a page, the video-call link becomes a short « Rejoindre la visio »
  link.
- The agenda PDF prints the page's address where it printed the video link.
- A migration rewrites the stored fr_CA translation of both email templates.

### "To do" dashboard (v18.0.3.83.0)

- The meetings dashboard becomes a to-do board in three columns (**To prepare**, **To write or
  review**, **To send**), with one button per card for the next action. A recurring series holds
  on one card, its other occurrences folded beneath it, on the board and in the morning summary;
  **Hide the whole series** sets `calendar.recurrence.bf_skip_dashboard` (menu Exclusions >
  Excluded series). A past meeting no longer asks for its agenda: its undone agenda steps are
  "not applicable".
- The board reads through the ORM instead of a SQL query that copied the access rules: project
  and client names arrive as text in the reader's language. The 30-day send rate, which did not
  follow the rules, gives way to the median delay from meeting to report sent (90 days). The
  "To prepare" horizon is 14 days by default (a migration moves 90 or empty to 14).

### A report finds its meeting (v18.0.3.83.0)

A report is linked to its calendar meeting automatically when there is **one safe candidate**
the same day (an external person or organisation in common): the link and the organizer only,
neither attendance nor project. Otherwise the candidates are offered on the board ("Link the
report"). Never for a call or a federation mirror. A daily job catches up
(`cron_meeting_record_link_events`).

### Guest roles and awaited replies (v18.0.3.83.0)

Each guest carries a role (`calendar.attendee.bf_role`: required, optional, for information),
written as the iCalendar `ROLE` in the invitation file. For the organizer, the meetings where a
required guest declined or has not answered show a badge in the calendar, a panel on the board
with **Remind**, and a line in the daily digest; each place can be turned off in the
preferences. `bf_dav_server` 18.0.1.9.0 and `daily_todo_digest` 18.0.3.1.0 carry the role and
the line; each installs on its own.

### Agenda titles (v18.0.3.83.1, v18.0.3.83.2)

An agenda sent while still a draft counts as reviewed on the board. **Create the agenda** from
the board returns an action with its views. The default title reads "OdJ - <meeting> -
YYYY-MM-DD" in French and "Agenda - …" in other languages, and the prefix follows a change of
language. The date of the title is read in the company's time zone, not the user's: a user in
Pacific/Auckland got the next day for a meeting in Montréal.

### Create the meeting of a report (v18.0.3.84.0)

**Create the meeting in the calendar** on any report without a meeting. Start and duration come
from the report and can be changed; the meeting must already have taken place. An agenda is
optional (same project, not cancelled, within 7 days) and moves to the real time. The people
**present** are invited, already "accepted", and **nothing is sent**: no invitation, no email
(`no_mail_to_attendees`; Nextcloud is written without scheduling). Without recorded attendance,
nobody is invited. A meeting that may be the right one is pointed out, with a button to link it
instead. ⚠️ A Google calendar sync still shows the meeting in the guests' calendars (no email).

### One "sent", one follow-up queue (v18.0.3.85.0)

- A report is "sent" in one way only (`_bf_report_sent`): state and date together, through the
  three paths of the interface, including the email wizard, which now marks the report sent.
  The kanban no longer lets a report be dragged to "Sent". A raw RPC write changes the state
  without a date: no portal, no follow-up.
- Follow-up queue `meeting.solicitation`: a report sent **by Odoo** queues the requests that
  follow it (client feedback, employee pulse), due 24 hours later, one per person and per
  meeting. Switch `meeting_solicit_after` per project. Install together with
  `bf_employee_experience_pulse_meeting` 18.0.1.1.0 and `bf_cx_meeting` 18.0.1.6.0.
- When a recurring series is modified, its agenda and report follow onto the occurrence that
  replaces theirs, and keep their "hidden from the board" flag.

## Installation

```bash
docker compose exec odoo odoo -d <database> -i bf_meeting --stop-after-init --no-http
```

After installation, the "Manager" group is assigned by default to
`base.user_admin`; other users receive the "User" group through the profile
settings.

## Languages (v18.0.3.68.0)

The client-facing surfaces (email templates, PDF reports, PDF file names, the change box and the "Source" labels) are written in English in the source and translated to French in `i18n/fr_CA.po`; a reader set to any English variant, `en_US` included, reads them in English. The rest of the interface is still written in French in the source. On a database where a French language is active but the templates only carried their `en_US` value, the upgrade adds the French text, so French readers keep reading French.


## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `meeting.exchange.import.wizard`
- `meeting.agenda.refine.wizard`
- `meeting.refine.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Licence

Distributed under the **Business Source License 1.1** (BUSL-1.1). See the
[`LICENSE`](LICENSE) file for the exact parameters.

- **Allowed without an agreement**: production use for your own internal
  business operations.
- **Requires a written agreement**: providing the module as a product or
  service to third parties, whether hosted, managed or resold.
- **Change Date**: on 2029-01-01, this version converts automatically to
  **LGPL-3.0-or-later**.

## Acknowledgements

Created and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as
productivity tools during development.
