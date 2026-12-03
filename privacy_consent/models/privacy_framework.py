from odoo import api, fields, models


class PrivacyFramework(models.Model):
    """Cadre réglementaire de confidentialité (Loi 25, GDPR, etc.).

    Enregistrement de référence portant les faits statutaires d'un régime de
    protection des renseignements personnels. Les enregistrements de vie privée
    (consentements, avis, calendriers de conservation, évaluations, registres)
    résolvent leur cadre applicable et les gabarits/rapports en font le rendu.

    Données de référence GLOBALES par défaut (`company_id = False`), partagées
    entre les sociétés via la règle `company_ids + [False]`. La société porte le
    cadre par défaut (`res.company.default_privacy_framework_id`); chaque
    enregistrement peut le surcharger (coexistence multi-juridiction).
    """

    _name = "privacy.framework"
    _description = "Privacy regulatory framework"
    _order = "sequence, name"

    code = fields.Char(
        string="Code",
        required=True,
        index=True,
        help="Unique technical code of the framework (e.g. \"loi25\", "
             "\"gdpr\", \"nz\")",
    )
    name = fields.Char(
        string="Name",
        required=True,
        translate=True,
    )
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=False,
        help="Leave empty for a shared (global) framework. Fill in for a "
             "company-specific variant.",
    )

    # === Jurisdiction ===
    country_id = fields.Many2one(
        comodel_name="res.country",
        string="Country / jurisdiction",
    )
    jurisdiction_label = fields.Char(
        string="Jurisdiction label",
        translate=True,
        help="E.g. \"Québec, Canada\", \"European Union\"",
    )

    # === Customer-facing legal strings (bilingual columns to render FR+EN at once) ===
    law_short_label = fields.Char(
        string="Short law label",
        help="Badge displayed in emails/certificates (e.g. \"Law 25\", "
             "\"GDPR\")",
    )
    law_citation_fr = fields.Char(string="Law citation (FR)")
    law_citation_en = fields.Char(string="Law citation (EN)")
    consent_intro_fr = fields.Text(
        string="Consent intro (FR)",
        help="Introductory sentence of the consent request (French)",
    )
    consent_intro_en = fields.Text(
        string="Consent intro (EN)",
        help="Introductory sentence of the consent request (English)",
    )

    # === Supervisory authority ===
    authority_name = fields.Char(
        string="Supervisory authority",
        translate=True,
        help="E.g. \"Commission d'accès à l'information (CAI)\", \"ICO\", "
             "\"OPC\"",
    )
    authority_url = fields.Char(string="Authority website")
    breach_portal_url = fields.Char(string="Incident reporting portal")

    # === Privacy officer ===
    officer_title_fr = fields.Char(string="Privacy officer title (FR)")
    officer_title_en = fields.Char(string="Privacy officer title (EN)")
    officer_required = fields.Boolean(
        string="Privacy officer required",
        help="The designation of a person in charge of the protection of "
             "personal information is required",
    )

    # === Minors ===
    age_of_majority = fields.Integer(
        string="Age of consent",
        default=14,
        help="Age under which parental consent applies",
    )

    # === Breach notification ===
    breach_notify_authority = fields.Boolean(
        string="Notify the authority",
        default=True,
    )
    breach_notify_authority_hours = fields.Integer(
        string="Time limit to notify the authority (hours)",
        help="0 = \"promptly\" (no set number of hours)",
    )
    breach_notify_authority_label = fields.Char(
        string="Authority notification time limit label",
        translate=True,
    )
    breach_notify_individuals = fields.Boolean(
        string="Notify the persons concerned",
    )
    breach_notify_individuals_label = fields.Char(
        string="Label for notifying the persons concerned",
        translate=True,
    )
    breach_threshold_label = fields.Char(
        string="Notification threshold",
        translate=True,
        help="E.g. \"risk of serious injury\", \"risk to rights and freedoms\"",
    )

    # === Privacy impact assessment ===
    assessment_name_fr = fields.Char(string="Assessment name (FR)")
    assessment_name_en = fields.Char(string="Assessment name (EN)")
    assessment_citation = fields.Char(string="Impact assessment citation")

    # === Anonymization ===
    anonymization_citation = fields.Char(
        string="Citation: anonymization",
        help="Statutory reference governing the anonymization of personal "
             "information",
    )

    # === Retention / destruction ===
    default_retention_years = fields.Integer(
        string="Default retention (years)",
    )
    destruction_basis_template = fields.Text(
        string="Legal basis for destruction",
        help="Legal basis text affixed to the destruction register entries",
    )
    erasure_basis_citation = fields.Char(
        string="Citation: right to erasure",
    )
    register_immutability_citation = fields.Char(
        string="Citation: register immutability",
        help="Reference cited in the destruction register immutability message",
    )

    # === Misc ===
    languages = fields.Char(
        string="Languages",
        help="Informational, e.g. \"fr_CA,en_CA\"",
    )
    notes = fields.Text(string="Notes")

    lawful_basis_ids = fields.One2many(
        comodel_name="privacy.lawful.basis",
        inverse_name="framework_id",
        string="Lawful bases",
    )
    right_ids = fields.One2many(
        comodel_name="privacy.right",
        inverse_name="framework_id",
        string="Rights of the persons concerned",
    )

    _sql_constraints = [
        (
            "code_company_uniq",
            "unique(code, company_id)",
            "The framework code must be unique per company!",
        ),
    ]

    @api.depends("name", "law_short_label")
    def _compute_display_name(self):
        for record in self:
            record.display_name = record.name or record.law_short_label or record.code or ""
