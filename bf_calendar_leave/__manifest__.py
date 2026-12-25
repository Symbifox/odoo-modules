{
    "name": "BF Calendar - Time off",
    "summary": "Book your time off in the calendar: the out-of-office reply, "
               "declined invitations and your absence status follow, and your "
               "booking pages say you are away. Chosen appointment types stay "
               "open during your time off, on your meeting slots only.",
    # 18.0.1.0.0: time off booked in the calendar arms the out-of-office reply,
    #   declines the invitations, sets the contact's absence and shows on the
    #   booking page. A box per appointment TYPE keeps chosen types open during
    #   time off, on the person's meeting slots only.
    "version": "18.0.1.0.0",
    "category": "Productivity/Calendar",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": [
        # Les plages de rencontre qui ouvrent la prise de rendez-vous.
        "bf_calendar_block_appointment",
        # L'absence du contact, qui arme le répondeur et le refus des invitations.
        "bf_contact_absence_autoreply",
    ],
    "data": [
        "views/calendar_event_type_views.xml",
        "views/calendar_event_views.xml",
        "views/resource_booking_type_views.xml",
        "views/appointment_templates.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
