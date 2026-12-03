import logging
import os

from odoo import api, fields, models
from odoo.tools import config

_logger = logging.getLogger(__name__)

try:
    from cryptography.fernet import Fernet, InvalidToken, MultiFernet
except ImportError:
    Fernet = None
    InvalidToken = Exception
    _logger.warning("cryptography package not installed. DocuSeal API key encryption will not be available.")


class PrivacyDocusealConfig(models.Model):
    """Configuration pour l'intégration avec l'API DocuSeal."""

    _name = "privacy.docuseal.config"
    _description = "DocuSeal configuration"
    _rec_name = "name"

    name = fields.Char(
        string="Name",
        required=True,
        default=lambda self: self.env._("DocuSeal configuration"),
    )
    active = fields.Boolean(default=True)

    # API Configuration
    api_url = fields.Char(
        string="API URL",
        required=True,
        default="https://api.docuseal.co",
        help="DocuSeal API base URL",
    )
    api_key = fields.Char(
        string="API key",
        compute="_compute_api_key",
        inverse="_inverse_api_key",
        store=False,
        groups="privacy_consent.group_privacy_manager",
        help="DocuSeal API key (encrypted)",
    )
    api_key_encrypted = fields.Char(
        string="API key (encrypted)",
        groups="base.group_system",
    )

    # Webhook Configuration
    webhook_secret = fields.Char(
        string="Webhook secret",
        compute="_compute_webhook_secret",
        inverse="_inverse_webhook_secret",
        store=False,
        groups="privacy_consent.group_privacy_manager",
        help="Secret used to verify the webhook signature",
    )
    webhook_secret_encrypted = fields.Char(
        string="Webhook secret (encrypted)",
        groups="base.group_system",
    )
    webhook_url = fields.Char(
        string="Webhook URL",
        compute="_compute_webhook_url",
        help="URL to configure in DocuSeal for webhooks",
    )

    # Default Settings
    default_sender_email = fields.Char(
        string="Default sender email",
        help="Default email used as the sender in DocuSeal",
    )
    auto_send = fields.Boolean(
        string="Send submissions automatically",
        default=True,
        help="Automatically send the submission for signature after it is "
             "created",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        required=True,
    )

    _sql_constraints = [
        (
            "company_uniq",
            "unique(company_id)",
            "Only one DocuSeal configuration is allowed per company!",
        ),
    ]

    # === Encryption Methods ===

    # La clé se range hors de la base (odoo.conf, puis variable
    # d'environnement), comme celle du coffre bf_credentials. C'est la MÊME clé que
    # l'ancien paramètre système, reprise telle quelle : rien n'est re-chiffré. Sans
    # clé hors base, on retombe sur le paramètre en base, avec un avertissement.
    _CLE_ENV = "BF_PRIVACY_CONSENT_FERNET_KEY"
    _CLE_CONF = "privacy_consent_fernet_key"
    _CLE_PARAM = "privacy_consent.encryption_key"

    def _cle_hors_base(self):
        cle = config.get(self._CLE_CONF) or os.environ.get(self._CLE_ENV)
        return cle.encode() if cle else None

    def _fernet_lecture(self):
        """Déchiffre avec la clé hors base, puis avec l'ancienne clé en base."""
        cles = [self._get_encryption_key()]
        ancienne = self.env["ir.config_parameter"].sudo().get_param(self._CLE_PARAM)
        if ancienne and ancienne.encode() not in cles:
            cles.append(ancienne.encode())
        return MultiFernet([Fernet(c) for c in cles])

    def _get_encryption_key(self):
        """Clé de chiffrement : hors base d'abord, sinon le paramètre système."""
        if not Fernet:
            return None
        hors_base = self._cle_hors_base()
        if hors_base:
            return hors_base
        ICP = self.env["ir.config_parameter"].sudo()
        key = ICP.get_param("privacy_consent.encryption_key")
        _logger.warning(
            "Clé de chiffrement lue dans le paramètre système %s : rangez-la dans "
            "%s de odoo.conf.", self._CLE_PARAM, self._CLE_CONF)
        if not key:
            key = Fernet.generate_key().decode()
            ICP.set_param("privacy_consent.encryption_key", key)
        return key.encode()

    def _encrypt_value(self, value):
        """Encrypt a string value using Fernet symmetric encryption."""
        if not value:
            return False
        key = self._get_encryption_key()
        if not key:
            _logger.warning("Encryption key not available, storing value as-is")
            return value
        try:
            f = Fernet(key)
            return f.encrypt(value.encode()).decode()
        except Exception as e:
            _logger.error("Encryption failed: %s", e)
            return value

    def _decrypt_value(self, encrypted_value):
        """Decrypt a Fernet-encrypted value."""
        if not encrypted_value:
            return False
        key = self._get_encryption_key()
        if not key:
            return encrypted_value
        try:
            f = self._fernet_lecture()
            return f.decrypt(encrypted_value.encode()).decode()
        except InvalidToken:
            # Value might not be encrypted (legacy data)
            _logger.debug("Value appears to be unencrypted, returning as-is")
            return encrypted_value
        except Exception as e:
            _logger.error("Decryption failed: %s", e)
            return encrypted_value

    # === Computed Fields ===
    #
    # ⚠ Le champ en clair est réservé aux gestionnaires vie privée (ceux qui
    # voient le menu Configuration et ont l'écriture sur ce modèle) : l'ACL
    # donne la lecture au simple utilisateur vie privée, qui lisait donc le
    # secret déchiffré. La colonne chiffrée reste réservée à
    # l'administrateur ; le calcul et l'inverse y passent en sudo, une fois
    # le contrôle de groupe du champ en clair franchi.

    def _compute_api_key(self):
        """Decrypt API key for display."""
        for record in self:
            record.api_key = record._decrypt_value(record.sudo().api_key_encrypted)

    def _inverse_api_key(self):
        """Encrypt API key on write."""
        for record in self:
            if record.api_key:
                record.sudo().api_key_encrypted = record._encrypt_value(record.api_key)

    def _compute_webhook_secret(self):
        """Decrypt webhook secret for display."""
        for record in self:
            record.webhook_secret = record._decrypt_value(record.sudo().webhook_secret_encrypted)

    def _inverse_webhook_secret(self):
        """Encrypt webhook secret on write."""
        for record in self:
            if record.webhook_secret:
                record.sudo().webhook_secret_encrypted = record._encrypt_value(record.webhook_secret)

    @api.depends("company_id")
    def _compute_webhook_url(self):
        """Compute webhook URL for DocuSeal configuration."""
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        for record in self:
            record.webhook_url = f"{base_url}/privacy/docuseal/webhook"

    # === Helper Methods ===

    @api.model
    def get_config(self, company_id=None):
        """Get the active configuration for a company."""
        if company_id is None:
            company_id = self.env.company.id
        return self.search([
            ("company_id", "=", company_id),
            ("active", "=", True),
        ], limit=1)

    def action_test_connection(self):
        """Test the DocuSeal API connection."""
        self.ensure_one()
        Interface = self.env["privacy.docuseal.interface"]
        result = Interface.test_connection(self)
        if result.get("success"):
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": "Connexion réussie",
                    "message": "Connexion à l'API DocuSeal établie avec succès.",
                    "type": "success",
                    "sticky": False,
                },
            }
        else:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": "Échec de connexion",
                    "message": result.get("error", "Erreur inconnue"),
                    "type": "danger",
                    "sticky": True,
                },
            }
