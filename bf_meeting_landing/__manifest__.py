{
    "name": "BF Meetings - Landing page",
    "summary": "One branded page per meeting: Join, agenda, report (with their "
               "PDFs), and for an "
               "appointment, Reschedule and Cancel. Invitations and .ics point to it "
               "instead of the raw video-call room.",
    # 18.0.1.0.0: first version. The room stays in `videocall_location`: the
    #   mobile app, CalDAV, the subscribed feed, the room maintenance, the
    #   short-link fallback and moderation read it. Only what the GUEST sees
    #   changes: the invitation's "Video call" line, the reminders' link, the .ics.
    # 18.0.1.1.0: the page's address goes only into the email that leaves
    #   (mail.mail: body and .ics), for every email about a meeting. What Odoo
    #   keeps (chatter copy, stored attachment, composer preview) gives the room:
    #   in 1.0.0 an internal user who read the event found the page there, and
    #   with it the agenda and report of a closed project. SMS not changed.
    # 18.0.1.2.0: agenda and report PDFs, downloadable from the page. Report:
    #   whenever it is shown. Agenda: shown AND sent to every outside guest, read
    #   on its last real sending. No PDF without an outside guest. The
    #   « Documents » section is left out of the PDFs the page serves (its token
    #   links are read at rendering time).
    # 18.0.1.3.0: the page on the agenda and the report. `_bf_meeting_page_url`
    #   fills bf_meeting's `meeting_page_url` (18.0.3.82.0): form, agenda and
    #   report emails (a short « Page du rendez-vous » link), agenda PDF. For
    #   these two records only, whoever reads the agenda is deemed invited.
    # 18.0.1.4.0: the emails that leave (invitation, reminders, appointment
    #   confirmation and notices, poll) say « Page du rendez-vous » where they
    #   said Video, Visio or Where, and drop the place that repeated the room.
    #   Only the outgoing email changes; the kept copy keeps the room.
    # 18.0.2.0.0: « Sensitive » meetings and the recognised guest. A box on the
    #   event: the page asks for a code sent by email before showing more than
    #   the organizer allows (date and organizer by default, per company and per
    #   user); agenda and report leave to outside guests as a link only, without
    #   content or PDF. The code recognises the GUEST (their address) for 90 days,
    #   on all their meetings. Documents that really left show without a code
    #   (checksum), the others behind it; topics proposed and public messages
    #   signed by the recognised guest. A logged-in internal participant passes.
    # 18.0.2.1.0: the recording on the page (read-only Nextcloud share, download
    #   hidden, until the box is unticked); fr_CA catalog of the labels.
    # 18.0.2.2.0: a CONFIRMED (or finished) agenda shows on the page as it is,
    #   sent or not, changed since sending or not. The PDF, the documents and the
    #   access to a sensitive meeting still follow the proven sending.
    # 18.0.2.3.0: once the meeting is held (agenda « Done » or report on the
    #   page), the agenda shows as it is under the report. The « Propose a
    #   topic » form only for the agenda the page shows, before the meeting (a
    #   QWeb loop named `topic` showed it to any visitor). Recording path found
    #   in the requester's Nextcloud by the report's file name (box still
    #   manual). Page redesigned (date tile, section menu, order by moment).
    # 18.0.2.4.0: the meeting page and the appointment page come before the
    #   video call, as buttons, on the form and in the calendar popover (meeting
    #   page first). The popover asks for them when it opens, never with the
    #   grid: the page address draws a token. Same guard as before for the
    #   meeting page; the appointment page for appointment users only (it
    #   carries the requester's token), never for a cancelled appointment.
    # 18.0.2.5.0: two kinds of links. The tokened link (emails) proves the
    #   invitation; the tokenless link `/rencontre/acces/<id>` (appointment
    #   confirmation page) proves nothing: nothing of the meeting before an
    #   invited internal session or a code, same page for an id that does not
    #   exist. « Join » stays a direct link to the room on the confirmation page,
    #   absent from a cancelled appointment. An address that is not invited
    #   becomes a request to the organizer (Invite / Give access / Refuse). A
    #   recognised guest invites someone (directly for an ordinary meeting, with
    #   approval for a sensitive one) and receives the invitation, agenda and
    #   report again, at their own address only. Collapsible sections, the cycle
    #   of the meeting at the top.
    # 18.0.2.6.0: the module's four own emails (access code, link only of a
    #   sensitive meeting, access given, « Receive again ») no longer draw their
    #   own small shell: the common email layout
    #   (`bf_onboarding_base.bf_mail_layout`) dresses them, in the reader's
    #   language. Buttons carry their background and their white text together.
    "version": "18.0.2.6.0",
    "category": "Productivity/Calendar",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": [
        "bf_calendar_nc_talk",
        "bf_calendar_invite",
        "bf_meeting_portal",
        "bf_appointment",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/landing_request_rules.xml",
        "views/landing_templates.xml",
        "views/mail_templates.xml",
        "views/appointment_confirmation_views.xml",
        "views/landing_request_views.xml",
        "views/res_config_settings_views.xml",
        "views/sensitive_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_meeting_landing/static/src/js/calendar_popover_links.js",
            "bf_meeting_landing/static/src/xml/calendar_popover_links.xml",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
