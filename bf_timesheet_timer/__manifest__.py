{
    "name": "BF Timer - Feuilles de temps",
    # 18.0.1.13.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    "version": "18.0.1.14.1",
    "category": "Services/Timesheets",
    "summary": "Timer global de feuilles de temps avec multi-timer et interface OWL",
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'LGPL-3',
    "depends": ["hr_timesheet", "project", "base_setup", "bf_onboarding_base"],
    "data": [
        "security/bf_timer_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "wizard/bf_timer_stop_wizard_views.xml",
        "data/bf_timer_preset_data.xml",
        "data/bf_onboarding.xml",
        "views/bf_timer_page_views.xml",
        "views/bf_timer_description_preset_views.xml",
        "views/project_task_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_timesheet_timer/static/src/scss/bf_timer.scss",
            "bf_timesheet_timer/static/src/scss/bf_timer_page.scss",
            "bf_timesheet_timer/static/src/js/bf_timer_service.js",
            "bf_timesheet_timer/static/src/js/bf_timer_stop_dialog.js",
            "bf_timesheet_timer/static/src/js/bf_timer_systray.js",
            "bf_timesheet_timer/static/src/js/bf_timer_page.js",
            "bf_timesheet_timer/static/src/xml/bf_timer_stop_dialog.xml",
            "bf_timesheet_timer/static/src/xml/bf_timer_systray.xml",
            "bf_timesheet_timer/static/src/xml/bf_timer_page.xml",
        ],
    },
    "installable": True,
    "application": True,
}
