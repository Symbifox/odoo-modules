{
    "name": "Gestion des courriels",
    "summary": "Inbox unifiée IMAP + chatters Odoo, avec re-routage UI",
    # 18.0.11.60.1: bf_email.last_sync_date ne passe plus par set_param, qui vidait le
    #   cache de tous les processus à chaque courriel synchronisé.
    "version": "18.0.11.96.0",
    "category": "Productivity",
    'website': 'https://symbifox.com',
    "author": "Les services de consultation Blue Fox, Inc.",
    'license': 'Other proprietary',
    "application": True,
    "post_init_hook": "post_init_hook",
    "installable": True,
    "depends": [
        "base",
        "mail",
        "calendar",
        "project",
        "account",
        "bf_onboarding_base",
        "bf_chatter_target",
    ],
    "data": [
        "security/email_security.xml",
        "security/ir.model.access.csv",
        "data/ir_config_parameter.xml",
        "data/mail_layout_redige.xml",
        "data/email_sync_cron.xml",
        "data/email_sync_imap_cron.xml",
        "data/imap_mirror_cron.xml",
        "data/imap_reconcile_cron.xml",
        "data/imap_writeback_sweep_cron.xml",
        "data/expected_reply_minutes_cron.xml",
        "data/auto_link_orphans_cron.xml",
        "data/forward_log_prune_cron.xml",
        "data/absence_cron.xml",
        "data/awaiting_reply_cron.xml",
        "data/bf_email_rule_default.xml",
        "data/bf_recipient_group_param.xml",
        "data/calendar_reminder_cron.xml",
        "data/bf_dnd_cron.xml",
        "data/bf_onboarding.xml",
        "data/bf_email_report_authority.xml",
        "data/bf_email_held_cron.xml",
        "data/bf_email_writeback_pending_cron.xml",
        "data/bf_email_flag_cron.xml",
        "data/bf_email_entetes_cron.xml",
        "data/bf_email_depot_cron.xml",
        "data/bf_email_noise_cron.xml",
        "wizard/bf_email_initial_sync_views.xml",
        "wizard/bf_email_reroute_views.xml",
        "wizard/bf_email_imap_backfill_views.xml",
        "wizard/bf_email_snooze_views.xml",
        "wizard/bf_email_browser_views.xml",
        "wizard/bf_email_guess_route_views.xml",
        "wizard/bf_email_rule_quick_views.xml",
        "wizard/bf_email_cleanup_views.xml",
        "wizard/bf_email_imip_counter_views.xml",
        "views/bf_email_account_views.xml",
        "views/bf_email_identity_views.xml",
        "views/bf_email_views.xml",
        "views/bf_email_rule_views.xml",
        "views/bf_email_absence_views.xml",
        "views/bf_email_dashboard_views.xml",
        "views/bf_recipient_group_views.xml",
        "views/mail_compose_message_views.xml",
        "views/mail_scheduled_message_views.xml",
        # Before the settings view, which calls the authorities action.
        "views/bf_email_report_views.xml",
        "views/res_config_settings_views.xml",
        "views/bf_email_menu.xml",
        "views/bf_email_report_menu.xml",
        # After the parent menu: this file declares a menu item whose
        # parent is declared there. Listed before it, a FRESH INSTALL
        # fails with a ParseError, and an upgrade never sees it because
        # the parent is already in the database.
        "wizard/bf_email_account_setup_views.xml",
        "views/bf_dnd_views.xml",
        "views/bf_email_image_sender_views.xml",
        "views/res_partner_views.xml",
        "views/bf_email_noise_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            # Socle commun aux deux actions clientes courriel — doit être
            # chargé avant elles.
            "bf_email_management/static/src/scss/bf_email_ui.scss",
            "bf_email_management/static/src/js/bf_email_ui_common.js",
            # Composer guard: an image from another origin no longer aborts the
            # send (18.0.11.35.2).
            "bf_email_management/static/src/js/bf_email_inline_cross_origin.js",
            "bf_email_management/static/src/js/bf_email_dashboard.js",
            "bf_email_management/static/src/js/bf_email_chatter_action.js",
            # The chat bubble of an email filed as a note (18.0.11.58.0).
            "bf_email_management/static/src/js/bf_email_chatter_bubble.js",
            "bf_email_management/static/src/scss/bf_email_chatter_bubble.scss",
            "bf_email_management/static/src/js/bf_email_preview_list.js",
            "bf_email_management/static/src/xml/bf_email_preview_list.xml",
            "bf_email_management/static/src/js/bf_calendar_reminder.js",
            "bf_email_management/static/src/scss/bf_calendar_reminder.scss",
            # Arrival notice. After the calendar reminder and unrelated to
            # it: this service replaces nothing, it sits alongside.
            "bf_email_management/static/src/js/bf_email_popup.js",
            # "Old emails appeared" notice, one per batch.
            "bf_email_management/static/src/js/bf_email_held_notice.js",
            # Do-not-disturb toggle in the user menu. After the popup:
            # the service reads the same `bf_dnd/state` channel.
            "bf_email_management/static/src/js/bf_dnd_usermenu.js",
            # User-menu toggle: keep a copy of the Odoo notices one no longer
            # receives by email in an IMAP folder (18.0.11.67.0).
            "bf_email_management/static/src/js/bf_depot_usermenu.js",
            "bf_email_management/static/src/xml/bf_dnd_usermenu.xml",
            "bf_email_management/static/src/scss/bf_dnd_usermenu.scss",
            "bf_email_management/static/src/scss/bf_email_popup.scss",
            "bf_email_management/static/src/js/bf_email_browser.js",
            "bf_email_management/static/src/js/bf_email_inbox.js",
            "bf_email_management/static/src/js/bf_email_new_record_dropdown.js",
            "bf_email_management/static/src/js/bf_email_form_ribbon.js",
            "bf_email_management/static/src/xml/bf_email_dashboard.xml",
            "bf_email_management/static/src/xml/bf_email_browser.xml",
            "bf_email_management/static/src/xml/bf_email_inbox.xml",
            "bf_email_management/static/src/xml/bf_email_ribbon.xml",
            "bf_email_management/static/src/xml/bf_email_chatter_badge.xml",
            "bf_email_management/static/src/xml/bf_email_new_record_dropdown.xml",
        ],
    },
}
