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
    "version": "18.0.1.2.0",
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
        "views/landing_templates.xml",
        "views/res_config_settings_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
