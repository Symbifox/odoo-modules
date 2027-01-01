# Symbifox — Odoo 18 CE Modules

Custom Odoo 18 Community Edition modules developed by [Les services de consultation Blue Fox, Inc.](https://symbifox.com)

## Licensing

Every module in this repository ships its full source. What differs is what you
may do with it, and there are three regimes.

**150 modules are LGPL-3.** Use them, modify them, redistribute them, build a
product on them. Nothing is asked in return. These are the single-purpose
modules — the UI fixes, the shared helpers, the Nextcloud integrations, the
productivity pack. They are free because they are more useful to us being
widely used than being held.

**385 modules are BUSL-1.1.** The source is published and auditable, and **you
may run them in production for your own internal business operations** — as a
company, as a freelancer, as one person on a laptop. What needs an agreement is
using them to provide a product or service to someone else: hosting them for a
client, reselling them, running them as a managed service. Each version converts
to **LGPL-3.0-or-later two years after its release**, after which every
restriction falls away, so each version carries its own date.

Until 2026-12-16 the delay was four years. On that day we shortened it to two
for the versions already published as well. Les services de consultation Blue
Fox, Inc., the Licensor, grants this: every version published before 2026-12-16
converts to LGPL-3.0-or-later two years after its own release, whoever you
received it from and whenever, even where the `LICENSE` file in that copy
carries a later Change Date. Otherwise the `LICENSE` file inside each module
states its exact parameters, and it governs.

**16 modules are AGPL-3**, and not by choice: the fundraising, donation-receipt,
helpdesk, Desjardins statement-import and email Cc/Bcc modules, and the two branding bridges for
the contract and helpdesk emails, extend Odoo Community Association code that is itself AGPL-3,
so they inherit it.

Odoo manifests show BUSL modules as `Other proprietary` because the manifest
schema has no BUSL value. The `LICENSE` file governs, not the manifest.

If you want to use a BUSL module beyond the grant above, [talk to us](https://symbifox.com).
We license individually and we are not difficult about it.

### Bundled typefaces

Seven modules self-host fonts rather than calling a font CDN, so no visitor IP ever reaches a third party. All are under the SIL Open Font License 1.1, which is **not** the licence covering the module around them — each carries a `THIRD-PARTY.md` and the full licence text beside the files:

| Module | Typefaces |
|---|---|
| `bf_document_protection_document_portal` | BF Document Protection - Distributed documents portal | 18.0.1.0.1 | LGPL-3 | Distributed documents of a protected mandate leave the portal locked with its password |
| `bf_document_protection_process_portal` | BF Document Protection - Process map portal | 18.0.1.0.0 | LGPL-3 | Step files of a protected mandate's process map leave the client portal locked |
| `bf_echeancier_hosting` | Échéancier : porte Hébergement | 18.0.1.0.1 | BUSL-1.1 | The schedule ahead under Hosting > Maintenance. |
| `bf_media_player_babillard` | Media Player - Noticeboard | 18.0.1.1.2 | BUSL-1.1 | Share a track on the noticeboard: a Music post with a Listen button, played by each reader under their own rights. |
| `bf_media_player_jellyfin` | Media Player - Jellyfin Library | 18.0.1.2.0 | LGPL-3 | Let employees browse the organization's Jellyfin music library and listen to it in the background, without ever seeing the API key. |
| `bf_media_player_nextcloud` | Media Player - Nextcloud Files | 18.0.1.1.0 | LGPL-3 | Listen in the background to audio files from the Nextcloud panel. |
| `bf_sign` | Caveat, Dancing Script, Great Vibes |
| `bf_lexend` | Lexend |
| `bf_process` | Lexend |
| `bf_gantt` | Lexend |
| `bf_sms_archive` | Noto Emoji |
| `bf_linkpage` | Lexend |
| `bf_photos` | Inter, Lexend, Montserrat, Newsreader |

`bf_process` bundles Lexend for a stricter reason than rendering: its glyph
advances are frozen into a width table the module measures text with, so the
files are the reference its geometry was calibrated against.

### Bundled JavaScript libraries

Three modules vendor a JavaScript library rather than calling a CDN, for the same
reason: no visitor IP reaches a third party, and the version cannot change
under the module's feet. Each library is under its own licence, **not** the one
covering the module around it, and its module carries a `THIRD-PARTY.md` and the
full licence text beside the file:

| Module | Library | Version | Licence |
|---|---|---|---|
| `bf_softphone` | JsSIP | 3.11.1 | The MIT License |
| `bf_route` | Leaflet | 1.9.4 | BSD 2-Clause License |
| `bf_photos` | Leaflet | 1.9.4 | BSD 2-Clause License |

`bf_softphone` loads it lazily, only for a member of the phone group who opens
the panel, so its 240 KB never enter the back-end bundle served to everyone.
`bf_route` does the same with Leaflet, the first time a route map opens, and
`bf_photos` the first time its mosaic map or a shared page's map opens.

## Bundles (recommended starting point)

Install one of these meta-modules to pull in a coherent set in a single click:

| Bundle | Licence | Includes | Use case |
|---|---|---|---|
| `bf_productivity_pack` | **LGPL-3** | Universal search, bloc-notes, bureau, timesheet timer, daily digest, Lexend, dark mode, branding | Daily-use productivity + UI polish — the free one, start here |
| `bf_ops_pack` | LGPL-3 (installs BUSL and AGPL modules) | Email management, meeting, persona, helpdesk, hour bank, chatter + mail glue | Consulting/MSP operations cockpit |
| `bf_loi25_suite` | BUSL-1.1 | `audit_ti`, `privacy_consent`, `project_knowledge_matrix` | Quebec Loi 25 compliance stack |

## Modules

<!-- MODULES_TABLE:START — auto-generated by scripts/build_repo_readme.py; descriptions are preserved across runs, the other columns sync from each module's __manifest__.py -->
| Directory | Name | Version | License | Description |
|---|---|---|---|---|
| `audit_ti` | IT Audit - Law 25 | 18.0.1.17.5 | BUSL-1.1 | IT security audit management for Quebec's Loi 25 compliance |
| `bf_activity_board_guard` | BF Activity Board Guard | 18.0.1.0.1 | LGPL-3 | One activity on a model without mail.activity.mixin no longer takes the activity list and the board form down |
| `bf_activity_calendar_link` | BF Activités - Lien Calendrier | 18.0.1.3.0 | LGPL-3 | Link existing calendar events to activities |
| `bf_activity_cancel_note` | Symbifox — Activity Cancel Note | 18.0.1.0.1 | LGPL-3 | Cancelling an activity can leave a note in the chatter, like marking it done |
| `bf_agreement` | Service agreements | 18.0.1.3.1 | BUSL-1.1 | Service agreements as records: versioned clause catalogue, terms as fields, scope lines with hours and rates, mandate risk register, obligations armed on signature |
| `bf_agreement_process` | Service agreements and process maps | 18.0.1.0.1 | BUSL-1.1 | Link a service agreement to the client's process maps it covers, and a mandate risk to the process it threatens |
| `bf_agreement_sign` | Service agreements signed with bf_sign | 18.0.1.0.1 | BUSL-1.1 | Send a service agreement for electronic signature, and mark it signed when the client signs |
| `bf_ai_bridge` | AI Bridge (socket transport) | 18.0.1.2.0 | LGPL-3 | The single transport to the AI bridge service |
| `bf_appointment` | Symbifox Appointment | 18.0.3.5.0 | BUSL-1.1 | Self-service public booking pages (extends the booking core, `bf_booking`) |
| `bf_appointment_google_meet` | Symbifox Appointment — Google Meet | 18.0.1.1.1 | LGPL-3 | Adds Google Meet as a videoconference provider on appointment types. The Meet is attached to the host's own Google Calendar event; Nextcloud Talk is the fallback. |
| `bf_appointment_meeting` | Symbifox Appointment Agenda | 18.0.1.2.0 | BUSL-1.1 | Creates the meeting agenda when an appointment is booked, and hands the booker its link |
| `bf_appointment_poll` | Symbifox Appointment Polls | 18.0.1.20.1 | BUSL-1.1 | Availability polling: propose slots, collect answers, book the meeting |
| `bf_appointment_visit` | Symbifox Property Showings | 18.0.1.2.3 | BUSL-1.1 | Showing appointments for real estate: seller availability, visit register, approval loop, occupied dwellings |
| `bf_appointment_visit_property` | Visites de propriétés — pont Immeubles | 18.0.1.0.0 | LGPL-3 | Show a dwelling from your portfolio without retyping its address: address, occupant and the 24-hour notice for a rented unit come from the Immeubles socle |
| `bf_approval` | Approvals | 18.0.1.1.2 | BUSL-1.1 | Ask several people, inside or outside the company, to approve any record, and follow who has answered without a spreadsheet |
| `bf_approval_document` | Approvals - Document versions | 18.0.1.0.1 | BUSL-1.1 | Ask colleagues and outside guests to approve a document version before it is approved or published |
| `bf_approval_meeting` | Approvals - Meeting notes | 18.0.1.0.1 | BUSL-1.1 | Ask the participants of a meeting, outside guests included, to approve its notes |
| `bf_approval_sign` | Approvals - Signature | 18.0.1.0.1 | BUSL-1.1 | Let outside guests answer an approval request by signing the document with Sign, each on their own copy |
| `bf_apps_menu` | Menu des applications cherchable | 18.0.1.2.0 | LGPL-3 | The apps menu becomes a keyboard-searchable grid of icons; on a phone, Odoo's own drawer gets the same search field |
| `bf_attachment_version` | Versionnement des pièces jointes | 18.0.1.2.0 | BUSL-1.1 | Keeps the previous content whenever an attachment is overwritten |
| `bf_authentik_offboarding` | Authentik — départs | 18.0.1.0.4 | BUSL-1.1 | An account disabled in Authentik archives its Odoo user; disarmed by default, five guards |
| `bf_automation` | Automatisations : journal et explications | 18.0.3.0.3 | BUSL-1.1 | Voir pourquoi une règle a déclenché, qui l'a modifiée, ce qui gouverne un dossier, et en construire sans écrire de code |
| `bf_avatar` | Symbifox Avatars | 18.0.1.1.0 | BUSL-1.1 | An avatar in your house style for anyone without a photo, and a builder to make your own |
| `bf_avatar_gamification` | Symbifox Avatars pour Fox Quest | 18.0.1.0.1 | BUSL-1.1 | Unlock avatar parts with the XP earned in Fox Quest |
| `bf_avatar_school` | Symbifox Avatars at School | 18.0.1.0.0 | BUSL-1.1 | A minor student's avatar, without a beard or a bald head |
| `bf_babillard` | Babillard | 18.0.1.9.0 | BUSL-1.1 | Announcements with an audience, an expiry date and named read receipts, with a confidential reporting path |
| `bf_babillard_appointment_poll` | Noticeboard: availability poll | 18.0.1.0.2 | BUSL-1.1 | An editor announces on the feed that a date poll is looking for answers |
| `bf_babillard_celebrations` | Babillard : célébrations | 18.0.1.1.0 | BUSL-1.1 | A delivered group greeting card appears on the noticeboard |
| `bf_babillard_discuss` | Noticeboard: Discuss Announcements | 18.0.1.0.1 | BUSL-1.1 | A noticeboard post is announced in the Discuss channel of its audience |
| `bf_babillard_event` | Babillard : événements | 18.0.1.1.0 | BUSL-1.1 | Upcoming events appear on the noticeboard and follow their changes |
| `bf_babillard_gamification` | Babillard : reconnaissance | 18.0.1.1.0 | BUSL-1.1 | A badge given by a colleague appears on the noticeboard |
| `bf_babillard_home` | Babillard : accueil | 18.0.1.0.3 | BUSL-1.1 | What you still have to read, on the dashboard |
| `bf_babillard_pulse` | Babillard : pulse | 18.0.1.1.0 | BUSL-1.1 | The displayable results of a closed pulse wave appear on the noticeboard |
| `bf_babillard_survey` | Noticeboard: Odoo surveys | 18.0.1.1.1 | BUSL-1.1 | An editor announces an open Odoo survey on the feed, with its link — and an open live session, with its join code |
| `bf_bi` | BF BI | 18.0.1.9.0 | BUSL-1.1 | Design and edit dashboards on screen, straight from Odoo's views, with external sources: Excel, Nextcloud, OneDrive, Google Sheets, web APIs, PostgreSQL |
| `bf_bi_cx` | BF BI - Customer experience | 18.0.1.0.3 | BUSL-1.1 | Customer experience dashboard: NPS, responses, complaints and resolution time |
| `bf_bi_hosting` | BF BI - Hosting | 18.0.1.1.0 | BUSL-1.1 | Hosting dashboard: services, uptime, backups, storage, expiring domains |
| `bf_bi_hour_bank` | BF BI - Hour banks | 18.0.1.0.4 | BUSL-1.1 | Hour banks dashboard: balances computed by the hour bank module, adjustments |
| `bf_bi_report` | BF BI Reports | 18.0.1.0.4 | BUSL-1.1 | Power BI style reports on named measures: slicers, cross-filtering, drill-through, rich visuals |
| `bf_bi_timesheet` | BF BI - Professional services | 18.0.1.0.3 | BUSL-1.1 | Professional services dashboard: hours, revenue, labour cost and margin |
| `bf_bloc_notes` | BF Bloc-notes | 18.0.4.6.7 | LGPL-3 | Rich quick notes with multi-record links, sharing with named people, groups and channels, one-click activity conversion, free colors and three layouts, keyboard shortcuts, and systray icon (Alt+N) |
| `bf_blog_announce` | Blog Announcements | 18.0.1.0.0 | BUSL-1.1 | Announce each new blog post once, by email, to consenting contacts and to the subscribers of a mailing list |
| `bf_booking` | Symbifox Booking Core | 18.0.2.2.9 | BUSL-1.1 | Booking core of the appointment family: bookable types, resources and combinations, availability, booking lifecycle, minimal portal |
| `bf_bookmarks` | Signets partagés | 18.0.1.7.3 | BUSL-1.1 | Company, team and personal bookmarks kept in Odoo and carried to the browser by the Symbifox extension |
| `bf_budget` | Budgets opérationnels | 18.0.1.5.1 | BUSL-1.1 | Operating budget by ledger position, compared against actual and committed spend |
| `bf_budget_analytic` | Budgets opérationnels — second axe analytique | 18.0.1.0.0 | BUSL-1.1 | Unfolds a budget line into the analytic lines it reads, each viewer under their own rights, and shows the hours beside the dollars |
| `bf_budget_campaign` | Budgets opérationnels — campagnes | 18.0.1.2.1 | BUSL-1.1 | Ties a campaign to an analytic account: it knew what it earned, now it knows what it spent |
| `bf_budget_dashboard` | Budgets opérationnels — tuile tableau de bord | 18.0.1.0.1 | BUSL-1.1 | Home-screen tile: open-budget consumption, flagged lines and variance against the theoretical |
| `bf_budget_digest` | Budgets opérationnels — digest quotidien | 18.0.1.0.1 | BUSL-1.1 | Daily digest section: the flagged lines of the open budgets the recipient is responsible for |
| `bf_budget_expense` | Budgets opérationnels — notes de frais | 18.0.1.1.0 | BUSL-1.1 | Approved expense reports count as committed before they are posted |
| `bf_budget_forecast` | Budgets opérationnels — prévision glissante | 18.0.1.1.0 | BUSL-1.1 | A forecast re-made every month over 12 to 18 months, with comparable vintages |
| `bf_budget_forecast_subscription` | Prévision glissante — amorce par les engagements datés | 18.0.1.1.1 | BUSL-1.1 | Seeds the forecast from the dated renewal calendar instead of a flat average |
| `bf_budget_purchase` | Budgets opérationnels — bons de commande | 18.0.1.1.0 | BUSL-1.1 | Confirmed purchase orders count as committed until a posted bill carries them, and their planned dates feed the calendar |
| `bf_budget_subscription` | Budgets opérationnels — engagements récurrents | 18.0.1.4.2 | BUSL-1.1 | Subscriptions become a calendar of dated commitments the budget can count early |
| `bf_bureau` | BF Bureau — vues multi-panneaux | 18.0.3.3.2 | LGPL-3 | User-configurable dashboards ("desks") with multi-pane Odoo actions, six layouts, keyboard shortcuts, time slots, and a sidebar |
| `bf_calculator` | BF Calculatrice | 18.0.1.3.2 | LGPL-3 | Top-bar calculator: history, labels in the math, reverse tax, hours, dates, Bank of Canada rates, post to chatter |
| `bf_calendar_address` | BF Calendar — the address comes from the address book | 18.0.1.0.0 | LGPL-3 | A meeting with a customer gets the customer's address as its place, taken from the address book, on one line a phone can turn into directions. Suggested, never imposed: the picker lists the addresses already on file, and a place typed or picked by hand is never overwritten. |
| `bf_calendar_block` | BF Calendar Work Blocks | 18.0.1.1.0 | LGPL-3 | Book typed blocks of time (focus, production, meeting slot, catch-up), each with its own pictogram and colour in the calendar, and carried to other calendars as a category. |
| `bf_calendar_block_appointment` | BF Calendar Work Blocks - Online Booking | 18.0.1.0.2 | LGPL-3 | Meeting slots booked in your calendar open online booking times, on top of your working hours. |
| `bf_calendar_block_meeting` | BF Calendar Work Blocks - Meetings | 18.0.1.0.0 | LGPL-3 | Work blocks (focus, production, meeting slot, catch-up) need neither an agenda nor minutes, and stay off the meetings dashboard. |
| `bf_calendar_caldav_snooze` | BF Calendar CalDAV Snooze Bridge | 18.0.1.2.0 | LGPL-3 | RFC 9074 bridge: mirror calendar reminder snooze/dismiss between Odoo and Nextcloud CalDAV (.ics VALARM) |
| `bf_calendar_hold` | BF Calendar Held Slots | 18.0.1.1.4 | LGPL-3 | Hold several candidate slots for a meeting that has to move, see them on the meeting and in their own colour, and move the meeting to the one that is chosen: the others are released. |
| `bf_calendar_invite` | BF Calendar — usable invitations | 18.0.7.7.0 | LGPL-3 | Branded calendar invitations written in the guests' language, carrying the .ics and a link to the attendee's invitation page, plus a prefilled SMS body. |
| `bf_calendar_leave` | BF Calendar - Time off | 18.0.1.0.0 | LGPL-3 | Book your time off in the calendar: the out-of-office reply, declined invitations and your absence status follow, and your booking pages say you are away. Chosen appointment types stay open during your time off, on your meeting slots only. |
| `bf_calendar_mobile` | Symbifox — Agenda mobile | 18.0.3.11.0 | LGPL-3 | Calendar, deadlines and activities for a mobile client, carrying what CalDAV cannot: the meeting agenda, the minutes, the RSVP, the two reminder gestures and the desktop meeting gestures (cancel, notify, POKE, duplicate, trash) |
| `bf_calendar_nc_talk` | BF Calendar — Nextcloud Talk button | 18.0.1.3.0 | LGPL-3 | Adds a '+ Nextcloud Talk' button next to '+ Odoo meeting' on calendar events. Creates a public Talk conversation via the Spreed OCS API and writes the room URL into videocall_location. |
| `bf_calendar_privacy` | Agenda — Consentement à l'enregistrement des invités | 18.0.1.2.0 | BUSL-1.1 | Guests' consent to the recording of meetings: refusals blocked before recording, an optional per-company notice with a signed refusal link, a verbal refusal recorded by the organiser. |
| `bf_calendar_share` | BF Calendar Sharing | 18.0.1.3.0 | LGPL-3 | Choose what each colleague sees of your calendar: availability only, titles and locations, all details, or the right to edit. |
| `bf_calendar_share_dav` | BF Calendar Sharing - Odoo calendars | 18.0.1.0.0 | LGPL-3 | Choose which of your Odoo calendars a calendar sharing link shows. |
| `bf_calendar_share_nextcloud` | BF Calendar Sharing - Nextcloud calendars | 18.0.1.1.0 | LGPL-3 | Choose which Nextcloud calendars a calendar sharing link shows. |
| `bf_calendar_share_subscribe` | BF Calendar Sharing - Subscribed calendars | 18.0.1.0.0 | LGPL-3 | Choose which subscribed outside calendars (Google, Outlook, another Symbifox) a calendar sharing link shows. |
| `bf_calendar_subscribe` | BF Calendar Subscriptions | 18.0.1.1.0 | LGPL-3 | Show calendars published elsewhere (Outlook, Google, Apple) in the Odoo calendar, read only, and keep their busy times out of online booking. |
| `bf_calendar_subscribe_absence` | BF Calendar Subscriptions - Out of office | 18.0.1.0.0 | LGPL-3 | Repeated events of a subscribed calendar (public holidays) do not turn on the out-of-office replies. |
| `bf_calendar_trash` | BF Calendar — trash | 18.0.1.0.2 | LGPL-3 | Deleted and archived meetings go to a trash, where they can be restored or deleted for good. A meeting moved to the trash leaves Nextcloud with it, and comes back there when restored. |
| `bf_capture` | Captation audio | 18.0.1.4.3 | BUSL-1.1 | Record a meeting or a memo from a phone; the server names the file and drops it where the rest is already automatic |
| `bf_celebrations` | Célébrations | 18.0.2.2.1 | BUSL-1.1 | Tableaux de vœux collectifs, calendrier des occasions, et le consentement de la personne qu'on souligne |
| `bf_celebrations_email` | Célébrations : groupes de destinataires | 18.0.1.0.0 | LGPL-3 | Tend une carte de fête aux groupes de destinataires du composeur de courriels |
| `bf_charge` | Plan de charge | 18.0.1.3.0 | BUSL-1.1 | What is actually left to do, placed on weeks, against a declared capacity rather than a guessed one |
| `bf_chatter_chronological` | BF Chatter Chronological View | 18.0.4.2.0 | LGPL-3 | Sort the chatter feed by the email's original Date header instead of insertion id (Python `_order` + `_message_fetch` + JS `Thread.fetch*` patch); cogwheel action to re-parse lost Date headers from quoted body content |
| `bf_chatter_send_now_force` | BF Chatter — Force Send on Scheduled Send Now | 18.0.1.0.0 | LGPL-3 | The "Send Now" button on a scheduled chatter message sends immediately instead of waiting up to 5 min for the mail queue cron (restores parity with the daily auto-send cron) |
| `bf_chatter_target` | BF Cible de chatter | 18.0.1.2.0 | LGPL-3 | One search box to pick the record an importer posts onto: every chatter-bearing model at once, no model or project to choose first, pasted Odoo URLs and shorthands resolved inline |
| `bf_chatter_timesheet` | Symbifox — Feuille de temps depuis le chatter | 18.0.1.3.0 | LGPL-3 | Checkbox in the chatter composer to log a timesheet entry alongside an internal note. |
| `bf_claude_chat` | Gen | 18.0.1.48.1 | BUSL-1.1 | Chat with Gen, the AI assistant, directly inside Odoo |
| `bf_claude_chat_cockpit` | Gen — Cockpit | 18.0.1.1.0 | BUSL-1.1 | Admin view of Gen sessions: stream failures and token usage |
| `bf_claude_chat_digest` | Gen — consommation Claude dans le digest quotidien | 18.0.1.3.1 | BUSL-1.1 | Daily digest sections: Claude usage per account (windows, reset, probe state) and the recipient's Gen conversations to follow |
| `bf_collabora_online` | Collabora Online, correctifs Blue Fox | 18.0.1.4.0 | BUSL-1.1 | Five fixes layered on the upstream Collabora connector, without forking it |
| `bf_color` | BF Color | 18.0.1.1.2 | LGPL-3 | Free colors resolved per user, per company and by automatic rules, with saved swatches |
| `bf_color_calendar` | BF Color for Calendar | 18.0.1.0.0 | LGPL-3 | A free color on meeting types, shown on the events' tags |
| `bf_color_crm` | BF Color for CRM | 18.0.1.0.0 | LGPL-3 | Free colors on CRM tags and opportunities |
| `bf_color_helpdesk` | BF Color for Helpdesk | 18.0.1.0.0 | AGPL-3 | Free colors on helpdesk tags, teams and tickets |
| `bf_color_hr` | BF Color for Employees | 18.0.1.1.0 | LGPL-3 | A free color on each employee and employee tag, followed by every agenda that sorts by employee |
| `bf_color_hr_skills` | BF Color for Skills | 18.0.1.0.0 | LGPL-3 | A free color on skill types |
| `bf_color_project` | BF Color for Projects | 18.0.1.0.0 | LGPL-3 | Free colors on project tags, tasks and projects, and tasks colored by their tags |
| `bf_contact_absence` | Symbifox Absences des contacts | 18.0.1.1.1 | BUSL-1.1 | Savoir qu'un contact est absent avant de lui écrire, de lui texter ou de l'appeler |
| `bf_contact_absence_autoreply` | Symbifox Répondeur d'absence sur statut | 18.0.1.1.1 | BUSL-1.1 | Declare yourself away once, and the responder, the calendar and the return all follow |
| `bf_contact_absence_calendar` | Symbifox Absences des contacts : calendrier Nextcloud | 18.0.1.2.1 | BUSL-1.1 | Proposer les absences notées à la main dans un calendrier Nextcloud |
| `bf_contact_absence_mail` | Symbifox Absences des contacts : lecture des répondeurs | 18.0.1.1.1 | BUSL-1.1 | Reconnaître les répondeurs d'absence reçus et proposer la période au lieu de l'écrire |
| `bf_contact_absence_phone` | Symbifox Absences des contacts : téléphone SIP | 18.0.1.1.0 | BUSL-1.1 | The contact-absence banner in the browser phone, on the person on the line: see they are away before you call |
| `bf_contact_absence_sms` | Symbifox Absences des contacts : Messagerie SMS | 18.0.1.1.0 | BUSL-1.1 | Voir qu'un contact est absent avant de lui texter |
| `bf_contact_enrichment` | Contact Enrichment | 18.0.2.7.0 | BUSL-1.1 | Business cards (OCR) from the desktop or an installable mobile page, email signatures, LinkedIn profiles, companies completed by an online search by Gen, vCard import, duplicate detection and completeness scoring, powered by Gen |
| `bf_contact_enrichment_autocomplete` | Contact Enrichment: Odoo Autocomplete | 18.0.1.1.0 | BUSL-1.1 | Without autocomplete credit, a company picked from Odoo's suggestions is completed by Gen after it is saved, instead of an invitation to buy credit |
| `bf_corporate_governance` | Symbifox Corporate Governance | 18.0.2.0.1 | LGPL-3 | The minute book of a corporation or an association kept in Odoo: board, shareholder and members' resolutions, registers and a compliance calendar |
| `bf_credentials` | Symbifox Credentials | 18.0.3.2.2 | LGPL-3 | Encrypted per-project credential vault, with rotation, expiry and a second-factor register |
| `bf_credit_identity` | Credit & Identity | 18.0.1.1.1 | LGPL-3 | Check your credit files and protect your identity: a guide to your rights in Quebec and Canada, with private reminders |
| `bf_crm_project` | Tasks linked to opportunities | 18.0.1.0.0 | BUSL-1.1 | Link project tasks to CRM opportunities: Opportunity field on the task, Tasks button and next task deadline on the opportunity |
| `bf_cx` | Expérience client | 18.0.1.14.1 | BUSL-1.1 | Customer experience measurement: NPS programs, continuous feedback, complaints and consent-tracked testimonials |
| `bf_cx_ai` | Expérience client : analyse IA des verbatims | 18.0.1.2.4 | LGPL-3 | Sentiment, themes and a one-line summary of customer comments, through the AI bridge |
| `bf_cx_appointment` | Expérience client : feedback post-rendez-vous | 18.0.1.3.2 | BUSL-1.1 | Three-smiley feedback request when an appointment is completed (opt-in) |
| `bf_cx_crm` | Expérience client - sondage post-perte CRM | 18.0.1.2.0 | BUSL-1.1 | Automatic win/loss survey when a CRM opportunity is marked lost |
| `bf_cx_dashboard` | Expérience client - tuile tableau de bord | 18.0.1.2.1 | BUSL-1.1 | NPS tile with pending detractors and open complaints on the Symbifox dashboard |
| `bf_cx_digest` | Expérience client - digest quotidien | 18.0.1.3.0 | BUSL-1.1 | Customer-experience section (follow-ups, complaints, NPS) in the daily digest |
| `bf_cx_fundraising` | Expérience client : sondage donateur | 18.0.1.1.0 | AGPL-3 | Donor experience survey after a donation is confirmed (fundraising suite) |
| `bf_cx_gamification` | Expérience client : XP Fox Quest | 18.0.1.1.0 | BUSL-1.1 | Fox Quest XP for closed-loop follow-ups and resolved complaints |
| `bf_cx_helpdesk` | Expérience client - pont Helpdesk | 18.0.1.2.0 | AGPL-3 | Helpdesk tickets from complaints and detractor feedback, with a dedicated Complaints team |
| `bf_cx_hosting` | Expérience client : CSAT post-maintenance | 18.0.1.3.1 | BUSL-1.1 | CSAT request after a completed planned maintenance (opt-in) |
| `bf_cx_mass_mailing` | Expérience client : exclusion des boucles ouvertes (mailing) | 18.0.1.1.0 | BUSL-1.1 | Option to exclude open-CX-loop contacts from a mass mailing |
| `bf_cx_meeting` | Expérience client - feedback post-rencontre | 18.0.1.5.0 | BUSL-1.1 | Three-smiley feedback request after a meeting report is sent to the client |
| `bf_cx_onboarding` | Expérience client : panneau de mise en route | 18.0.1.1.0 | BUSL-1.1 | Onboarding panel to set up the Customer Experience module |
| `bf_cx_portal` | Expérience client : feedback au portail | 18.0.1.1.0 | BUSL-1.1 | Clients view their feedback and submit a comment from the portal |
| `bf_cx_privacy` | Expérience client - pont Vie privée (Loi 25) | 18.0.1.1.1 | BUSL-1.1 | Formal Law 25 consent flow for testimonials through the privacy module |
| `bf_cx_sign` | Expérience client : feedback post-signature | 18.0.1.3.1 | BUSL-1.1 | Three-smiley feedback request when a signature is completed (opt-in) |
| `bf_cx_sms` | Expérience client : invitation de sondage par SMS | 18.0.1.1.0 | BUSL-1.1 | Survey link sent by SMS to contacts without an email address |
| `bf_cx_subscription` | Expérience client : revenu récurrent à risque | 18.0.1.1.1 | BUSL-1.1 | Recurring revenue at risk on the Customer Experience dashboard tile |
| `bf_cx_website` | Expérience client : témoignages sur le site web | 18.0.1.1.0 | BUSL-1.1 | Public /temoignages page rendered dynamically from published testimonials |
| `bf_dark_mode` | Symbifox Dark Mode | 18.0.1.6.0 | LGPL-3 | Dark mode for Odoo using the Symbifox palette |
| `bf_dav_server` | Calendar and contacts sync (CalDAV, CardDAV) | 18.0.1.8.0 | BUSL-1.1 | Thunderbird, Apple Calendar and Contacts, and Android (DAVx5) read and write the Odoo agenda and contacts directly, reminders and their state included |
| `bf_dav_server_color` | BF Calendars for apps - Colors | 18.0.1.0.0 | LGPL-3 | One color per calendar: the color of a calendar for apps paints its events in Odoo's calendar, in the Calendars panel and in calendar apps alike. |
| `bf_dav_server_meeting` | BF Calendars for apps - Meetings | 18.0.1.0.1 | LGPL-3 | Each calendar for apps says whether its events ask for an agenda and minutes. Personal and birthday calendars never do. |
| `bf_default_all_companies` | BF Default All Companies | 18.0.1.0.0 | LGPL-3 | Pre-selects every allowed company in the multi-company switcher on first login |
| `bf_desktop_pairing` | Symbifox Desktop Pairing | 18.0.1.0.0 | LGPL-3 | Device pairing for Blue Fox OS desktop widgets |
| `bf_devices` | Symbifox Appareils | 18.0.1.3.0 | BUSL-1.1 | Every device paired to a person, across modules, on one portal page, and the gesture that revokes them all |
| `bf_discuss_mobile` | Symbifox — Mobile Discussions | 18.0.1.3.1 | LGPL-3 | Colleague conversations (Discuss) in Symbifox Mobile, with push notifications to the phone |
| `bf_document_approval` | Documents — Approbation à plusieurs | 18.0.1.3.2 | BUSL-1.1 | A policy is published only once everyone who had to weigh in has done so, and its distribution follows the RACI recorded in the knowledge matrix |
| `bf_document_export` | Policies & Procedures Export | 18.0.1.1.5 | BUSL-1.1 | Reproduce the policy and procedure registry as a folder tree: ZIP export with best-practice templates, classification plans, master list and manifest |
| `bf_document_export_nextcloud` | Policies & Procedures Export - Nextcloud | 18.0.1.2.2 | BUSL-1.1 | Deposit the exported registry in a Nextcloud folder (only what changed, never overwriting, never deleting) and read the Nextcloud files behind external documents |
| `bf_document_nextcloud_sync` | Document Nextcloud Sync | 18.0.1.7.1 | LGPL-3 | Document sync between Odoo and Nextcloud via WebDAV |
| `bf_document_portal` | Documents — Portail d'accusé de réception | 18.0.1.1.0 | LGPL-3 | Portal where the recipient of a distributed policy or procedure reads it and acknowledges receipt, with or without an account. |
| `bf_document_protection` | BF Document Protection | 18.0.2.3.0 | LGPL-3 | Password, watermark and restrictions on the PDFs of a mandate, by document type |
| `bf_document_protection_document_portal` | BF Document Protection - Distributed documents portal | 18.0.1.0.1 | LGPL-3 | Distributed documents of a protected mandate leave the portal locked with its password |
| `bf_document_protection_export_nextcloud` | BF Document Protection - Registry export to Nextcloud | 18.0.1.0.0 | BUSL-1.1 | A protected mandate's documents reach Nextcloud locked when the registry is exported there |
| `bf_document_protection_gantt` | BF Document Protection - Timelines | 18.0.1.0.0 | LGPL-3 | Timeline PDFs of a protected mandate leave with its password, watermark and restrictions |
| `bf_document_protection_nextcloud` | BF Document Protection - Nextcloud | 18.0.1.0.0 | LGPL-3 | PDFs of a protected mandate leave locked when Odoo deposits them on Nextcloud |
| `bf_document_protection_nextcloud_browser` | BF Document Protection - Nextcloud file browser | 18.0.1.0.0 | LGPL-3 | A protected mandate's PDFs leave locked when the Nextcloud file browser sends them |
| `bf_document_protection_portal` | BF Document Protection - Portal | 18.0.1.0.0 | LGPL-3 | PDFs of a protected mandate served on the portal leave locked with its password |
| `bf_document_protection_process` | BF Document Protection - Process maps | 18.0.1.0.1 | LGPL-3 | Process map PDFs of a protected mandate leave with its password, watermark and restrictions |
| `bf_document_protection_process_portal` | BF Document Protection - Process map portal | 18.0.1.0.0 | LGPL-3 | Step files of a protected mandate's process map leave the client portal locked |
| `bf_document_protection_securetransfer` | Document protection: secure transfer | 18.0.1.1.0 | BUSL-1.1 | Secure transfers of a protected mandate: PDFs encrypted with the mandate's password, and the password handed to the client in a message that opens once |
| `bf_document_protection_sign` | BF Document Protection - Electronic signature | 18.0.1.0.0 | BUSL-1.1 | Signed documents of a protected mandate leave locked with its password, their seal still valid |
| `bf_document_request` | Secure Transfer: Document Requests | 18.0.1.2.4 | BUSL-1.1 | Request documents from a client by email or text message, which they photograph or attach from their phone or computer: catalogue, deadline, per-document retention, hash-chained log |
| `bf_document_request_privacy` | Document Requests: Privacy Bridge (Quebec Law 25) | 18.0.1.1.1 | BUSL-1.1 | Attach the expiry policy to the retention schedule, and record in the destruction register what a request's expiry deletes |
| `bf_echeancier` | Échéancier | 18.0.1.1.0 | BUSL-1.1 | What comes due: the coming weeks' recurring tasks on a single timeline, overdue items first. |
| `bf_echeancier_hosting` | Échéancier : porte Hébergement | 18.0.1.0.1 | BUSL-1.1 | The schedule ahead under Hosting > Maintenance. |
| `bf_editorial` | Atelier éditorial | 18.0.1.12.1 | BUSL-1.1 | Editorial calendar, measured cadence and publication gates for the blog: state is derived, only decisions are stored |
| `bf_editorial_audience` | Atelier éditorial — audience | 18.0.1.3.0 | BUSL-1.1 | An article's readership once the crawlers Odoo does not recognise are taken out, recorded daily before the visitor purge takes the trace away |
| `bf_editorial_audience_privacy` | Atelier éditorial — audience : pont vie privée (Loi 25) | 18.0.1.0.0 | BUSL-1.1 | Déclarer au registre des traitements la chaîne d'agent utilisateur relevée sur les visiteurs du site, en régler la durée par une politique de conservation, et inscrire chaque effacement au registre de destruction |
| `bf_editorial_bluesky` | Atelier éditorial — Bluesky | 18.0.1.1.0 | BUSL-1.1 | Post to Bluesky from the editorial workshop, over the AT protocol with an app password |
| `bf_editorial_genfox` | Atelier éditorial — Gen | 18.0.1.5.0 | BUSL-1.1 | Article suggestion, review and expansion by Gen, as proposals a human reads before applying |
| `bf_editorial_linkedin` | Atelier éditorial — LinkedIn | 18.0.1.1.0 | BUSL-1.1 | Post to LinkedIn from the editorial workshop, over the versioned API with a member token |
| `bf_editorial_manual` | Atelier éditorial — canal manuel | 18.0.1.2.0 | BUSL-1.1 | A channel fed by hand: the text is written and proofread in Odoo, the posting happens on the network |
| `bf_editorial_social` | Atelier éditorial — réseaux sociaux | 18.0.1.7.0 | BUSL-1.1 | Deferred distribution to social networks from the editorial workshop, with a no-duplicate guarantee and measurement coming back |
| `bf_email_management` | Gestion des courriels | 18.0.11.96.0 | BUSL-1.1 | Unified IMAP inbox + Odoo chatter projection, two-pane OWL folder browser (Apple Mail / Thunderbird), bulk per-row target inference |
| `bf_email_management_cc_bcc` | Gestion des courriels : copie conforme et cachée | 18.0.1.1.0 | AGPL-3 | Cc, Bcc, quoted replies and « Reply all » for Email Management: the AGPL-3 bridge to two OCA mail modules |
| `bf_email_privacy` | Gestion des courriels — pont Vie privée (Loi 25) | 18.0.3.5.0 | BUSL-1.1 | Rétention et destruction du contenu de bf.email, adossées au calendrier de conservation, avec inscription au registre |
| `bf_email_systray` | Boîte de réception bf.email — barre Odoo | 18.0.2.3.0 | LGPL-3 | Systray button opening the bf.email inbox with a (read + unread) counter |
| `bf_employee_experience` | Expérience employé | 18.0.1.1.3 | BUSL-1.1 | Benefits catalogue, rule-based eligibility, usage register and retention indicators |
| `bf_employee_experience_dashboard` | Expérience employé — tuile tableau de bord | 18.0.1.1.1 | BUSL-1.1 | Benefits take-up, and a count of paid benefits nobody claims |
| `bf_employee_experience_digest` | Expérience employé — digest quotidien | 18.0.1.0.3 | BUSL-1.1 | "Benefits" digest section: pending claims, usages with no entitlement, benefits nobody takes |
| `bf_employee_experience_expense` | Expérience employé — notes de frais | 18.0.1.1.0 | BUSL-1.1 | An approved expense becomes a benefit usage, at real cost |
| `bf_employee_experience_health` | Expérience employé — allergies | 18.0.1.4.0 | BUSL-1.1 | Allergies and food allergies, readable only by the person and by whoever organises |
| `bf_employee_experience_health_privacy` | Expérience employé — allergies, pont vie privée (Loi 25) | 18.0.1.0.1 | BUSL-1.1 | Express consent, retention tied to the employment relationship, destruction on departure |
| `bf_employee_experience_portal` | Expérience employé — portail | 18.0.1.0.0 | BUSL-1.1 | La personne voit à quoi elle a droit, ce qu'elle a pris et ce qu'elle attend, et fait ses demandes elle-même |
| `bf_employee_experience_privacy` | Expérience employé — pont vie privée (Loi 25) | 18.0.1.1.0 | BUSL-1.1 | Declare what the usage register collects, set a retention rule, keep the measurement when the lines go |
| `bf_employee_experience_profile` | Expérience employé : types de profil | 18.0.1.0.0 | BUSL-1.1 | A declared profile type, never guessed, and never a performance assessment |
| `bf_employee_experience_profile_privacy` | Expérience employé : types de profil, pont vie privée (Loi 25) | 18.0.1.0.0 | BUSL-1.1 | Express consent, profiling named, retention tied to the employment relationship, destruction on departure |
| `bf_employee_experience_pulse` | Expérience employé : pulse | 18.0.1.3.3 | BUSL-1.1 | Anonymous mood pulse and eNPS: separate invitation and answer registers, shuffled batch hand-off, and display thresholds that hold because the answers are readable by no one |
| `bf_employee_experience_pulse_meeting` | Expérience employé : avis sur les rencontres | 18.0.1.0.2 | BUSL-1.1 | Attendees say anonymously whether a meeting was the right format, through a continuous pulse campaign |
| `bf_employee_experience_pulse_signalement` | Employee Experience: link to the reporting channel | 18.0.1.0.1 | BUSL-1.1 | The anonymous pulse points whoever wants to be followed up in their own name to the reporting channel; nothing passes from one to the other |
| `bf_employee_photo_age` | Symbifox Âge de la photo des employés | 18.0.1.0.1 | BUSL-1.1 | Know how old an employee's photo is, and remind them to update it |
| `bf_expense_mileage` | Mileage Tiers | 18.0.1.0.3 | BUSL-1.1 | Kilometres at the full rate up to a yearly threshold per employee, then at the reduced rate, as the CRA and Revenu Québec allow |
| `bf_expense_ocr` | Lecture des reçus | 18.0.2.2.0 | BUSL-1.1 | Photograph a meal receipt and let the extraction fill in the total, the taxes and the tip — read on the tenant's own Claude subscription, and nothing is pre-filled unless the receipt's own arithmetic balances |
| `bf_expense_tip` | Pourboire | 18.0.1.1.0 | BUSL-1.1 | The tip on a meal receipt, entered on the expense that carries it and removed from the tax base, so input tax credits are not overstated |
| `bf_expense_trip` | Business Trips | 18.0.1.0.2 | BUSL-1.1 | A business trip gathers its receipts, its meal allowances, its mileage and its hotel folio into one expense report, and an assistant can prepare it |
| `bf_federation` | Fédération | 18.0.1.6.1 | LGPL-3 | Federate two Odoo/Symbifox instances: share an object with the other side, messages and attachments following. The core carries tasks; satellites add deliverables, agendas, process maps and a Discuss channel |
| `bf_federation_discuss` | Fédération : canal de discussion | 18.0.1.1.2 | BUSL-1.1 | Un canal Discuss par objet fédéré, adossé au chatter qui fait foi |
| `bf_federation_document` | Fédération : livrables remis | 18.0.1.2.3 | BUSL-1.1 | Remettre un document à un pair fédéré, daté et versionné, et savoir qu'il l'a lu |
| `bf_federation_gantt` | Fédération : échéanciers | 18.0.1.0.2 | BUSL-1.1 | L'échéancier d'un chantier commun vit chez les deux firmes, et une date déplacée l'est des deux côtés |
| `bf_federation_incident` | Federation: instant ticket | 18.0.1.0.2 | BUSL-1.1 | An error on a managed instance becomes a ticket at its IT provider in one click, personal data stripped before it leaves |
| `bf_federation_incident_helpdesk` | Federation: instant ticket, helpdesk bridge | 18.0.1.0.3 | BUSL-1.1 | On the IT provider's side, each instant ticket becomes a helpdesk ticket, one per distinct error, and its progress goes back to the reporter |
| `bf_federation_meeting` | Fédération : ordres du jour | 18.0.1.2.1 | BUSL-1.1 | L'ordre du jour d'une rencontre paraît chez le pair, qui peut y proposer un sujet |
| `bf_federation_outreach` | Fédération : suivis de démarchage | 18.0.1.0.5 | BUSL-1.1 | L'agence qui démarche pour son client lui montre ses cibles et ses touches, et le client peut en écarter |
| `bf_federation_privacy` | Fédération : avis de violation | 18.0.1.0.1 | BUSL-1.1 | A provider's breach notice lands in the incident register of its paired client, and the acknowledgement comes back with the fingerprint of the version read |
| `bf_federation_privacy_discuss` | Fédération : pas de canal pour un avis de violation | 18.0.1.0.0 | BUSL-1.1 | A federated breach notice has no discussion channel: its thread and the email are the record |
| `bf_federation_process` | Fédération : cartographies | 18.0.1.2.2 | BUSL-1.1 | La cartographie du client vit chez lui, et la version qui suit y arrive toute seule |
| `bf_federation_timesheet` | Fédération : relevés des heures | 18.0.1.0.4 | BUSL-1.1 | Le relevé des heures d'une période, remis au partenaire comme un livrable, avec son accusé de réception |
| `bf_file_viewer_formats` | File Viewer - More Audio and Video Formats | 18.0.1.0.0 | LGPL-3 | Play OGG, Opus, FLAC, WAV, M4A and AAC attachments in Odoo's file viewer, next to the MP3, MP4, WebM and MKV it already plays. |
| `bf_floorplan` | Floor plans | 18.0.1.2.3 | BUSL-1.1 | Office and store floor plans drawn from records: rooms, desks, devices, cables and retail furniture, each shape backed by a form, with a built-in SVG editor, PDF and diagrams.net export |
| `bf_floorplan_hosting` | Plans d'étage : hébergement | 18.0.1.1.2 | LGPL-3 | Hosting endpoints and servers placed on the floor plan, with attention colours and a jump from the device form to its spot |
| `bf_flux` | Flux RSS | 18.0.1.5.0 | BUSL-1.1 | RSS and Atom feeds polled at their own pace, de-duplicated by stable id, sorted by rules per list, delivered by department, project or person in Discuss and a twice-daily, daily or weekly digest assembled per delivery category, with a card reader where opened items leave the to-read list, and watched topics (your company, brands, clients) searched in the news with namesakes set aside |
| `bf_flux_babillard` | Flux RSS : babillard | 18.0.1.0.1 | BUSL-1.1 | Turns a retained feed item into a draft noticeboard post addressed to the list's departments; editors only |
| `bf_flux_branding` | Flux RSS : bandeau de la maison | 18.0.1.0.1 | BUSL-1.1 | Gives the RSS digest the house mail layout with its own banner title instead of the company name |
| `bf_flux_hebergement` | Flux RSS : exposition à notre pile | 18.0.1.3.1 | BUSL-1.1 | Crosses each security advisory with the software tracked in Hosting and the services running: installed version against affected version, embedded components by their own version, an alert to Hosting managers when it affects you, a one-click update task, and a Threat Matrix, stack bulletin and per-client view |
| `bf_flux_ia` | Flux RSS : tri par IA | 18.0.1.3.1 | BUSL-1.1 | Second sort after a list's rules: a language model scores each retained item 0-100 with a one-line reason and flags what cannot wait, sending an email alert behind freshness, one-per-event and daily-cap guards; an outage never blocks delivery |
| `bf_flux_nextcloud` | Flux RSS : corpus Nextcloud | 18.0.1.0.2 | BUSL-1.1 | Deposits what a list retains into a Nextcloud folder as monthly Markdown files per source, with an index, for a knowledge base read by an agent |
| `bf_flux_partage` | Flux RSS : partage externe | 18.0.1.0.3 | BUSL-1.1 | Secret share links without login: a public card page and the same items as RSS, one link per recipient, with expiry, visit count and revocation |
| `bf_follower_cleanup` | BF — Hygiène des notifications (abonnés et activités internes) | 18.0.2.3.0 | LGPL-3 | Crons that remove non-employee followers (customers keep their own invoices, so the portal shows them) and unsubscribe users from the leads they do not sell, plus a guard that never emails an activity notification to a portal account |
| `bf_food_allergen` | Symbifox: food allergens | 18.0.1.1.0 | BUSL-1.1 | One shared list of Health Canada's priority food allergens for the Symbifox food modules |
| `bf_fundraising_core` | Levée de fonds — Cœur | 18.0.1.1.0 | AGPL-3 | Donor management and fundraising structure (Funds / Campaigns / Appeals / Packages) on top of the Donation module — comparable to Raiser's Edge |
| `bf_fundraising_web` | Levée de fonds — Web & Portail donateur | 18.0.1.1.1 | AGPL-3 | Public website donation form + donor portal (giving history and official receipt download) |
| `bf_gamification` | Fox Quest | 18.0.3.3.1 | BUSL-1.1 | Gamification system with XP, levels, badges, and rewards |
| `bf_gamification_contact_absence` | Fox Quest : absences déclarées et constance | 18.0.1.0.0 | BUSL-1.1 | A declared, corrected, archived or removed absence recomputes the Fox Quest streak |
| `bf_gamification_helpdesk` | Fox Quest : tickets d'assistance | 18.0.1.0.0 | AGPL-3 | Fox Quest XP, badges and daily challenge for resolved helpdesk tickets |
| `bf_gamification_hr_holidays` | Fox Quest : congés de constance dans Congés | 18.0.1.0.0 | BUSL-1.1 | An approved constance day off becomes a Time Off allocation |
| `bf_gantt` | Échéancier | 18.0.1.7.2 | BUSL-1.1 | Gantt schedules for Odoo Community, on a project or standalone, shareable on the portal without a seat, exportable to branded PDF, PNG, SVG, XLSX and MS Project |
| `bf_health` | Healthy Fox | 18.0.2.7.1 | LGPL-3 | Personal health, training and nutrition: medications, vitals, lab results, screenings, workouts (GPX import), food log (Open Food Facts barcodes), daily metrics and a private mood journal; every record private to its owner |
| `bf_helpdesk` | Symbifox — Helpdesk | 18.0.4.16.5 | AGPL-3 | Branded helpdesk extension: per-team public form, hour-bank ribbon, waiting states, ntfy critical hook, persona panel, knowledge-matrix link, ticket→meeting, IA triage via Gen, CSAT on close, branded portal, dashboard tile, IMAP gateway hardening, SLA + macros + auto-tag + auto-ack, ticket timesheets (hour-bank deduction), branded client updates |
| `bf_helpdesk_digest` | Helpdesk — Section du digest quotidien | 18.0.1.0.5 | LGPL-3 | Adds an « Assistance » section to the daily digest: the reader's open tickets and their daily helpdesk notifications |
| `bf_helpdesk_merge` | Helpdesk — Doublons, fusion et incidents | 18.0.1.3.4 | AGPL-3 | Complete ticket merge (timesheets, attachments, followers, internal notes), duplicate suggestions at creation, parent incidents with a grouped reply |
| `bf_home` | Accueil Symbifox | 18.0.3.2.2 | BUSL-1.1 | Home screen replacing the app grid, ordered by who is blocked: your day, what waits on others, money, risk — every figure opens its filtered list |
| `bf_hosting_mobile` | Blue Fox — Hébergement mobile | 18.0.1.4.1 | LGPL-3 | Alertes d'hébergement pour l'app mobile (lecture seule) |
| `bf_hosting_patch` | Hébergement — Mises à jour du système | 18.0.4.7.2 | LGPL-3 | Fleet update state per installed system — pending packages, kernel, reboots — and applies updates on command via a queue the machines poll |
| `bf_hosting_patch_digest` | Hébergement — Mises à jour système : section du digest | 18.0.1.2.0 | LGPL-3 | Fleet update section for the daily digest: silent when all is well, always present when a machine stops reporting |
| `bf_hosting_status` | Hosting Status Page | 18.0.1.5.0 | BUSL-1.1 | A status page per hosted client, opened by a private link: services, versions, health and recent updates. |
| `bf_hour_bank` | Banque d'heures | 18.0.1.20.0 | BUSL-1.1 | Automated tracking of client hour banks with threshold-based proactive notifications (unbilled hours, % of allocated budget, balance floor) |
| `bf_hour_bank_daily_digest` | Banque d'heures — section du digest quotidien | 18.0.1.0.6 | LGPL-3 | Ajoute une section « Paliers franchis » au digest quotidien |
| `bf_hour_bank_dashboard` | Hour bank: dashboard card | 18.0.1.1.1 | LGPL-3 | Adds an Hour bank card to the dashboard |
| `bf_hour_bank_sale` | Hour bank — Client rate on quotations | 18.0.1.0.0 | BUSL-1.1 | Offer the client's hourly rate on new quotation lines |
| `bf_household_base` | Household Base | 18.0.1.0.0 | LGPL-3 | The household group of a Symbifox Personal instance: who belongs to the household, at most ten accounts, and never an administrator among them |
| `bf_household_family` | Household Family | 18.0.1.2.0 | LGPL-3 | The family of a household instance: members and their roles, children, family papers and emergency cards |
| `bf_household_family_celebrations` | Household Family: Celebrations | 18.0.1.0.1 | LGPL-3 | The birthdays of the household's children, in Celebrations and the calendar |
| `bf_household_family_health` | Household Family: Healthy Fox | 18.0.1.2.0 | LGPL-3 | A child of the household is one record, in the family and in Healthy Fox |
| `bf_impersonate` | Impersonate a User | 18.0.1.1.2 | LGPL-3 | See Symbifox as one of your users, read-only by default, with a reason, a time limit, a notice to the person and a journal no access right can rewrite |
| `bf_impersonate_privacy` | Incarnation — pont Vie privée (Loi 25) | 18.0.1.0.0 | BUSL-1.1 | Finalité, calendrier de conservation et purge du journal des incarnations, avec inscription au registre de destruction |
| `bf_insurance` | Insurance coverage | 18.0.1.2.2 | BUSL-1.1 | The company's insurance policies and bonds with their expiry, renewal reminders, retroactive-date gaps, endorsements and claims, checked against what its line of business usually requires |
| `bf_insurance_agreement` | Insurance coverage: service agreements | 18.0.1.0.1 | BUSL-1.1 | The insurance a service agreement requires, compared with the company's policies in force, and the certificate to give the client |
| `bf_insurance_document_request` | Insurance coverage: document requests | 18.0.1.0.1 | BUSL-1.1 | Ask a partner for its certificate of insurance through a document request, and get a reminder to record it once received |
| `bf_insurance_fleet` | Insurance coverage: fleet | 18.0.1.0.1 | BUSL-1.1 | Which automobile policy covers each vehicle, and the vehicles on the road that none covers |
| `bf_invoice_followup` | Relances de factures | 18.0.1.3.1 | BUSL-1.1 | Suivi et relances des factures clients en retard (statut manuel, activités automatiques, digest hebdomadaire) |
| `bf_invoice_followup_digest` | Recevables en retard — section du digest quotidien | 18.0.1.0.5 | BUSL-1.1 | Ajoute une section « Factures en retard » au digest quotidien et retire le courriel séparé de bf_invoice_followup |
| `bf_invoice_ocr` | Symbifox — Invoice OCR Scanner | 18.0.1.5.0 | BUSL-1.1 | Extract vendor bill data from PDF attachments via the bf_llm gateway |
| `bf_irregularity` | BF Irregularities | 18.0.1.1.0 | BUSL-1.1 | Shared registry of irregularities: late, off-process, hazardous, silent, orphaned or abnormal records |
| `bf_irregularity_digest` | BF Irregularities — Daily digest section | 18.0.1.0.1 | BUSL-1.1 | Adds the reader's open irregularities to the daily digest |
| `bf_irregularity_project` | BF Irregularities — Projects and timesheets | 18.0.1.2.1 | BUSL-1.1 | Detectors for tasks stuck waiting, orphaned tasks and days without a timesheet |
| `bf_jellyfin` | Jellyfin Server | 18.0.1.0.0 | LGPL-3 | Connect Odoo to the organization's Jellyfin media server; the API key stays in Odoo and media are relayed in bounded byte ranges. |
| `bf_job_search` | Job Search | 18.0.1.0.3 | LGPL-3 | Track your job applications with the good habits built in: follow-ups, interviews, thank-you notes, referees and a job search log |
| `bf_key_management` | Symbifox Keys | 18.0.1.0.16 | BUSL-1.1 | Who holds which key, card or remote of the premises, which doors each one opens, and nothing forgotten when someone leaves |
| `bf_kitchen` | Symbifox: kitchen | 18.0.1.4.2 | BUSL-1.1 | Kitchen management for restaurants, caterers and kitchens: recipes and plate cost from the last vendor bill, kitchen counts and losses, theoretical/actual variance, supplier orders by delivery day, menu engineering by popularity and margin |
| `bf_kitchen_display` | Symbifox: kitchen display | 18.0.1.0.0 | BUSL-1.1 | The dishes a waiter sends from Odoo's register reach a kitchen screen, station by station: to do, in progress, ready, served; a dish cancelled after it was sent is a loss the cook decides on |
| `bf_kitchen_host` | Symbifox: host stand | 18.0.1.0.0 | BUSL-1.1 | The host seats the guests on Odoo's floor plan: sections in turn by server, a waiting list that quotes the wait from the real length of meals, the kitchen's pace in view; guests' names and notes erased after the service |
| `bf_kitchen_pos` | Symbifox: kitchen and register | 18.0.1.2.0 | BUSL-1.1 | Dishes sold at Odoo's register take their ingredients out of the kitchen stock; a dish refunded at the register is a loss, not stock back on the shelf; the register shows a dish's allergens |
| `bf_kitchen_sale` | Symbifox: kitchen and sales | 18.0.1.1.0 | BUSL-1.1 | Dishes sold on quotations and invoices take their ingredients out of the kitchen stock, an invoice with no sales order too |
| `bf_kitchen_sales_import` | Symbifox: kitchen sales from another register | 18.0.1.1.0 | BUSL-1.1 | The sales of a register that is not Odoo's, imported from its CSV or Excel export, take the dishes' ingredients out of the kitchen stock |
| `bf_kitchen_school_meal` | Symbifox: kitchen and school meals | 18.0.1.2.0 | BUSL-1.1 | A meal of the school menu points to its kitchen dish: cost and allergens from the recipe, the meals served leave the stock |
| `bf_labour_relations` | Labour Relations | 18.0.1.1.0 | BUSL-1.1 | Certification, collective agreement, seniority, grievances and union dues, from the employer's side as much as the union's |
| `bf_labour_relations_employer` | Labour Relations: employer side | 18.0.1.2.0 | BUSL-1.1 | Obligations and reminders, the posted seniority list, job postings and movements, dues remittance preparation, the joint committee |
| `bf_labour_relations_union` | Labour Relations: union side | 18.0.1.1.0 | BUSL-1.1 | Memberships, dues collected and reconciled, meetings and votes, stewards and release time, the grievance seen from the complainant |
| `bf_letter_writer` | Letter Writer | 18.0.2.2.2 | BUSL-1.1 | Branded official-letter editor: 5 letterhead modes, field merge (`{{ }}`), a library of 12 everyday business letters and quick-text blocks in French and English, email + PDF send |
| `bf_lexend` | Lexend Typeface | 18.0.3.1.2 | LGPL-3 | Self-hosted Lexend font (two weights, WOFF2 on screen, TTF in PDFs) for the backend and website, plus a Lexend option on the company font for PDF reports |
| `bf_link_tracker_no_cache` | Link Tracker: redirect without cache | 18.0.1.0.0 | LGPL-3 | Short links /r/ answer with a 302 that browsers do not cache, so changing a link's destination reaches everyone |
| `bf_linkpage` | Pages de liens | 18.0.10.2.0 | BUSL-1.1 | Public link page for a person, a client organisation or a one-off, whose links are resolved from your own records rather than retyped, with a branded QR code for email signatures |
| `bf_list_open_new_tab` | Ouvrir une ligne de liste dans un nouvel onglet | 18.0.1.1.1 | LGPL-3 | Ctrl+click, Cmd+click or middle-click on a list row opens the record in a new tab, like a link; My Activities opens the related document |
| `bf_live_base` | Séance en direct : le socle | 18.0.1.1.0 | BUSL-1.1 | The projected palette, the contrast calculation and the brand ramp, shared by every live-session screen |
| `bf_llm` | Symbifox — LLM Provider | 18.0.1.2.0 | LGPL-3 | Provider-agnostic LLM access (chat + document/vision extraction) for Symbifox modules |
| `bf_mail_company_voice` | Company Voice for Automatic Notices | 18.0.1.2.0 | LGPL-3 | Automatic notices speak for the company, never as « Public user » or a bot. |
| `bf_mail_import` | BF Import courriel (.eml) | 18.0.1.5.2 | LGPL-3 | Import .eml files into the Odoo chatter |
| `bf_mail_link_rewrite` | Tracked links in outgoing emails | 18.0.1.0.0 | BUSL-1.1 | Replace the links of outgoing emails by tracked short links, and change where they lead after sending |
| `bf_mail_subject_clean` | BF Nettoyage des sujets de courriel | 18.0.1.2.0 | LGPL-3 | Prevents "Re: Re: Re:" stacking on subjects sent through the chatter |
| `bf_mail_tracking_guard` | Garde RPC de mail_tracking | 18.0.1.0.0 | AGPL-3 | Ferme au RPC les trois méthodes publiques de mail_tracking qui écrivent en sudo (send_email, smtp_error, event_create) |
| `bf_mail_vigie` | BF Vigie courriels (re-router) | 18.0.2.4.1 | BUSL-1.1 | "Re-route" button on `bf.email` to move a misrouted email to the correct chatter |
| `bf_mailing_list_guard` | Garde de liste des mailings | 18.0.1.0.0 | LGPL-3 | Refuse d'envoyer un mailing aux contacts de mailing qui n'a pas de condition de liste, ou qui vise des contacts hors de ses listes |
| `bf_mailing_signup` | Inscription publique à une liste d'envoi | 18.0.1.5.0 | LGPL-3 | Plain-HTML newsletter sign-up form with double opt-in, no reCaptcha and no third-party asset; optional welcome email sequence with one-click unsubscribe |
| `bf_mass_notes` | Symbifox — Notes en lot | 18.0.1.1.1 | LGPL-3 | List-view Action to post a chatter note (or message) to many selected records at once; binds to all `mail.thread` models |
| `bf_media_player` | Media Player | 18.0.1.4.0 | LGPL-3 | A small player in the top bar: queue audio files and keep listening while you move around Odoo. |
| `bf_media_player_babillard` | Media Player - Noticeboard | 18.0.1.1.2 | BUSL-1.1 | Share a track on the noticeboard: a Music post with a Listen button, played by each reader under their own rights. |
| `bf_media_player_jellyfin` | Media Player - Jellyfin Library | 18.0.1.2.0 | LGPL-3 | Let employees browse the organization's Jellyfin music library and listen to it in the background, without ever seeing the API key. |
| `bf_media_player_nextcloud` | Media Player - Nextcloud Files | 18.0.1.1.0 | LGPL-3 | Listen in the background to audio files from the Nextcloud panel. |
| `bf_meeting` | Rencontres | 18.0.3.82.0 | BUSL-1.1 | Agendas, meeting records, and discussion items unified around `calendar.event` with automatic reminders |
| `bf_meeting_call_archive` | Rencontres ↔ Archive d'appels | 18.0.1.1.0 | BUSL-1.1 | Optional link between a meeting record and an archived call |
| `bf_meeting_landing` | BF Meetings - Landing page | 18.0.2.6.0 | LGPL-3 | One branded page per meeting: Join, agenda, report (with their PDFs), and for an appointment, Reschedule and Cancel. Invitations and .ics point to it instead of the raw video-call room. |
| `bf_meeting_portal` | Rencontres - Portail client | 18.0.2.3.0 | BUSL-1.1 | Portal read access to meeting reports that were already emailed to the client |
| `bf_meeting_privacy` | Rencontres — Pont vie privée (Loi 25) | 18.0.1.3.0 | BUSL-1.1 | Déclarer au registre des traitements ce que les comptes rendus collectent, rendre les rencontres classifiables, et poser une règle de conservation sur les transcriptions et les enregistrements |
| `bf_meeting_timer` | Chronomètre de rencontre | 18.0.1.7.0 | BUSL-1.1 | The real time each agenda topic actually took, and the projected end of the meeting while it is still running. |
| `bf_membership` | Membres | 18.0.1.0.8 | BUSL-1.1 | The member register of an association, a non-profit or a federation: categories, memberships, renewals and delegates, without depending on an invoice |
| `bf_membership_account` | Membres : facturation et reçus fiscaux | 18.0.1.1.0 | BUSL-1.1 | Invoices the membership fee in Odoo, follows its payment on the membership, and issues a registered charity's partial tax receipt for money actually received |
| `bf_membership_assembly` | Membres : AGA et votes | 18.0.1.0.4 | BUSL-1.1 | General meetings of members: notice within the legal delays, voters fixed at a record date, attendance, quorum, proxies, show-of-hands or secret-ballot votes |
| `bf_membership_assembly_governance` | Membres : AGA et registre corporatif | 18.0.1.0.2 | BUSL-1.1 | A proposal adopted at a members' meeting is entered in the corporate governance resolution register, frozen as voted |
| `bf_membership_portal` | Membres : portail, adhésion en ligne et répertoire | 18.0.1.2.5 | BUSL-1.1 | The member's portal: membership, renewal and online payment, membership card; a public application form and an opt-in member directory |
| `bf_merchant_district` | Merchant district | 18.0.1.0.1 | BUSL-1.1 | The premises of a commercial district, who occupies them, the levy the city collects for the association, and the city's lists checked against the register |
| `bf_merchant_district_membership` | Merchant district membership | 18.0.1.0.2 | BUSL-1.1 | One membership and one vote per establishment of a merchant district, paid as the city's list of payers says |
| `bf_metronome` | Metronome - Time Management | 18.0.1.3.0 | LGPL-3 | Time management for each person: routines that protect their calendar every night (protected morning, no-meeting day, daily focus, weekly review), and a weekly reading of how the week really went, built from evidence rather than estimates, a Pomodoro timer with an intention per session, and shortened meetings. |
| `bf_metronome_dnd` | Metronome - Do Not Disturb | 18.0.1.0.0 | LGPL-3 | Silences on-screen notices during a focus Pomodoro and, if the person wants it, during their Focus blocks (Metronome and Email Management together). |
| `bf_mobile_ntfy` | Symbifox Mobile ntfy accounts | 18.0.1.0.0 | BUSL-1.1 | One read-only ntfy account per paired phone, so Symbifox Mobile receives its notifications without a third-party push app |
| `bf_multi_company_email` | Symbifox — Courriels multi-sociétés | 18.0.5.2.1 | LGPL-3 | Template-driven email signatures per company, quick footer links behind redirectable shortlinks, and a sender address per company |
| `bf_music_licensing` | Licences musicales : conformité en établissement | 18.0.1.3.0 | BUSL-1.1 | Tracks the SOCAN and Re:Sound royalties an establishment owes, holding the proposed rate beside the certified one so a retroactive Copyright Board ruling is priced, not discovered |
| `bf_nextcloud_browser` | Nextcloud File Browser | 18.0.4.4.10 | LGPL-3 | Embedded + standalone Nextcloud WebDAV file browser on companies, contacts, projects and tasks, each person on their own Nextcloud account (Login Flow v2, SSO-friendly): client folders linked or created from a template, chatter attachments filed to the client folder, folder tree, modal preview, drag-and-drop upload/move, configurable share presets, open-in-Nextcloud for office files, Knowledge Matrix linking, systray launcher |
| `bf_nfc` | Gestes par pastille NFC | 18.0.2.6.7 | BUSL-1.1 | NFC tags that play a gesture in Odoo: three doors (app token, browser session, NTAG 424 signed tag), menus and questions, bounded offline taps, QR label twin, tag templates and a setup wizard. Signed chips are written from the app with the server driving, so the AES keys never leave Odoo |
| `bf_nfc_devices` | Pastilles NFC : appareils appariés | 18.0.1.0.1 | BUSL-1.1 | The tag phones appear on My devices, next to the others, and are revoked from there |
| `bf_nfc_event` | Pastilles NFC : la présence à une séance | 18.0.1.0.2 | BUSL-1.1 | Tap the room's tag to record attendance at the session in progress, registration created if missing |
| `bf_nfc_gen` | Pastilles NFC : les skills de Gen | 18.0.1.0.3 | BUSL-1.1 | A tag that asks Gen to prepare a meeting's agenda or refine its minutes, from a list the administrator ticks |
| `bf_nfc_helpdesk` | Pastilles NFC : signaler un problème | 18.0.1.1.1 | LGPL-3 | A tag on a customer's equipment opens a ticket already filled in: customer, place, reporter, time |
| `bf_nfc_inspection` | Pastilles NFC : relevés et registres | 18.0.1.0.3 | BUSL-1.1 | A checklist filled in at every tap, non-conformities followed to their correction, and the register that comes out of it |
| `bf_nfc_loan` | Pastilles NFC : le prêt d'équipement | 18.0.1.2.1 | BUSL-1.1 | Equipment loans by tag: free you take it, yours you return it, someone else's asks first; reminders past a delay |
| `bf_nfc_meeting` | Pastilles NFC : la présence à une rencontre | 18.0.1.0.2 | BUSL-1.1 | Tap the meeting room's tag to be marked present at the meeting in progress you are invited to |
| `bf_nfc_room` | Pastilles NFC : la salle de réunion | 18.0.1.1.1 | BUSL-1.1 | Meeting room door tag: free or taken, take 30 min or 1 h, confirm, release; unconfirmed bookings lose their room |
| `bf_nfc_round` | Pastilles NFC : les tournées | 18.0.1.1.1 | BUSL-1.1 | Patrol and maintenance rounds: checkpoints tapped in order, offline time kept, one alert per missed round |
| `bf_nfc_round_inspection` | Pastilles NFC : tournées avec relevé | 18.0.1.0.2 | BUSL-1.1 | A round checkpoint that carries a checklist: the pass and the reading in a single tap |
| `bf_nfc_timer` | Pastilles NFC : le chronomètre | 18.0.1.0.2 | BUSL-1.1 | NFC tag gestures for the timesheet timer: start, stop, and stop that logs the timesheet in the same request |
| `bf_no_gateway_bounce` | BF No Gateway Bounce | 18.0.1.0.0 | LGPL-3 | Never auto-reply MAILER-DAEMON bounces to people who write to Symbifox |
| `bf_oe2oc` | Reprise après migration Enterprise | 18.0.1.0.3 | LGPL-3 | Recover the data an Enterprise-to-Community migration left behind, and check what still needs settling |
| `bf_onboarding_base` | Symbifox Onboarding Foundation | 18.0.2.3.1 | LGPL-3 | Shared helpers for Symbifox per-module onboarding panels. |
| `bf_org_chart` | Organigrammes : le moteur de dessin | 18.0.1.2.0 | BUSL-1.1 | Une géométrie, deux rendus : l'organigramme à l'écran et le même en PDF |
| `bf_org_chart_ownership` | Organigramme de détention | 18.0.1.1.0 | BUSL-1.1 | Qui détient quoi, pour quelle part, et le dessin qui va avec |
| `bf_org_chart_people` | Organigramme des personnes | 18.0.1.2.0 | BUSL-1.1 | Qui relève de qui, sur les contacts, avec le dessin et son PDF |
| `bf_otp` | Symbifox OTP | 18.0.12.4.1 | LGPL-3 | One-time-code vault whose server can read no seed: encryption and code generation happen in the browser |
| `bf_outreach` | Campagnes de démarchage | 18.0.1.5.3 | BUSL-1.1 | Track call, email and letter outreach campaigns, with a follow-up cadence per channel |
| `bf_outreach_appointment` | Démarchage — rendez-vous | 18.0.1.1.2 | BUSL-1.1 | A confirmed booking logs a meeting and advances the outreach target on its own |
| `bf_outreach_call` | Démarchage — appels journalisés | 18.0.1.1.1 | BUSL-1.1 | Reconciles the calls actually placed with the outreach targets, duration included |
| `bf_outreach_email` | Démarchage — réponses courriel | 18.0.1.1.1 | BUSL-1.1 | Recognises replies from outreach targets in the received-email archive |
| `bf_outreach_privacy` | Démarchage — pont Vie privée (Loi 25) | 18.0.1.0.0 | BUSL-1.1 | Privacy bridge for outreach: prospecting purpose in the register, retention of prospects, a hashed opt-out list and verified destruction recorded in the register |
| `bf_people_notebook` | People I've Met | 18.0.1.0.0 | LGPL-3 | A private notebook of the people you meet: where, what they like, the detail that lets you reconnect, without making them a contact |
| `bf_persona` | Persona des contacts | 18.0.3.3.4 | BUSL-1.1 | What to know before writing to a contact: register and salutation, who belongs in copy and who must never be, and a relationship measured on the mail actually exchanged |
| `bf_persona_cx` | Persona des contacts - expérience client | 18.0.1.1.1 | BUSL-1.1 | The contact's own feedback in the composer: last score with its comment, open complaints, and the relationship state that follows from them |
| `bf_persona_privacy` | Persona des contacts — pont Vie privée (Loi 25) | 18.0.1.0.2 | BUSL-1.1 | Privacy bridge for contact personas: relationship-profile and payer-rating purpose in the register, retention from the end of the relationship, verified destruction recorded in the register, classifiable personas |
| `bf_photos` | Photos | 18.0.16.0.0 | BUSL-1.1 | The household photo library in Nextcloud (Memories), and the register of photos shared with Pexels, Unsplash, Flickr and Wikimedia Commons |
| `bf_planogram` | Planograms | 18.0.1.0.2 | BUSL-1.1 | The shelf drawn from the records: fixtures, shelves, facings, capacity, and a version frozen for the round that counts it |
| `bf_planogram_floorplan` | Planograms on the floor plan | 18.0.1.0.0 | BUSL-1.1 | Where the fixture stands, on the plan of the store, and what the plan says about what is on it |
| `bf_policy` | Symbifox — Blue Fox OS Policy | 18.0.2.15.1 | BUSL-1.1 | Manage Blue Fox OS workstations from Odoo: install, sign-in, disk encryption, apps and browser policy served to each machine, with machine enrolment and disk-passphrase escrow |
| `bf_policy_live` | Symbifox — Blue Fox OS Policy, Live USB Key | 18.0.1.4.2 | BUSL-1.1 | Key escrow and one-time Odoo sign-in for the Blue Fox OS live USB key |
| `bf_preferred_name` | Symbifox Noms d'usage et pronoms | 18.0.1.1.1 | BUSL-1.1 | The preferred name everywhere, the legal name kept apart and protected, and the pronouns the person chose |
| `bf_preferred_name_dav` | Symbifox Noms d'usage et pronoms — pont CardDAV | 18.0.1.0.0 | BUSL-1.1 | Pronouns and grammatical gender in the contact cards served over CardDAV |
| `bf_preferred_name_governance` | Symbifox Noms d'usage et pronoms — pont Gouvernance | 18.0.1.0.0 | BUSL-1.1 | Resolutions print the legal name of signatories and directors |
| `bf_preferred_name_linkpage` | Symbifox Noms d'usage et pronoms — pont Page de liens | 18.0.1.1.0 | BUSL-1.1 | Pronouns and the preferred name on a person's link page; renaming offers to change the addresses that carry the name |
| `bf_preferred_name_nextcloud` | Symbifox Noms d'usage et pronoms — pont Contacts Nextcloud | 18.0.1.0.0 | BUSL-1.1 | Pronouns and grammatical gender in the cards pushed to Nextcloud Contacts |
| `bf_preferred_name_partner_legal_name` | Symbifox Noms d'usage et pronoms — pont Partner Legal Name | 18.0.1.0.0 | BUSL-1.1 | One legal name on a person's contact: the protected one; the company legal name stays for companies |
| `bf_preferred_name_persona` | Symbifox Noms d'usage et pronoms — pont Persona | 18.0.1.0.2 | BUSL-1.1 | The recipients' pronouns in the email composer banner |
| `bf_preferred_name_receipt` | Symbifox Noms d'usage et pronoms — pont Reçus de dons | 18.0.1.0.0 | AGPL-3 | The official donation receipt carries the donor's legal name |
| `bf_preferred_name_sign` | Symbifox Noms d'usage et pronoms — pont Signature | 18.0.1.0.1 | BUSL-1.1 | The signer's legal name on the signed act, their preferred name everywhere else |
| `bf_preferred_name_sign_sale` | Symbifox Noms d'usage et pronoms — pont Signature des devis | 18.0.1.0.0 | BUSL-1.1 | A quotation's "Signed by" carries the frozen legal name of the signer |
| `bf_preferred_name_signature` | Symbifox Noms d'usage et pronoms — pont Signatures | 18.0.1.0.0 | BUSL-1.1 | The email signature shows the pronouns from the person's contact |
| `bf_process` | Cartographie de processus | 18.0.5.2.1 | BUSL-1.1 | Living process maps stored as records, not files: BPMN 2.0 and diagrams.net export, an in-app SVG viewer and editor, per-activity validation sign-off, versioning with freeze and diff, BPMN re-import, an assembled deliverable (cover, contents, appendices), and a target process whose gap to the current state is seeded, owned and tracked |
| `bf_process_genfox` | Cartographie de processus — Gen | 18.0.1.0.3 | BUSL-1.1 | A "Refine with Gen" button on a process map: the assistant rewrites the deliverable's prose, and a fingerprint check proves the diagram was not touched |
| `bf_process_portal` | Cartographie de processus — portail client | 18.0.1.0.2 | BUSL-1.1 | The client reads their process map in the portal: a server-rendered diagram, what each step opens, and why it exists; nothing leaves until the map is published |
| `bf_progression_gantt` | Progression — Échéancier Gantt | 18.0.1.0.4 | LGPL-3 | A read-only Gantt timeline of a project's tasks, grouped by progression step, following the reader's project and task rights |
| `bf_project_beneficiary` | BF Project Beneficiary | 18.0.1.0.1 | LGPL-3 | Who pays and who receives, told apart on the project: the ordering customer keeps the billing, the beneficiary is named beside it, and projects group by ordering customer |
| `bf_project_merge` | Symbifox — Regroupement de tâches | 18.0.1.1.2 | LGPL-3 | Merge tasks by reassigning their content (messages, activities, hours, dependencies) to the kept task, then archive the rest. |
| `bf_project_number` | BF Project Number | 18.0.1.1.0 | LGPL-3 | A project number assigned on its own, taking the smallest free number, editable by hand |
| `bf_property_access` | Immeubles : accès des résidents | 18.0.1.1.4 | BUSL-1.1 | Who may open which door: a resident's access is added on move-in and removed once a person confirms the move-out, through orders to the devices or the caretaker; temporary access for visitors, contractors and entries into a dwelling |
| `bf_property_access_expedibox` | Immeubles : boîte à colis Expedibox | 18.0.1.0.1 | BUSL-1.1 | A resident is signed up with the Expedibox parcel locker on arrival and taken off it once their departure is confirmed, with nothing retyped |
| `bf_property_access_portal` | Immeubles : mes accès au portail | 18.0.1.1.3 | BUSL-1.1 | Residents see on the portal the doors they can open, with which credential, and can give a visitor temporary access to the common doors |
| `bf_property_access_privacy` | Immeubles : accès et vie privée (Loi 25) | 18.0.1.0.4 | BUSL-1.1 | Access control in the Québec Act 25 processing register, declared versus applied retention, and a prefilled privacy impact assessment template |
| `bf_property_camera` | Immeubles : caméras | 18.0.1.1.2 | BUSL-1.1 | A Québec Act 25 register for each building camera: what it films and what it leaves out, the sign, retention, who may view the footage and who did, and access requests from the people filmed. No footage ever passes through Odoo |
| `bf_property_camera_privacy` | Immeubles : caméras et vie privée (Loi 25) | 18.0.1.1.0 | BUSL-1.1 | Video surveillance in the Québec Act 25 processing register, with its notice and retention, and the declared period compared with each camera's own |
| `bf_property_core` | Immeubles : socle | 18.0.2.10.2 | BUSL-1.1 | The neutral foundation: organisations, buildings, dwellings and occupants, for divided co-ownership and residential rental alike |
| `bf_property_cx` | Copropriété : satisfaction des occupants | 18.0.1.4.0 | BUSL-1.1 | Ask the occupant how their maintenance request went, once it is closed |
| `bf_property_finance` | Copropriété : charges et appels de fonds | 18.0.4.7.2 | BUSL-1.1 | Annual budget, allocation of common expenses and calls for contributions |
| `bf_property_governance` | Copropriété : assemblées | 18.0.2.5.1 | BUSL-1.1 | Co-owners' meetings: notice, quorum, weighted voting and majorities under the Civil Code of Québec |
| `bf_property_lobby` | Immeubles : portier sur tablette | 18.0.1.0.3 | BUSL-1.1 | A tablet at the entrance: a directory of residents who agree to appear, a call that rings the resident through Symbifox telephony, deliveries announced to the caretaker |
| `bf_property_operations` | Immeubles : exploitation | 18.0.7.5.2 | BUSL-1.1 | Buildings and teams: where each piece of equipment is, and who answers for the building |
| `bf_property_operations_portal` | Immeubles : de la demande au travail | 18.0.2.1.1 | BUSL-1.1 | Route an occupant's request to their building's team, and turn it into the work to be done |
| `bf_property_operations_privacy` | Exploitation : pont vie privée (Loi 25) | 18.0.1.3.0 | BUSL-1.1 | Record in the Law 25 register what a work shift says about employees |
| `bf_property_operations_records` | Copropriété : le carnet et l'exploitation | 18.0.3.3.0 | BUSL-1.1 | The maintenance logbook cites the equipment operations keeps, and flags when the two disagree |
| `bf_property_parcel_expedibox` | Immeubles : avis de colis du casier Expedibox | 18.0.1.0.0 | BUSL-1.1 | A parcel dropped in a connected Expedibox locker records itself in the parcel journal, at the drop-off time and in the right locker; its pickup is recorded the same way, and an unsigned locker notice never decides anything on its own |
| `bf_property_parcel_tracking` | Immeubles : suivi des colis chez le transporteur | 18.0.1.0.0 | BUSL-1.1 | Residents announce the parcel they are waiting for on the portal; UPS and DHL are queried on their own schedule, and the day the carrier says delivered, the parcel enters the journal and the resident is notified once |
| `bf_property_portal` | Copropriété : portail de l'occupant | 18.0.6.11.3 | BUSL-1.1 | Occupant portal: notices, documents, contact details, maintenance requests, common-area bookings, parcels and visitors |
| `bf_property_privacy` | Copropriété : pont vie privée (Loi 25) | 18.0.2.1.1 | BUSL-1.1 | Record in the Law 25 register what the co-ownership suite collects, and link the art. 1070 consent to the Law 25 file |
| `bf_property_records` | Copropriété : carnet, étude et attestations | 18.0.4.7.2 | BUSL-1.1 | Maintenance logbook, contingency fund study, syndicate certificate and the calendar of due dates |
| `bf_property_securetransfer` | Copropriété : remise sécurisée des documents | 18.0.2.4.1 | BUSL-1.1 | Hand the certificate, the statement of charges and documents to a buyer by secure transfer, and know whether they were read |
| `bf_property_sign` | Copropriété : signature électronique | 18.0.1.2.0 | BUSL-1.1 | E-signature for the logbook declaration, the art. 1068.1 certificate and meeting minutes |
| `bf_property_sms` | Copropriété : avis par texto | 18.0.2.3.0 | BUSL-1.1 | Text an occupant about a parcel or an urgent notice, with their express consent |
| `bf_qr_manager` | Codes QR gérés | 18.0.1.0.4 | BUSL-1.1 | Sheets of QR labels printed ahead of time, linked on first scan, re-linked without reprinting; extends Symbifox Pastilles |
| `bf_receipt_ca` | Reçus de dons — Canada (ARC + Revenu Québec) | 18.0.1.1.0 | AGPL-3 | CRA + Revenu Québec compliant official donation receipts, in French with an English page for English-speaking donors — eligible amount, advantage, in-kind gifts, void/reissue |
| `bf_record_privacy` | Record Privacy Guard | 18.0.1.0.0 | LGPL-3 | Access errors stop naming the records you cannot read, and follower lines follow the access of the record they follow |
| `bf_recruitment` | Recrutement : cahier d'entrevues | 18.0.1.2.1 | BUSL-1.1 | Role-specific interview scorecards, multiple rounds, blind panel scoring and a consolidated interview book, grafted onto Odoo recruitment, with a catalogue of 32 ready-made scorecard templates, behaviourally anchored |
| `bf_recruitment_expense` | Recrutement : dépenses et coût par embauche | 18.0.1.0.2 | BUSL-1.1 | Attach recruitment spend to the job, price the panel time the interview book already measures, and state what a hire cost while owning up to what the figure is missing |
| `bf_recruitment_letter` | Recrutement : l'offre d'emploi | 18.0.1.0.1 | BUSL-1.1 | Draft the job offer from the application, on the company letterhead, with the terms already on file rather than retyped |
| `bf_recruitment_mail` | Recrutement : courriels au candidat | 18.0.1.2.1 | BUSL-1.1 | Rewrites the four emails a candidate receives: a subject that tells them apart, a decision stated plainly, and the company's brand |
| `bf_recruitment_portal` | Recrutement : portail du candidat | 18.0.2.0.0 | BUSL-1.1 | Lets the person who applied follow their file and obtain their own interview book, once the decision is taken |
| `bf_recruitment_privacy` | Recrutement : pont vie privée (Loi 25) | 18.0.1.2.0 | BUSL-1.1 | Declares what an application file collects, sets a retention period, destroys for real, and keeps the scorecard measurement when the ratings go |
| `bf_recruitment_sign` | Recrutement : l'offre part en signature | 18.0.1.0.1 | BUSL-1.1 | The offer letter becomes signable, with the branded letterhead under the signature rather than the bare body, and the application records the candidate's answer |
| `bf_recruitment_source` | Recrutement : statistiques par source d'affichage | 18.0.1.0.1 | BUSL-1.1 | One tracked link per job board, the clicks and applications it brings in, and a conversion rate that states which share of applications it covers |
| `bf_recruitment_source_expense` | Recrutement : ce que chaque site d'emploi coûte | 18.0.1.0.0 | BUSL-1.1 | Attribute a posting outlay to the board that billed it, and give the cost per application while saying which share of the job's spend it covers |
| `bf_recurrence` | Symbifox — Ancrage de la récurrence | 18.0.1.1.0 | LGPL-3 | Choose, per recurring series, whether the next deadline is measured from the old deadline or from the actual completion date |
| `bf_rental` | Locatif : le bail de logement | 18.0.2.4.1 | BUSL-1.1 | What a residential lease agrees to, the mandatory form it cites, and what the module refuses to make up |
| `bf_rental_access` | Locatif : accès des locataires | 18.0.1.0.3 | BUSL-1.1 | Lease signatories receive their access when the lease starts; rent end, resiliation or abandonment put their move-out up for confirmation |
| `bf_rental_notice` | Locatif : les avis | 18.0.1.6.1 | BUSL-1.1 | Lease notices: their deadlines, and the four regimes of silence the Civil Code treats differently |
| `bf_rental_portal` | Locatif : portail du locataire | 18.0.1.9.1 | BUSL-1.1 | Tenant portal: their lease, their notices and due dates, what they have paid |
| `bf_rental_privacy` | Locatif : pont vie privée (Loi 25) | 18.0.1.2.0 | BUSL-1.1 | Record in the Law 25 register what a termination notice says about the tenant |
| `bf_rental_rent` | Locatif : loyer et arrérages | 18.0.1.4.1 | BUSL-1.1 | Rent instalments, what remains due, and what the module refuses to conclude from it |
| `bf_retail` | Retail prices | 18.0.1.0.0 | BUSL-1.1 | The cost of what a store buys, kept as a series, and the shelf price that follows it |
| `bf_retail_supply` | Retail suppliers and orders | 18.0.1.0.0 | BUSL-1.1 | The days a supplier delivers, the order guide that fills itself, the price file of the wholesaler, and what keeps coming back |
| `bf_route` | Symbifox Work Routes | 18.0.1.5.0 | BUSL-1.1 | Recurring routes for people on the road: stops in order, proof at each stop, mileage, alerts, and a phone screen for the worker |
| `bf_route_expense` | Symbifox Work Routes: Mileage Expenses | 18.0.1.1.0 | BUSL-1.1 | The kilometres of a route day driven with the worker's own car become a draft expense at the per-km rate |
| `bf_route_privacy` | Work Routes: Privacy Bridge (Quebec Law 25) | 18.0.1.2.0 | BUSL-1.1 | Declares the position read at a stop, its retention rule and the two uses made of it, and writes every erasure by bf_route's watcher to the register |
| `bf_route_sale` | Symbifox Work Routes: Sales on the Road | 18.0.1.0.4 | BUSL-1.1 | Sell from the truck at each stop: truck stock, invoice at the customer's price, container deposits, payment recorded on the phone |
| `bf_route_timesheet` | Symbifox Work Routes: Time Sheets | 18.0.1.0.0 | BUSL-1.1 | A finished route day logs the worker's time, from the start of the day to its end, on the route's project |
| `bf_sales_tax_return` | BF Sales Tax Return (GST/QST) | 18.0.1.0.0 | LGPL-3 | One record per period with the GST/HST and QST return lines, computed from the tax entries |
| `bf_scan` | Numériser depuis le téléphone | 18.0.1.4.1 | BUSL-1.1 | An installable phone page with three tiles: a business card becomes a contact, an invoice becomes a draft vendor bill with its photo, and a document goes to the note pad with a reminder or straight into any record's thread |
| `bf_school_admission` | Symbifox École : admission et réinscription | 18.0.1.0.7 | BUSL-1.1 | Admission of new students (public form, fee, exam, waiting list, decision by a person) and re-enrolment from the family portal |
| `bf_school_attendance` | Symbifox École : présences | 18.0.1.0.3 | BUSL-1.1 | Roll call by half-day or period, absences declared and justified by the families on the portal, same-day notice of an unjustified absence |
| `bf_school_billing` | Symbifox École : facturation des familles | 18.0.1.0.0 | BUSL-1.1 | Fee catalogue by level and profile, contracts priced from it with the sibling discount, one invoice a year per payer on the contract's instalments, bursaries, termination credited |
| `bf_school_calendar` | Symbifox École : calendrier scolaire | 18.0.1.0.0 | BUSL-1.1 | The school calendar of each school and year: class days, pedagogical days, breaks, holidays and closures, and whether child care opens |
| `bf_school_charlemagne` | Symbifox École : transmission à Charlemagne | 18.0.1.0.1 | BUSL-1.1 | The student headcount, the local results and the ministerial exams sent to the Ministry of Education's Charlemagne system: XML, signed and encrypted, by SFTP |
| `bf_school_childcare` | Symbifox École : service de garde | 18.0.1.0.2 | BUSL-1.1 | School child care: periods and places, regular registrations, occasional bookings, daily sheets with arrivals and departures, who may pick up a child, leaving alone |
| `bf_school_childcare_billing` | Symbifox École : facturation du service de garde | 18.0.1.0.1 | BUSL-1.1 | Child care billed each month to the adults who pay: rates, monthly tiers, late pick-up, books of tickets, and the Relevé 24 |
| `bf_school_conduct` | Symbifox École : conduite et suivi mensuel | 18.0.1.0.3 | BUSL-1.1 | Breaches of the rules of conduct with graduated sanctions, parents' notices under the law, and the monthly news of Régime pédagogique s. 29.2 |
| `bf_school_contract` | Symbifox École : contrat de services éducatifs | 18.0.1.0.3 | BUSL-1.1 | Québec private school contract for educational services: the Act's caps enforced, mandatory mentions printed, signed with Symbifox Sign |
| `bf_school_core` | Symbifox École | 18.0.1.1.0 | BUSL-1.1 | Schools, school years, levels, groups, students and their guardians, with roles for shared custody |
| `bf_school_device` | Symbifox École : postes des élèves | 18.0.1.0.1 | BUSL-1.1 | Student accounts in the school's directory and Blue Fox OS computers lent to students, bridged to the Blue Fox OS policy |
| `bf_school_forms` | Symbifox École : autorisations | 18.0.1.0.3 | BUSL-1.1 | Field trip and activity authorisations: one click per guardian, dated evidence, a refusal always wins |
| `bf_school_gradebook` | Symbifox École : carnet de notes | 18.0.1.0.1 | BUSL-1.1 | Evaluations and grades by course, results by competency and discipline, the 20/20/60 weighting over the three terms and the ministerial exams |
| `bf_school_health` | Symbifox École : santé | 18.0.1.0.4 | BUSL-1.1 | Health alerts for every staff member, detailed health records and medication for a restricted group, parents' authorisations signed on the portal |
| `bf_school_homework` | Symbifox École : devoirs et agenda | 18.0.1.0.4 | BUSL-1.1 | Homework, studies, projects and announced tests per group, on the family portal and in the parents' own calendar (iCal) |
| `bf_school_meal` | Symbifox École : repas | 18.0.1.1.2 | BUSL-1.1 | Caterer menus, meal orders on the family portal, prepaid balance or monthly invoice, food allergies checked at the order and on the kitchen list |
| `bf_school_meeting` | Symbifox École : rencontres de parents | 18.0.1.0.1 | BUSL-1.1 | Parent-teacher meetings: the office sets each teacher's hours, parents book a slot with each teacher of their child, without overlaps |
| `bf_school_message` | Symbifox École : annonces aux familles | 18.0.1.0.1 | BUSL-1.1 | School announcements to families, by school or group, with an email that names the children and a dated read receipt on the portal |
| `bf_school_portal` | Symbifox École : portail des familles | 18.0.1.0.3 | BUSL-1.1 | One portal account per adult for all their children: groups, teachers, and what the school allows them to do |
| `bf_school_privacy` | Symbifox École : consentements | 18.0.1.0.1 | BUSL-1.1 | Law 25 consents for a school: photos, publication, family contact list, educational platforms, asked each year of the right person |
| `bf_school_record` | Symbifox École : dossier de l'élève | 18.0.1.0.0 | BUSL-1.1 | The student's file with the eight pieces the regulation requires, the register of enrolment, the transfer to the receiving school and the copy given to the person |
| `bf_school_report_card` | Symbifox École : bulletins | 18.0.1.0.3 | BUSL-1.1 | Elementary and secondary report cards from the gradebook, sealed when issued, shown to the families with a read receipt, and the written communications the regulation requires |
| `bf_school_rl24` | Symbifox École : relevé 24 | 18.0.1.0.1 | BUSL-1.1 | Child-care fees paid, by calendar year, payer and child, for the Relevé 24: annual statement on the family portal, export for the school's slip software |
| `bf_school_slides` | Symbifox École : contenus de cours | 18.0.1.0.1 | BUSL-1.1 | Course contents in the eLearning app, given to the students of school groups and their parents, and renewed from one school year to the next |
| `bf_school_student_portal` | Symbifox École : l'élève au portail | 18.0.1.0.2 | BUSL-1.1 | Students sign in to the family portal with their school directory account, the one that opens the school's computers |
| `bf_school_timetable` | Symbifox École : horaire | 18.0.1.0.1 | BUSL-1.1 | The timetable in a cycle of school days, rooms with no double booking, the family's week in the portal and a calendar link for each child |
| `bf_school_timetable_calendar` | Symbifox École : horaire et calendrier scolaire | 18.0.1.0.0 | BUSL-1.1 | The timetable follows the school calendar: the office enters each day once |
| `bf_school_work` | Symbifox École : remise de travaux | 18.0.1.0.2 | BUSL-1.1 | Students hand in their work on the portal, the teacher returns a corrected copy with a mark; scored quizzes through Surveys |
| `bf_securetransfer` | Transfert sécurisé (Secure Transfer) | 18.0.1.32.0 | BUSL-1.1 | Secure file transfer and secure messaging: browser-direct S3 uploads (presigned, multipart, ETag-pinned integrity), tokenized links with expiry, download budget, password, recipient and sender OTP (email or SMS), burn-after-download, download notification; message-only mode; personal drop pages `/to/<slug>` with per-employee auto-provisioning; backend secure-send wizard; sender/recipient allowlists, abuse reporting with automatic suspension, IP and sender quotas, rate limiting, hardened headers and CSP; hash-chained tamper-evident access log with CSV export and integrity verification (Law 25); auto-purge and GC crons; multi-brand skinning by host with free/paid tiers and white-label toggle; dashboard; guided S3 bucket setup with data-residency probe; open-audience data rooms where a link names nobody and each visitor self-declares an email or mobile, confirms a one-time code on that channel, and gets a per-person download budget and watermark |
| `bf_securetransfer_email` | Transfert sécurisé — Pont boîte courriel | 18.0.1.1.0 | BUSL-1.1 | Le destinataire d'un transfert l'ouvre depuis sa fiche courriel, sans que le lien masqué y soit jamais remis en clair |
| `bf_securetransfer_privacy` | Secure Transfer: Privacy Bridge (Quebec Law 25) | 18.0.1.2.2 | BUSL-1.1 | Record in the destruction register what the secure transfer purge already deletes, and declare the purpose in the register of processing activities |
| `bf_securetransfer_sign` | Symbifox — Transfert sécurisé : entente de confidentialité | 18.0.1.4.1 | BUSL-1.1 | Bridge between bf_securetransfer and bf_sign: require each visitor to sign a confidentiality agreement, in the identity they just confirmed, before the content of a transfer opens; gated on the download page and on the direct file route alike |
| `bf_security_awareness` | Security Awareness | 18.0.2.3.6 | BUSL-1.1 | KnowBe4/Terranova-style platform: phishing simulations (open/click/submit, QR, attachments), per-person risk profiles, eLearning remediation, OWL dashboards, an aggregate campaign report that names nobody (to hand to a supplier or insurer), a Phish Alert Button with sim-aware triage, and email clawback (PhishRIP-style) to pull a confirmed malicious email from every mailbox (M365 app-only XOAUTH2 or per-mailbox IMAP) into reversible quarantine — see `SECURITY.md` |
| `bf_security_awareness_privacy` | Sensibilisation à la sécurité — Pont vie privée (Loi 25) | 18.0.1.3.0 | BUSL-1.1 | Déclarer la finalité du profil de risque, le conserver jusqu'au départ de la personne, et inscrire sa destruction au registre |
| `bf_session_cookie_domain` | BF Session Cookie Domain | 18.0.2.0.0 | LGPL-3 | Share the session cookie across the subdomains of one configured apex domain |
| `bf_shift` | Symbifox Quarts de travail | 18.0.1.2.2 | BUSL-1.1 | Shift scheduling for regular and unionised employees: labour standards checks, premiums, call lists, swaps, taxable benefits, payroll export |
| `bf_sign` | Symbifox — Signature électronique | 18.0.3.33.2 | BUSL-1.1 | Native electronic signature (SES): parallel or sequential multi-signer requests, drag-and-drop pad placement on the PDF with reusable layout templates that can carry their own PDF (a request starts from one pick above the upload), draw/type/upload signature and initials with embedded handwriting fonts, signer-fillable text and date fields plus boxed cells for pre-printed forms and server-validated choice lists, optional email OTP identity verification of signers, refusal flow with reason, branded public signing pages and transactional emails, completion certificate (times in UTC, then local time with its zone named), optional PAdES cryptographic seal (pyHanko) with in-app certificate generation, optional RFC 3161 trusted timestamping, hash-chained tamper-evident audit trail with one-click integrity verification, a public verification page (optional QR stamped on the document) where any holder can drop their own copy and have it hashed in-browser to confirm it matches, link expiry cron, an audited manager-only link reveal (the token itself is readable by administrators only), signing state and proof that only the signing flow can write, attachments included, and a mixin to send any Odoo record for signature with post-back of the signed document |
| `bf_sign_account` | Symbifox — Signature pour la comptabilité | 18.0.1.1.0 | BUSL-1.1 | Send a customer invoice / vendor bill for electronic signature (bf_sign). |
| `bf_sign_corporate` | Symbifox — Signature des résolutions corporatives | 18.0.1.4.0 | BUSL-1.1 | Send a corporate resolution for electronic signature (bf_sign). |
| `bf_sign_document` | Documents - Signature native (bf_sign) | 18.0.1.0.3 | BUSL-1.1 | Une distribution qui exige une signature se fait vraiment signer : certificat de complétion et piste de vérification, plutôt qu'une case à cocher |
| `bf_sign_privacy` | Symbifox — Signature des consentements (Loi 25) | 18.0.1.1.1 | BUSL-1.1 | Sign Loi 25 consents with the native bf_sign engine (instead of external DocuSeal / LibreSign). |
| `bf_sign_purchase` | Symbifox — Signature pour les achats | 18.0.1.2.0 | BUSL-1.1 | Send a purchase order for electronic signature (bf_sign). |
| `bf_sign_sale` | Symbifox — Signature pour les ventes | 18.0.2.2.0 | BUSL-1.1 | Send a quotation / sales order for electronic signature (bf_sign). |
| `bf_signalement` | Reporting channel | 18.0.1.0.1 | BUSL-1.1 | An employee reports a problem, a behaviour or a situation, named or confidential; a designated person follows it up, never the person concerned |
| `bf_sms_archive` | SMS & Calls | 18.0.5.34.1 | BUSL-1.1 | Two-way live SMS/MMS messaging via VOIP.ms (chat workspace + systray) plus Android SMS/call-log archiving, search, PDF/CSV export and task linking |
| `bf_sms_dav` | SMS & Calls — address book bridge | 18.0.1.0.1 | BUSL-1.1 | A text message thread takes its name from the owner's personal address books, live |
| `bf_sms_privacy` | SMS et appels — pont Vie privée (Loi 25) | 18.0.1.1.1 | BUSL-1.1 | Rétention et destruction des messages SMS/MMS et des journaux d'appels, adossées au calendrier de conservation, avec inscription au registre |
| `bf_softphone` | Symbifox — Téléphone SIP | 18.0.2.12.1 | LGPL-3 | WebRTC softphone (JsSIP) in the web client, backed by an Asterisk PBX, with PBX-dialled calls for clients without a SIP stack and a push wake for a phone whose app is closed |
| `bf_softphone_dav` | Phone keypad — address book bridge | 18.0.1.0.0 | BUSL-1.1 | The phone keypad also suggests the cards of your personal address books |
| `bf_speech` | Blue Fox — Dictée | 18.0.1.1.1 | LGPL-3 | Transcription audio (Whisper ASR) pour les clients mobiles |
| `bf_sso_session_stability` | SSO session stability | 18.0.1.0.0 | LGPL-3 | Stop an SSO sign-in on one device from logging the user out everywhere else |
| `bf_startpage` | Symbifox — Page de départ des applications | 18.0.1.0.1 | LGPL-3 | Choose the page each app opens on: a default per company, and each user's own choice on top |
| `bf_statement_import_desjardins` | Symbifox: Desjardins OFX import (new platform) | 18.0.1.1.2 | AGPL-3 | Recognise the OFX files of Desjardins' new credit card platform and import them right |
| `bf_stepbystep_beneficiary` | Step-by-Step: beneficiary on the client page | 18.0.1.2.1 | BUSL-1.1 | The progress page names the beneficiary of the mandate, speaks its language and sends it the access code, when someone else orders and pays |
| `bf_stepbystep_clients` | Step-by-Step — Suivi d'accompagnement client | 18.0.2.16.1 | BUSL-1.1 | Internal dashboard tracking each client mandate's linear step-by-step progression, plus a token-protected client portal where the client sees their steps, deposits the expected documents and opens the links set on each step. |
| `bf_stepbystep_digest` | Progression - mandats sans mouvement dans le digest quotidien | 18.0.1.0.1 | BUSL-1.1 | The daily to-do digest lists the mandates that have not moved for longer than their own threshold, with the days since the last movement |
| `bf_stepbystep_meeting` | Step-by-Step — Speaking time in Progression | 18.0.1.0.0 | BUSL-1.1 | The share of speaking time of the team and of the client, meeting after meeting, in the detail of a mandate. |
| `bf_stepbystep_securetransfer` | Progression: deposit through secure transfer storage | 18.0.1.0.2 | BUSL-1.1 | Client portal deposits go straight to the S3 storage of the secure transfer when it is configured; large files stay there. |
| `bf_stepbystep_survey` | Step-by-Step — Questionnaire on the client page | 18.0.1.4.2 | BUSL-1.1 | A questionnaire button on the client's progression page, and the answer tied to the mandate itself. |
| `bf_studio_light` | Symbifox — Forge | 18.0.7.1.4 | BUSL-1.1 | Field builder for Odoo Community: add custom fields (incl. polymorphic reference with model whitelist), smart buttons (count via JSON controller, no compute Python), and inject them in views without writing a module — survives `-u all` upgrades |
| `bf_subscription` | Abonnements | 18.0.1.10.2 | BUSL-1.1 | Paid subscription management with correlation to vendor bills |
| `bf_subscription_daily_digest` | Abonnements — section du digest quotidien | 18.0.1.1.1 | BUSL-1.1 | Adds an 'Upcoming renewals' section to the daily digest |
| `bf_subscription_dashboard` | Abonnements — carte du tableau de bord | 18.0.1.1.2 | BUSL-1.1 | Adds a subscription summary card to the Symbifox home screen |
| `bf_subscription_expense` | Abonnements — notes de frais | 18.0.1.0.2 | BUSL-1.1 | A subscription paid through an expense report counts in the subscription's costs |
| `bf_subscription_hosting` | Hébergement — pont vers les abonnements | 18.0.1.0.1 | BUSL-1.1 | Create a subscription from a hosting domain (avoids double-entering recurring costs). |
| `bf_survey_answer_sheet` | Survey Answer Sheet | 18.0.1.4.0 | LGPL-3 | Each completed response filed by itself: a branded PDF of the answers, password-protected, in the respondent's own folder |
| `bf_survey_certificate` | Branded Course Certificates | 18.0.1.2.0 | BUSL-1.1 | Certification documents in the company's own brand: a branded PDF, a verifiable certificate number with its public page, and a branded success email |
| `bf_survey_export` | BF Survey Export | 18.0.1.2.0 | LGPL-3 | Export a survey's questions to an Excel workbook or a PDF, and one response to a PDF, in the colours of a theme chosen on the survey |
| `bf_survey_export_sign` | BF Survey Export - Signature | 18.0.1.0.1 | BUSL-1.1 | Print the signatures of bf_survey_sign in the PDFs of bf_survey_export |
| `bf_survey_live` | Séance en direct : la trame et les écrans | 18.0.1.5.0 | BUSL-1.1 | A presentation deck between the questions, word cloud, teams, podium and the join code on every screen, for a live survey session |
| `bf_survey_numbering` | BF Survey Numbering | 18.0.1.1.0 | LGPL-3 | Number a survey's sections and questions by themselves (2, 2.1, 2.1.1), and move questions from one section to another |
| `bf_survey_print` | BF Survey Print | 18.0.1.0.0 | LGPL-3 | Printing a survey breaks at the right places: a section starts a new sheet and a question is kept in one piece |
| `bf_survey_priorities` | BF Survey Priorities | 18.0.1.0.0 | LGPL-3 | Weight the columns of a matrix (priority 1, 2, 3) and read the weighted trend of all respondents, on the results page, in Excel and PDF |
| `bf_survey_sign` | BF Survey Sign | 18.0.1.2.0 | BUSL-1.1 | Signature question for surveys, signed in the form with the bf_sign pad |
| `bf_survey_upload` | BF Survey Upload | 18.0.1.5.0 | LGPL-3 | File-upload question type for Odoo surveys |
| `bf_systray_prefs` | Symbifox — Préférences de la barre système | 18.0.1.2.0 | LGPL-3 | Per-user order, More band and show/hide of systray icons, and Close all for notifications |
| `bf_tailored_course` | Tailored courses | 18.0.1.2.0 | BUSL-1.1 | One eLearning course per learner, composed from a lesson bank: only the lessons of the apps installed here, pre-ticked from the menus the learner sees or from what they do in the database |
| `bf_task_deadline_kanban` | BF Task Deadline Kanban | 18.0.1.0.0 | LGPL-3 | Drag a task to another date column of the kanban to move its deadline |
| `bf_task_schedule` | Planification relative | 18.0.1.0.6 | BUSL-1.1 | Une échéance qui se calcule depuis une autre tâche, et un réseau de dépendances qui dit enfin quand il est impossible |
| `bf_task_unblock_notify` | BF Notification de déblocage de tâche | 18.0.2.0.3 | LGPL-3 | Notifies assignees when their task becomes unblocked |
| `bf_task_waiting_states` | Task Waiting States | 18.0.1.1.0 | LGPL-3 | Add Waiting on Client / Waiting on External task states (French: Attente - Client / Externe) |
| `bf_team_space` | Symbifox — Team Spaces | 18.0.1.1.3 | BUSL-1.1 | Members-only Discuss channels kept up to date for every department and every project |
| `bf_team_space_nextcloud` | Symbifox — Team Spaces: Nextcloud Folder | 18.0.1.0.1 | BUSL-1.1 | Team folder button in a team channel: the project's Nextcloud folder, or the one set on the department, opened in the file panel |
| `bf_team_space_talk` | Symbifox — Team Spaces: Talk Call | 18.0.1.0.1 | BUSL-1.1 | Team call button in a team channel: a fresh Nextcloud Talk room, its link posted in the channel |
| `bf_time_of_day` | BF Time of Day | 18.0.1.5.2 | LGPL-3 | Time-of-day slots (Morning / Noon / End of day / Off hours) for tasks and activities, with per-user overrides |
| `bf_timesheet_reminder` | Symbifox — Rappel de feuille de temps | 18.0.1.1.0 | LGPL-3 | End-of-day e-mail listing a client's active projects, as a reminder to fill in the timesheet. |
| `bf_timesheet_timer` | BF Timer - Feuilles de temps | 18.0.1.15.0 | LGPL-3 | Global timesheet timer with multi-timer support and an OWL UI |
| `bf_timesheet_timer_devices` | Chronomètre : appareils appariés | 18.0.1.0.0 | BUSL-1.1 | The timer app's phones appear on My devices, next to the others, and are revoked from there |
| `bf_timesheet_timer_mobile` | Chronomètre : application Android | 18.0.1.3.2 | BUSL-1.1 | API for the Symbifox Chronomètre Android app: PKCE device pairing and timer gestures, stop and log in one request |
| `bf_timezone` | Symbifox Timezone Utilities | 18.0.1.2.0 | LGPL-3 | Shared timezone helpers and a configurable default timezone for Symbifox modules |
| `bf_training` | Registre de formation | 18.0.1.4.3 | BUSL-1.1 | Qui doit quelle formation, pour quand, prouvé par quelle pièce, valide jusqu'à quand. Le registre nominatif que le lecteur eLearning ne tient pas |
| `bf_training_budget` | Registre de formation : ce qu'elle coûte vraiment | 18.0.1.0.1 | BUSL-1.1 | Le coût des formations suivies porté au budget, et les heures dont le coût manque comptées comme manquantes plutôt que comme zéro |
| `bf_training_mobile` | Registre de formation : mes formations au téléphone | 18.0.1.0.0 | BUSL-1.1 | L'écran « mes formations » de Symbifox Mobile : ce que je dois, pour quand, et ce que j'ai déjà prouvé |
| `bf_training_process` | Registre de formation : entraînement à la tâche | 18.0.1.0.1 | BUSL-1.1 | La formation accrochée à l'étape de processus qu'elle enseigne, et le couloir qui dit enfin qui joue le rôle |
| `bf_training_qc` | Registre de formation : Québec | 18.0.1.0.2 | BUSL-1.1 | L'attestation que l'employeur doit pouvoir délivrer, la conservation de six ans, et le relevé de la participation au développement des compétences |
| `bf_training_scorm` | Registre de formation : contenus SCORM | 18.0.1.0.3 | BUSL-1.1 | Jouer un paquet SCORM 1.2 ou 2004 dans l'eLearning d'Odoo, et porter sa complétion au registre |
| `bf_training_session` | Registre de formation : la séance et sa feuille signée | 18.0.1.0.2 | BUSL-1.1 | La séance en salle tenue par Événements, et la feuille de présence signée qui en fait une preuve |
| `bf_training_sign` | Registre de formation : accusé signé par module | 18.0.1.0.1 | BUSL-1.1 | Lire une politique et le confirmer par écrit devient une ligne du registre, datée et rattachée à la version lue |
| `bf_training_slides` | Registre de formation : raccord eLearning | 18.0.1.0.4 | BUSL-1.1 | Une activité du registre adossée à un cours en ligne : la vraie date, les heures, et la dérive du contenu qui se voit |
| `bf_universal_search` | BF Recherche universelle | 18.0.2.4.0 | LGPL-3 | Cross-module search through the command palette |
| `bf_waiting_room` | Salle d'attente | 18.0.1.5.2 | BUSL-1.1 | A waiting room screen that shows the expected wait when it knows it and stays silent when it does not: QR tickets, calls to a station, videos, sound and games between videos |
| `bf_waiting_room_survey` | Salle d'attente : Sondages | 18.0.1.2.1 | BUSL-1.1 | Plays a quiz drawn from a survey on the waiting room screen, answered from tickets in rooms with self check-in, with a 250-question FR/EN bank and anonymous results |
| `bf_warm_start` | Warm Start | 18.0.1.0.0 | LGPL-3 | Load web client translations once, before the workers fork, so the first page after a restart is fast |
| `bf_website_seo` | Référencement du site web | 18.0.2.2.0 | BUSL-1.1 | Per-website SEO settings without developer mode, and a monthly check that says what to fix, page by page. |
| `bf_website_seo_blog` | Référencement du site web — blogue | 18.0.1.0.0 | BUSL-1.1 | The blog's name becomes the H1 of its index page. |
| `bf_wheel` | Roue de fortune | 18.0.1.3.1 | BUSL-1.1 | A projected wheel that draws at random, among its segments or the people who scanned its QR code, and the register of what it drew |
| `bf_wheel_membership_assembly` | Roue de fortune : la présence à une assemblée | 18.0.1.0.1 | BUSL-1.1 | A member who scans the wheel's QR code is also marked present at the assembly |
| `bf_wheel_survey` | Roue de fortune : les participants d'une séance | 18.0.1.1.1 | BUSL-1.1 | The wheel draws among the people who joined the live session, or among the answers to one question |
| `bf_work_category` | BF Work Category | 18.0.1.0.4 | LGPL-3 | Work categories on project labels, resolved and stored on projects, tasks and every bridged record, so work can be filtered, grouped and exported by category |
| `bf_work_category_claude_chat` | BF Work Category - Gen | 18.0.1.0.1 | BUSL-1.1 | Work category on Gen conversations, from the record they are attached to |
| `bf_work_category_claude_chat_cockpit` | BF Work Category - Gen cockpit | 18.0.1.0.1 | BUSL-1.1 | Work category column, filter and grouping in the Gen conversation cockpit |
| `bf_work_category_email` | BF Work Category - Emails | 18.0.1.0.1 | BUSL-1.1 | Work category on emails, from the record they are filed on |
| `bf_work_category_meeting` | BF Work Category - Meetings | 18.0.1.0.1 | BUSL-1.1 | Work category on meeting records, from their project |
| `bf_work_category_notes` | BF Work Category - Notes | 18.0.1.0.1 | LGPL-3 | Work category on notes, from the record they are attached to |
| `bf_work_category_timesheet` | BF Work Category - Timesheets | 18.0.1.0.2 | LGPL-3 | Work category on timesheet lines, from their task or their project |
| `bf_work_hours` | BF Working Hours | 18.0.1.2.0 | LGPL-3 | Each person's real working time, reconstructed from their own traces with an uncertainty band, seen by the person and the colleagues they name; off until the person turns it on |
| `bf_work_hours_claude_chat` | BF Working Hours - Gen | 18.0.1.0.1 | BUSL-1.1 | Prompts a person sends to Gen count as traces of their working time |
| `bf_work_hours_digest` | BF Working Hours - Daily digest | 18.0.1.0.0 | LGPL-3 | My working time in my own daily digest: off until the person turns it on, never by the template |
| `bf_work_hours_email` | BF Working Hours - Email | 18.0.1.0.0 | BUSL-1.1 | Emails a person sends from their mail client count as traces of their working time |
| `bf_work_hours_home` | BF Working Hours - Home | 18.0.1.0.0 | LGPL-3 | A “My working time” widget for the Home screen: the person's own week, hidden until they add it |
| `bf_work_hours_meeting` | BF Working Hours - Meetings | 18.0.1.0.0 | BUSL-1.1 | Meeting reports where a person was present count as meetings in their working time |
| `bf_work_hours_notes` | BF Working Hours - Notes | 18.0.1.0.0 | LGPL-3 | Notes a person writes count as traces of their working time |
| `bf_work_hours_privacy` | BF Working Hours - Privacy | 18.0.1.1.0 | BUSL-1.1 | Declares the three working time purposes and mirrors each activation as a consent in the privacy register |
| `bf_work_hours_timer` | BF Working Hours - Timer | 18.0.1.0.1 | LGPL-3 | Timer segments count as traces of working time, start and end kept |
| `bf_work_hours_timesheet` | BF Working Hours - Timesheets | 18.0.1.1.0 | LGPL-3 | Entered timesheet hours beside the reconstructed hours: two numbers, never one replacing the other |
| `bf_zerotouch_install` | Symbifox — Blue Fox OS Zero-Touch Install | 18.0.4.2.0 | BUSL-1.1 | The kickstart a Blue Fox OS installer fetches from its boot menu, rendered from the company's policy, with an OIDC device flow approved on a second device |
| `bf_zoho_import` | Zoho import | 18.0.1.0.0 | BUSL-1.1 | Bring a Zoho CRM backup into Odoo: companies, contacts, leads, deals, products, meetings and their history, with a preview before anything is written |
| `bf_zoho_import_books` | Zoho Books import | 18.0.1.0.0 | BUSL-1.1 | Bring a Zoho Books backup into Odoo: chart of accounts, contacts, items, invoices, credit notes, bills, payments, expenses and journal entries, as drafts |
| `bluefox_branding` | Symbifox Branding | 18.0.3.36.0 | BUSL-1.1 | Per-company brand color + email layout overrides driven by the company brand fields of `bf_onboarding_base` (CSS variables injected via QWeb layout — no SCSS recompile) |
| `bluefox_branding_contract` | Branding: Contract Emails | 18.0.1.0.0 | AGPL-3 | Rebrands the two contract emails (contract sent, contract changed) of the OCA contract module |
| `bluefox_branding_helpdesk` | Branding: Helpdesk Emails | 18.0.1.0.0 | AGPL-3 | Rebrands the three ticket emails (assignment, stage change, closing) of the OCA helpdesk_mgmt module |
| `calendar_nextcloud_sync` | Calendar Nextcloud Sync | 18.0.2.33.0 | LGPL-3 | Bidirectional calendar synchronization between Odoo and Nextcloud over CalDAV, and Google Calendar (API v3/OAuth2) |
| `contacts_nextcloud_sync` | Contacts Nextcloud Sync | 18.0.1.3.0 | LGPL-3 | Sync Odoo contacts with a Nextcloud address book via CardDAV |
| `daily_todo_digest` | Daily To-Do Digest | 18.0.3.0.0 | LGPL-3 | Daily email digest with activities, overdue tasks, and a week-ahead view |
| `hosting_management` | Gestion d'hébergement | 18.0.2.71.9 | BUSL-1.1 | Manage hosting services, client computer parks (endpoints, BitLocker, Action1 sync) and software license pools |
| `hosting_management_contract` | Hosting Management: Contracts | 18.0.1.0.0 | LGPL-3 | Links a hosted service to the contract that bills it (OCA contract module) |
| `partner_legal_name` | Symbifox — Partner Legal Name | 18.0.1.0.2 | LGPL-3 | A company's registered legal name next to its trade name, printed in the document header |
| `personal_budget` | Personal Budget | 18.0.2.1.2 | LGPL-3 | Household budget: personal or shared budgets, subscriptions and dashboard |
| `privacy_breach_notice` | Vie privée : avis de violation au responsable | 18.0.1.1.1 | BUSL-1.1 | A service provider notifies a client's privacy officer of a breach or attempted breach (Law 25, s. 18.3): structured content, signed and fingerprinted PDF, acknowledgement with a one-time code, and a thread kept as a register |
| `privacy_breach_notice_hosting` | Vie privée : avis de violation depuis l'hébergement | 18.0.1.1.1 | BUSL-1.1 | Qualifies a hosting security event for privacy and prepares one draft breach notice per affected organisation |
| `privacy_breach_notice_mail_tracking` | Vie privée : avis de violation et suivi des courriels | 18.0.1.0.0 | LGPL-3 | Keeps the email tracking of breach notices and incident records to the privacy role, within the record's company |
| `privacy_breach_notice_sms` | Avis de violation : pas de SMS | 18.0.1.1.1 | BUSL-1.1 | A breach notice never goes out by SMS: the email to the designated address is the record |
| `privacy_consent` | Suivi des consentements (Loi 25) | 18.0.6.5.0 | BUSL-1.1 | Privacy suite: consents with purposes, SHA-256 versioned notices, minors and legal guardians, forensic evidence capture, renewal chains; self-service portal plus no-login token pages to view, grant, refuse, withdraw and renew; contact preference centre with `mail.blacklist` sync; retention calendar and document classification; destruction requests, bulk campaigns, anonymisation assessments and a hash-chained immutable destruction register with integrity cron; consent and destruction certificates (PDF); 20-KPI dashboard with drill-downs; configurable email sequences and 8 crons; DocuSeal and LibreSign e-signature integrations with webhooks; ships 18 purposes and 19 bilingual notices; framework engine with Loi 25 built in (GDPR, UK GDPR, PIPEDA, NZ via companion modules) |
| `privacy_framework_gdpr` | Cadre de confidentialité — GDPR (UE) | 18.0.1.0.1 | BUSL-1.1 | GDPR (EU) regulatory-framework pack for the Privacy module |
| `privacy_framework_nz` | Cadre de confidentialité — Privacy Act 2020 (Nouvelle-Zélande) | 18.0.1.0.1 | BUSL-1.1 | New Zealand Privacy Act 2020 regulatory-framework pack for the Privacy module |
| `privacy_framework_pipeda` | Cadre de confidentialité — LPRPDE / PIPEDA (Canada) | 18.0.1.0.1 | BUSL-1.1 | PIPEDA (Canada federal) regulatory-framework pack for the Privacy module |
| `privacy_framework_uk` | Cadre de confidentialité — UK GDPR (Royaume-Uni) | 18.0.1.0.1 | BUSL-1.1 | UK GDPR / DPA 2018 regulatory-framework pack for the Privacy module |
| `privacy_incident` | Registre des incidents de confidentialité (Loi 25) | 18.0.1.2.0 | LGPL-3 | Confidentiality-incident register (Law 25): declaration, risk assessment, measures, the eight register items, and providers' notices with their fingerprint |
| `project_knowledge_matrix` | Project Knowledge Matrix | 18.0.13.7.0 | BUSL-1.1 | Project knowledge base, policies, and documentation |
| `project_subtask_visible` | Sub-tasks Always Visible | 18.0.1.0.0 | LGPL-3 | Sub-tasks appear in the kanban and list views of their project like any other task, and the eye that hid them is gone. |
| `web_calendar_ergonomics` | Calendar Ergonomics | 18.0.1.1.0 | LGPL-3 | Refresh button that highlights what changed since the last refresh, reload on return to the tab, keyboard shortcuts, remembered side panel, Duplicate in the event popover and working hours shaded in every calendar view. |
| `web_calendar_secondary_timezone` | Calendar Secondary Timezone Gutter | 18.0.1.3.0 | AGPL-3 | Show a second timezone stacked under the primary time in the calendar gutter |
<!-- MODULES_TABLE:END -->

## Installation

Add this repository to your Odoo `addons_path`:

```conf
addons_path = /path/to/odoo/addons,/path/to/odoo-modules
```

Then install individual modules from the Odoo Apps menu.

### Dependencies outside this repository

Some modules depend on modules published elsewhere. They must be on the
`addons_path` too, or the install stops with a missing dependency. CI tests
against the commits pinned in
[`.github/actions/oca-addons/action.yml`](.github/actions/oca-addons/action.yml).

| Module | Source | Required by |
|---|---|---|
| `om_account_followup` | [Odoo Mates](https://github.com/odoomates/odooapps) (LGPL-3) | `bluefox_branding`, and so everything built on it (`hosting_management`, `bf_gamification`, the `bf_school_*` and `privacy_*` families, among others) |
| `helpdesk_mgmt` | [OCA/helpdesk](https://github.com/OCA/helpdesk) | `bf_helpdesk`, `bluefox_branding_helpdesk`, `bf_gamification_helpdesk`, `bf_chatter_chronological`, `bf_color_helpdesk`, `bf_cx_helpdesk`, `bf_nfc_helpdesk` |
| `helpdesk_mgmt_project` | [OCA/helpdesk](https://github.com/OCA/helpdesk) | `bf_helpdesk` |
| `helpdesk_mgmt_merge`, `helpdesk_ticket_related` | [OCA/helpdesk](https://github.com/OCA/helpdesk) | `bf_helpdesk_merge` |
| `contract` | [OCA/contract](https://github.com/OCA/contract) | `bluefox_branding_contract`, `hosting_management_contract` |
| `donation`, `donation_base` | [OCA/donation](https://github.com/OCA/donation) | `bf_fundraising_core` |
| `mail_composer_cc_bcc` | [OCA/mail](https://github.com/OCA/mail) | `bf_email_management_cc_bcc`; optional for `bf_persona` |
| `mail_quoted_reply` | [OCA/mail](https://github.com/OCA/mail) | `bf_email_management` |
| `mail_tracking` | [OCA/mail](https://github.com/OCA/mail) | `privacy_breach_notice_mail_tracking` |
| `web_calendar_slot_duration` | [OCA/web](https://github.com/OCA/web) | `bf_booking` |
| `collabora_odoo` | [Collabora Productivity](https://github.com/CollaboraOnline/collabora_odoo) (MPL-2.0) | `bf_collabora_online` |

## Compatibility

All modules target **Odoo 18.0 Community Edition**.

## License

Three regimes — see [Licensing](#licensing) above for the details, and the
`License` column of the table for the module you care about. The `LICENSE`
file inside each module governs and carries its exact parameters.

- **385 modules: BUSL-1.1.** Production use for your own internal business
  operations is permitted; providing them as a product or service to third
  parties requires an agreement. Each version converts to
  **LGPL-3.0-or-later two years after its release** (four years until
  2026-12-16, when every published version was brought forward).
- **150 modules: LGPL-3.** Use, modify and redistribute them freely. The
  repository-root [`LICENSE`](LICENSE) carries the LGPL-3 text.
- **16 modules: AGPL-3**, inherited rather than chosen: they extend Odoo
  Community Association code that is itself AGPL-3. Five are the fundraising
  and donation-receipt modules; `bf_helpdesk` is a fork-style extension of
  OCA `helpdesk_mgmt`, and four bridges extend it or `helpdesk_mgmt`;
  `bf_statement_import_desjardins` extends `account_statement_import_ofx` and
  `account_statement_import_file_reconcile_oca`; `bf_email_management_cc_bcc`
  extends `mail_composer_cc_bcc` and `mail_quoted_reply`; `bluefox_branding_contract`
  and `bluefox_branding_helpdesk` rewrite the email templates of `contract` and
  `helpdesk_mgmt`.

Some modules outside BUSL-1.1 list a BUSL-1.1 module among their
dependencies. That module keeps its own licence.

Where the dependency was a convenience it has already been made optional and
resolved at runtime, so the module installs on its own: `daily_todo_digest`,
`bf_bureau` and `bf_chatter_chronological` no longer require one. Where it is
structural — an inherited model, an extended view, a typed relation —
`bf_helpdesk`, `bf_cx_fundraising`, `bf_cx_helpdesk`, `bf_nfc_helpdesk`,
`bf_preferred_name_receipt`, the four bridges `bluefox_branding_contract`,
`bluefox_branding_helpdesk`, `hosting_management_contract` and `bf_gamification_helpdesk`,
`bf_calendar_block_appointment`, `bf_appointment_google_meet` and
`bf_document_nextcloud_sync` cannot be detached without removing the feature.
And `bf_email_systray` and
`bf_nextcloud_browser` could technically drop theirs, but the BUSL module *is*
what they are for, so a detached build would install cleanly and do nothing;
the dependency is kept on purpose.

In every such case the permissive licence covers that module's own source, and
a working install still needs terms for the BUSL one.

## Credits

Authored and maintained by [Les services de consultation Blue Fox, Inc.](https://symbifox.com)

---

<sub>AI coding assistants were used as productivity tools during development; architectural decisions, code review, and release responsibility rest with Les services de consultation Blue Fox, Inc.</sub>
