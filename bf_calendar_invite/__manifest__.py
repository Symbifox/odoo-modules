{
    "name": "BF Calendar — usable invitations",
    "summary": "Branded calendar invitations written in the guests' language, "
               "carrying the .ics and a link to the attendee's invitation page, "
               "plus a prefilled SMS body, a meeting status that survives a "
               "round trip through CalDAV, and a one-click poke for a guest "
               "who has not shown up.",
    # 18.0.3.0.0: the calendar view stops sending people to "More Options".
    #   Status (tentative / confirmed / cancelled, mapped to the ICS STATUS
    #   property), tags and reminders are set on the quick-create dialog
    #   itself; the status is also settable from the event popover, next to
    #   core's Yes/No/Maybe group. Adds a POKE button that opens a short
    #   "are we still meeting?" draft in the guest's language.
    # 18.0.4.0.0: the .ics Odoo sends finally carries an identity. Core sets no
    #   UID at all, so vobject invents one at every serialization — a client
    #   receiving a METHOD:REQUEST under an unknown UID ADDS an entry instead of
    #   moving the one it holds, and a meeting moved in Odoo therefore never
    #   reached the guests' calendars from Odoo itself. Adds a stable UID, a
    #   SEQUENCE (RFC 5545 §3.8.7.4), a RECURRENCE-ID on an occurrence pulled
    #   out of its series and the removal of the RRULE core copied onto every
    #   occurrence, an ORGANIZER built from a parsed address, and a description
    #   freed of its `text/html,…` wrapper.
    # 18.0.5.0.0: 🔴 "Delete" was not merely the only action a meeting offered
    #   from the calendar grid — it is SILENT. Core's `calendar.event.unlink()`
    #   notifies nobody (it only refreshes alarms): the meeting leaves Odoo's
    #   calendar and stays in the guests' own, for good. The popover now offers
    #   "Cancel", which (1) strikes the meeting through instead of erasing it,
    #   (2) puts its time back to Available — `show_as` alone governs whether a
    #   booking slot is blocked, and meetings already marked cancelled had all
    #   stayed "busy" — and (3) offers a cancellation notice, unticked by
    #   default, written in the guests' language and carrying a
    #   `METHOD:CANCEL` .ics that really removes the entry. "Delete" comes back
    #   only on a meeting that is already cancelled. Also adds `STATUS` to every
    #   emitted .ics: the field existed and only the CalDAV push read it.
    # 18.0.6.0.0: 🔴 the only notice Odoo sent on its own was the only one never
    #   dressed, and it looks at a single field. Core posts
    #   `calendar_template_meeting_changedate` when `start` is in the values, and
    #   NOTHING when a meeting is lengthened, changes room or changes its joining
    #   link. Measured on a real calendar: a meeting with outside guests went from
    #   30 to 60 minutes with nobody told, and most revised meetings were never
    #   announced. Adds a branded notice showing BEFORE and AFTER, a record of
    #   what the guests know (`bf_ics_sequence_notified` and a baseline of the
    #   values they hold), stands core's notice down, and the sending rule: a
    #   change coming from another calendar leaves on its own when the ICP
    #   `bf_calendar_invite.auto_change_notice` is armed, a change made in Odoo
    #   waits for the dialog.
    # 18.0.6.1.0: the four emails (invitation, poke, change and cancellation
    #   notices) keep only their content and use the shared mail layout,
    #   `bf_onboarding_base.bf_mail_layout`, which `bluefox_branding` replaces with
    #   its own when installed. Their own shell (background, card, titled header,
    #   "sent from the calendar of" footer, bottom bars) is gone, the title
    #   becomes a small eyebrow, and the composer no longer nests Odoo's layout.
    #   The change notice also gets the French greeting and closing the other
    #   three bodies already had.
    # 18.0.6.1.1: tests only. They depended on the database: the language tests
    #   activated fr_CA without loading its translations, the timezone tests read
    #   `resource_calendar_id` (from `resource`, which this module does not depend
    #   on), and the forced English template tests assumed en_US was active. They
    #   failed on any fresh database, so in the public CI.
    # 18.0.6.2.2: the cancel dialog accepts a recurring meeting. It asks "this
    #   meeting only", "this one and the following ones" or "the whole series"
    #   (occurrences already held, or already cancelled, are left as they were),
    #   with the number of dates and the first and last written under the choice.
    #   One email per action and per series, whose .ics carries one cancelling
    #   VEVENT per date, each named by its RECURRENCE-ID (of the same type as its
    #   DTSTART, floating for an all-day meeting). The base event of a series,
    #   once cancelled, is named by its slot too: the series UID without a
    #   RECURRENCE-ID means "the whole series" to a calendar client. The form's
    #   button no longer sends the user back to the form they are already on.
    #   An all-day meeting no longer makes the cancellation and change notices
    #   fail to render as soon as a guest has an address: `format_date(value=...)`,
    #   where core's helper is `format_date(date, ...)`.
    # 18.0.6.3.0: the poke reads like a note someone wrote. The sentence no longer
    #   names the meeting: an event's name is often long and formal, and set in
    #   bold mid-sentence it lent its bold to whatever the organiser typed after
    #   it. It asks about the hour, in plain text, and announces the link. The
    #   subject is no longer the name alone, which made the poke read as the
    #   invitation sent twice: "Still on for 5:30 PM? · <name>" (`bf_poke_subject`,
    #   computed in the message's language). An all-day meeting is poked about
    #   "today" rather than midnight. The four emails greet at 15 px, the body size
    #   of the shared layout, instead of 16.
    # 18.0.7.0.0: the day-before confirmation reminder, for the meeting someone
    #   typed into the calendar. Bookings taken through a link already had one;
    #   a meeting written in the calendar had nothing, and the module's only
    #   chase-up spoke to a guest who was ALREADY late. Arming lives on the
    #   meeting tag, with its own instruction line, because the instruction is
    #   not the same everywhere: an on-site visit may ask the host to have
    #   internet ready, and serving that sentence to every guest of every
    #   meeting would read as nonsense. A cron every quarter hour sends inside a
    #   bounded window, a notice period then a tolerance for a missed pass
    #   (`confirm_reminder_hours`, `confirm_reminder_grace_hours`), with a
    #   savepoint per meeting so one failing meeting does not carry the others.
    #   `bf_confirm_reminder_sent` is the quiet mark that keeps a second
    #   reminder from going out; the "C" badge is set when the guest answers yes
    #   themselves, not when the reminder leaves, so an armed meeting is born
    #   tentative. Nothing goes out until a tag is armed: a module that writes
    #   to clients on the day it is installed has no safe first day. With more
    #   than one outside guest the reminder still goes, with the hour and the
    #   instruction, but without the confirm button, because the token in the
    #   invitation link IS an identity and one guest must not answer for
    #   another. A meeting backed by a booking is left alone, the booking module
    #   already sending its own 24-hour reminder.
    # 18.0.7.0.1: 🔴 two defects a QA of real SENDS found, and the test suite
    #   could not. The body signed `user_id.signature`, which is the robot on
    #   any meeting that came from a calendar sync: the message left under a
    #   person's address and ended with the robot's own signature. The closing
    #   now names the same person as the header, through a shared resolution,
    #   and never the robot; failing any nameable person, the company signs. The
    #   automatic change notice follows the same rule, being the only one of the
    #   other four emails that leaves without a person reading it first. And the
    #   hour was named in UTC wherever a company's working hours were left at
    #   the `UTC` Odoo creates them with: a 10:30 visit was announced "at
    #   15:30". Setting those working hours is the repair, since it covers all
    #   five of this module's emails and every meeting; the reminder now says so
    #   in the log when it falls back to UTC, instead of letting a wrong hour
    #   leave in silence. `event_tz` cannot cover for it: core does not store
    #   that field, it computes it from the recurrence, so a non-recurring
    #   meeting never has one. Also from the adversarial review: a sender whose
    #   user is ARCHIVED no longer signs (archiving a user leaves their contact
    #   active), the declared sender can no longer be a portal user, and the
    #   screen that carries the arming finally has a menu entry — core keeps
    #   "Meeting Types" for developer mode, so the person meant to arm a tag
    #   could not open it.
    # 18.0.7.0.9: each wizard is readable by its author only.
    # 18.0.7.1.0: the agenda link (internal record link) in the invitation,
    #   the change notice and the day-before reminder, and `URL:` in the
    #   `.ics`, only when every guest is internal; adding it does not raise
    #   SEQUENCE (`_bf_agenda_link` of bf_meeting, soft link).
    # 18.0.7.2.0: a colleague's invitation, and the day-before reminder, say what
    #   to PREPARE: objectives, context and preparation of the agenda, and only
    #   what is filled in. 🔴 The block carries project context: it never goes
    #   to an outside guest, through the same gate as the agenda link
    #   (`_bf_agenda_brief_html` of bf_meeting, soft link). The change notice does
    #   NOT carry it: it says what changed, not what to prepare.
    # 18.0.7.3.0: a RECEIVED invitation holds its slot only once confirmed, and
    #   nobody is notified in its place. `_bf_couple_show_as` learns "tentative
    #   => free" and "tentative -> confirmed => busy", 🔴 limited to events that
    #   carry `x_imip_uid` (soft link to bf_email_management): a meeting whose
    #   tag arms the reminder is BORN tentative, and making it free would give
    #   away a slot someone means to keep. Since bf_appointment 18.0.2.32.0,
    #   `show_as == "busy"` is the only thing that removes a booking slot.
    #   🔴 `_bf_notice_recipients` returns nobody on a received invitation: its
    #   attendees are the guests of ITS organizer, and a notice sent from here
    #   would write to them in someone else's name.
    # 18.0.7.4.0: 🔴 confirming an EMPTY status takes the slot back too (only
    #   "tentative" was accepted, and invitations nobody has decided on keep no
    #   status on purpose). 🔴 A third guard: `_bf_send_confirm_reminder` no
    #   longer fires on a received invitation. The test "is this a received
    #   invitation?" now lives in ONE place (`_bf_est_une_invitation_recue`),
    #   read by both guards of this module: two copies drift, and when they drift one of
    #   them lets an email out.
    # 18.0.7.5.0: 🔴 the change notice of a BOOKED meeting left under the UID of
    #   the calendar event, while bf_appointment's confirmation and reminders
    #   carry the booking's (`bf-appointment-<id>@<host>`): the guest moved the
    #   meeting, the old entry stayed at the old time in their calendar and a
    #   second one was added. `_get_ics_file` now asks, through a soft link,
    #   under which UID the guests already hold the meeting
    #   (`_bf_ics_identite_imposee`, defined by bf_appointment only), and takes
    #   its SEQUENCE floor too, so the revision never goes back from one `.ics`
    #   to the next. Without a booking nothing changes; the CalDAV push keeps
    #   its UID.
    # 18.0.7.6.0: an optional NOTE in the change notice (field
    #   `bf_change_note`, "Note to the guests" box of the notice dialog), sent once
    #   then cleared. It first serves to answer a time proposed by a guest
    #   (bf_calendar_hold 18.0.1.1.0): the dialog opens prefilled
    #   (`bf_change_note_prefill`), and the same message moves the meeting and
    #   says why.
    # 18.0.7.6.1: the note of the notice no longer starts with a blank line (the
    #   template's line break was rendered by white-space:pre-line).
    # 18.0.7.6.2: the change notice fits on a phone. Before and after share one
    #   cell, as two blocks that stack when space runs out, and long addresses
    #   (the join link) wrap. In three columns the card overflowed by 8 to 14 px
    #   at 360 px.
    # 18.0.7.7.0: an invitation accepted in a calendar app was taken for one of
    #   ours. `bf_dav_server` records its outside organizer in
    #   `x_imip_organizer` WITHOUT `x_imip_uid`, and `_bf_est_une_invitation_recue`
    #   only read `x_imip_uid`: the change notice and the confirmation reminder
    #   could write to someone else's guests. It now reads both fields;
    #   `calendar_nextcloud_sync` 18.0.2.33.0 sets `x_imip_organizer` the same
    #   way for an outside ORGANIZER read on import.
    "version": "18.0.7.7.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": [
        "calendar",
        "calendar_sms",
        # Brand colours of the message content, and the shared mail layout
        # (`bf_mail_layout`, 18.0.2.1.0 or later) that dresses every message.
        "bf_onboarding_base",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/report_ics.xml",
        "data/mail_body.xml",
        "data/mail_template.xml",
        "views/calendar_event_cancel_views.xml",
        "views/calendar_event_change_notice_views.xml",
        "views/calendar_event_views.xml",
        "views/calendar_event_type_views.xml",
        "data/calendar_cron.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_calendar_invite/static/src/scss/calendar_status.scss",
            "bf_calendar_invite/static/src/js/calendar_status_popover.js",
            "bf_calendar_invite/static/src/xml/calendar_status_popover.xml",
            "bf_calendar_invite/static/src/scss/location_link_field.scss",
            "bf_calendar_invite/static/src/js/location_link_field.js",
            "bf_calendar_invite/static/src/xml/location_link_field.xml",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
