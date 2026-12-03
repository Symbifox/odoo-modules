import logging
from datetime import timedelta

from odoo import api, fields, models


_logger = logging.getLogger(__name__)


class PrivacyRetentionCalendar(models.Model):
    """Calendrier de conservation documentaire (Art. 3.2 LPRPSP).

    Définit les durées de conservation par type de document,
    la base légale et la disposition finale (destruction, anonymisation,
    conservation permanente ou transfert).
    """

    _name = "privacy.retention.calendar"
    _description = "Retention schedule"
    _order = "code, id"
    _inherit = ["mail.thread", "privacy.framework.mixin"]

    name = fields.Char(
        string="Rule name",
        required=True,
        tracking=True,
    )
    code = fields.Char(
        string="Code",
        required=True,
        index=True,
        tracking=True,
        help="Unique code (e.g. FIN-001, RH-003)",
    )
    document_type = fields.Selection(
        selection=[
            ("contract", "Contract"),
            ("invoice", "Invoice"),
            ("hr_file", "Employee file"),
            ("project_file", "Project file"),
            ("meeting_record", "Meeting minutes"),
            ("consent_record", "Consent record"),
            ("credential", "Credential / password"),
            ("medical", "Medical document"),
            ("legal", "Legal document"),
            ("tax", "Tax document"),
            ("marketing", "Marketing document"),
            ("correspondence", "Correspondence"),
            ("other", "Other"),
        ],
        string="Document type",
        required=True,
        tracking=True,
    )
    description = fields.Text(
        string="Description",
        help="Documents covered by this retention rule",
    )
    legal_basis = fields.Text(
        string="Legal basis",
        required=True,
        help="Legislative reference justifying the retention period",
    )

    # Retention periods
    active_retention_years = fields.Integer(
        string="Active retention (years)",
        required=True,
        default=3,
        help="Retention period while in current use",
    )
    semi_active_retention_years = fields.Integer(
        string="Semi-active retention (years)",
        default=0,
        help="Retention period in storage (after the active period)",
    )
    total_retention_days = fields.Integer(
        string="Total retention (days)",
        compute="_compute_total_retention_days",
        store=True,
        help="Total retention period in days",
    )

    # Final disposition
    final_disposition = fields.Selection(
        selection=[
            ("destroy", "Destruction"),
            ("anonymize", "Anonymization"),
            ("permanent_archive", "Permanent retention"),
            ("transfer", "Transfer"),
        ],
        string="Final disposition",
        required=True,
        default="destroy",
        tracking=True,
    )
    destruction_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymize the data"),
            ("delete", "Delete the records"),
            ("secure_wipe", "Secure erasure"),
            ("manual", "Manual review"),
        ],
        string="Destruction method",
        default="delete",
        help="Method applied at destruction",
    )
    requires_approval = fields.Boolean(
        string="Approval required",
        default=True,
        help="Requires the privacy officer's approval before destruction",
    )

    # Scope
    applies_to_model = fields.Char(
        string="Target Odoo model",
        help="Technical Odoo model this rule applies to (e.g. ir.attachment)",
    )

    # Review
    last_review_date = fields.Date(
        string="Last review",
        tracking=True,
    )
    next_review_date = fields.Date(
        string="Next review",
        compute="_compute_next_review_date",
        store=True,
    )
    reviewed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Reviewed by",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
    notes = fields.Text(string="Notes")

    # Statistics
    classification_count = fields.Integer(
        string="Classified documents",
        compute="_compute_classification_count",
    )

    _sql_constraints = [
        (
            "code_company_uniq",
            "unique(code, company_id)",
            "The code must be unique per company!",
        ),
    ]

    @api.depends("active_retention_years", "semi_active_retention_years")
    def _compute_total_retention_days(self):
        for record in self:
            total_years = (
                record.active_retention_years + record.semi_active_retention_years
            )
            record.total_retention_days = total_years * 365

    @api.depends("last_review_date")
    def _compute_next_review_date(self):
        for record in self:
            if record.last_review_date:
                record.next_review_date = record.last_review_date + timedelta(days=365)
            else:
                record.next_review_date = False

    def _compute_classification_count(self):
        Classification = self.env["privacy.document.classification"]
        for record in self:
            record.classification_count = Classification.search_count([
                ("retention_calendar_id", "=", record.id),
            ])

    def _compute_display_name(self):
        for record in self:
            record.display_name = f"[{record.code}] {record.name}" if record.code else record.name


    # === La méthode LIVRÉE de CST-001 ===
    #
    # Valeur livrée jusqu'en 18.0.5.6.0 : « Anonymiser ». Depuis le lot de la
    # 18.0.6.0.0, l'anonymiseur de `privacy.consent` lève toujours (son champ
    # « Sujet » est obligatoire), donc cette règle faisait échouer la même ligne
    # de campagne tous les mois sans que l'obligation soit jamais honorée.
    _PRIVACY_DELIVERED_CONSENT_RULE = "privacy_consent.retention_calendar_consent_records"
    _PRIVACY_DELIVERED_METHOD = "anonymize"

    def _privacy_switch_delivered_consent_rule(self):
        """Bascule « Anonymiser » vers « Supprimer », SANS toucher un choix du locataire.

        Appelée sans enregistrement (depuis la migration 18.0.6.0.0), elle
        résout la règle livrée CST-001 ; appelée sur `self`, elle traite ces
        règles-là, ce qui la rend éprouvable sur des règles d'essai.

        🔴 **Pourquoi la condition compte plus que la bascule.** Un locataire
        qui a délibérément choisi « Révision manuelle » ou « Effacement
        sécurisé » sur ses consentements ne doit pas voir sa décision réécrite
        par une montée : la migration corrige un défaut LIVRÉ, elle n'impose pas
        une politique. Seule la valeur livrée est touchée, et le reste est
        journalisé tel quel.

        ⚠ `final_disposition` suit la même règle, séparément : laisser « Sort
        final : Anonymisation » à côté de « Méthode : Supprimer » donnerait une
        règle qui se contredit à l'écran, et les vues du calendrier rangent et
        filtrent par ce champ.
        """
        regles = self
        if not regles:
            regles = self.env.ref(
                self._PRIVACY_DELIVERED_CONSENT_RULE, raise_if_not_found=False,
            ) or self.browse()
        touchees = self.browse()
        for regle in regles.sudo():
            if not regle.exists():
                continue
            vals = {}
            if regle.destruction_method == self._PRIVACY_DELIVERED_METHOD:
                vals["destruction_method"] = "delete"
            if regle.final_disposition == self._PRIVACY_DELIVERED_METHOD:
                vals["final_disposition"] = "destroy"
            if not vals:
                _logger.info(
                    "privacy_consent : règle %s laissée telle quelle "
                    "(méthode « %s », choisie par le locataire).",
                    regle.code or regle.id, regle.destruction_method)
                continue
            regle.write(vals)
            touchees |= regle
        return touchees

    def action_view_classifications(self):
        """View documents classified under this calendar rule."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": f"Documents — {self.name}",
            "res_model": "privacy.document.classification",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("retention_calendar_id", "=", self.id)],
            "context": {"default_retention_calendar_id": self.id},
        }

    def action_create_campaign(self):
        """Create a destruction campaign from this calendar rule."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Nouvelle campagne de destruction",
            "res_model": "privacy.destruction.campaign",
            "views": [[False, "form"]],
            "target": "current",
            "context": {
                "default_retention_calendar_id": self.id,
                "default_name": f"Campagne — {self.name}",
                "default_cutoff_date": fields.Date.today(),
            },
        }
