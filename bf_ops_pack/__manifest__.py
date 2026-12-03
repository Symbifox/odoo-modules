{
    "name": "Symbifox — Operations Pack",
    "summary": "Unified inbox, meetings, contact intelligence, and chatter polish for consulting/MSP teams",
    # 18.0.1.1.0: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_ops_pack).
    # 18.0.1.2.0: le lot tire le pont `bf_email_management_cc_bcc`. Le Cc, le
    #   Cci, la réponse citée et « Répondre à tous » ont quitté
    #   bf_email_management (BUSL) pour ce pont (AGPL-3) : qui installe le lot
    #   les reçoit comme avant.
    "version": "18.0.1.2.0",
    "category": "Productivity",
    "license": "LGPL-3",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "depends": [
        "bf_email_management",
        "bf_email_management_cc_bcc",
        "bf_meeting",
        "bf_persona",
        "bf_helpdesk",
        "bf_chatter_chronological",
        "bf_chatter_timesheet",
        "bf_mail_import",
        "bf_mail_subject_clean",
        "bf_mail_vigie",
        "bf_hour_bank",
    ],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": False,
}
