{
    "name": "Metronome - Time Management",
    "summary": "Time management for each person: routines that protect their "
               "calendar every night (protected morning, no-meeting day, daily "
               "focus, weekly review), and a weekly reading of how the week "
               "really went, built from evidence rather than estimates, a "
               "Pomodoro timer with an intention per session, and shortened "
               "meetings.",
    # 18.0.1.0.0: first version. Routines that post a typed work block of
    #   bf_calendar_block every night (until the first meeting, the whole day or
    #   a fixed hour), in the person's or the organization's time zone, over
    #   whatever is already there; a weekly reading built from bf_work_hours and
    #   the calendar, under the person's "My indicators" consent; a Pomodoro timer
    #   with an intention per session; a warning to whoever invites during a
    #   protected slot; shortened meetings; a team routine set up by an
    #   administrator. "Do not disturb" lives in the bf_metronome_dnd bridge.
    # 18.0.1.0.1: Pomodoro, a new day starts with focus (the first session of the
    #   morning offered a long break after a focus session the day before).
    # 18.0.1.1.0: a routine can keep the hours of a time zone chosen by name (a
    #   person who lives in one time zone and keeps the hours of another); a change of the routine
    #   no longer posts a block that has already begun.
    # 18.0.1.2.0: the weekly reading on the overview of Working Time,
    #   and in its menu, under the same "My indicators" consent.
    # 18.0.1.3.0: a block is archived once over, so that a protected morning
    #   leaves the calendar when it ends. Archived and marked done, not
    #   deleted: the weekly reading read active blocks
    #   only and would have shown 0 h protected. A block the person archived
    #   stays out of the reading, as before.
    "version": "18.0.1.3.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": [
        "calendar",
        # Les types de plage (Concentration, Rattrapage...) que les routines posent.
        "bf_calendar_block",
        # Les jours reconstruits et le consentement qui gouverne la lecture.
        "bf_work_hours",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "data/ir_cron.xml",
        "views/routine_views.xml",
        "views/week_views.xml",
        "views/calendar_event_views.xml",
        "views/team_routine_views.xml",
        "views/menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_metronome/static/src/js/pomodoro_systray.js",
            "bf_metronome/static/src/xml/pomodoro_systray.xml",
            "bf_metronome/static/src/scss/pomodoro.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
    "auto_install": False,
}
