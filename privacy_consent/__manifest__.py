{
    "name": "Suivi des consentements (Loi 25)",
    # 18.0.6.1.0: Source in English; French moved to i18n/fr_CA.po.
    # 18.0.6.2.0: the expiry warning is given once per expiry date, never for a
    #   renewed consent, and never born overdue.
    # 18.0.6.3.0: a consent request never touches an existing account, archived
    #   ones included. An archived account was not found, so the request either
    #   failed on the duplicate login or opened a second, active portal account.
    #   Nor does it fail when the address is another contact's login.
    # 18.0.6.4.0: a consent that is born or becomes granted gets the expiry of its
    #   purpose; the 30-day warning goes to someone who can open the consent.
    # 18.0.6.5.0: a refusal or withdrawal stays the person's last word (archiving
    #   no longer erases it; only a reasoned void for error does), rights requests
    #   register, privacy impact assessments, and a destruction that keeps the
    #   consent still used as proof.
    "version": "18.0.6.5.0",
    "category": "Privacy/Compliance",
    "summary": "Vie privée, consentements et destruction documentaire (Loi 25)",
    "description": """
Vie privée — Loi 25 du Québec
==============================

Module complet de gestion de la vie privée pour la conformité à la Loi 25.

Consentements :
---------------
* Tableau de bord avec KPIs
* Modèles de consentement versionnés avec hash d'intégrité
* Suivi par contact et projet, préférences DNC
* Portail client avec renouvellement
* Intégration DocuSeal et LibreSign (signatures électroniques)
* Séquences de courriels automatisées
* Gestion du consentement des mineurs (<14 ans)
* Piste de vérification forensique avec preuves

Destruction et anonymisation documentaire :
--------------------------------------------
* Calendrier de conservation par type de document (Art. 3.2 LPRPSP)
* Classification documentaire (catégories de RP, sensibilité)
* Registre de destruction immuable avec hash SHA-256
* Campagnes de destruction en lot
* Évaluations d'anonymisation — 3 critères (Règl. A-2.1, r. 0.1)
* Suppression à la demande de la personne concernée (art. 28 LPRPSP, art. 40 C.c.Q.)
* Certificats de destruction PDF bilingues
* Effacement sécurisé des identifiants (credentials)
    """,
    'author': 'Les services de consultation Blue Fox, Inc.',
    "website": "https://symbifox.com",
    'license': 'Other proprietary',
    "depends": ["base", "mail", "project", "portal", "bluefox_branding"],
    "external_dependencies": {
        "python": ["cryptography", "dateutil"],
    },
    "data": [
        # Sécurité en premier
        "security/privacy_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "security/privacy_rights_security.xml",
        # Données
        "data/privacy_framework_loi25_data.xml",
        "data/privacy_retention_calendar_data.xml",
        "data/privacy_destruction_register_cron.xml",
        "data/privacy_purpose_data.xml",
        "data/privacy_notice_data.xml",
        "data/privacy_cron.xml",
        "data/privacy_retention_cron.xml",
        "data/mail_template.xml",
        "data/mail_template_sequence.xml",
        "data/mail_template_link.xml",
        "data/mail_activity_type.xml",
        "data/privacy_rights_data.xml",
        # Vues
        "views/privacy_purpose_views.xml",
        "views/privacy_notice_views.xml",
        "views/privacy_consent_views.xml",
        "views/privacy_consent_justification_views.xml",
        "views/privacy_consent_group_views.xml",
        "views/privacy_evidence_views.xml",
        "views/privacy_preference_views.xml",
        "views/privacy_dashboard_views.xml",
        "views/privacy_retention_views.xml",
        "views/privacy_destruction_views.xml",
        "views/privacy_retention_calendar_views.xml",
        "views/privacy_document_classification_views.xml",
        "views/privacy_destruction_register_views.xml",
        "views/privacy_anonymization_assessment_views.xml",
        "views/privacy_impact_assessment_views.xml",
        "views/privacy_destruction_campaign_views.xml",
        "views/privacy_docuseal_views.xml",
        "views/privacy_libresign_views.xml",
        "views/privacy_email_sequence_views.xml",
        "views/res_partner_views.xml",
        "views/project_views.xml",
        "views/menu_views.xml",
        "views/privacy_framework_views.xml",
        "views/portal_templates.xml",
        "views/privacy_rights_request_views.xml",
        # Rapports
        "report/privacy_destruction_certificate.xml",
        "report/privacy_consent_certificate.xml",
        "report/privacy_rights_response.xml",
        # Assistants
        "wizards/privacy_consent_request_wizard_views.xml",
        "wizards/privacy_consent_withdraw_wizard_views.xml",
    ],
    "installable": True,
    "application": True,
    "auto_install": False,
    "post_init_hook": "post_init_hook",
}
