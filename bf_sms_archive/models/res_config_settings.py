from odoo import api, fields, models

from .sms_systray import (
    DEFAULT_MODE,
    DEFAULT_PCT,
    MODES,
    PARAM_HEIGHT,
    PARAM_MODE,
    PARAM_WIDTH,
    clamp_pct,
)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_sms_voipms_enabled = fields.Boolean(
        string="Enable VOIP.ms messaging",
        config_parameter="bf_sms_archive.voipms_enabled",
    )
    bf_sms_voipms_api_username = fields.Char(
        string="VOIP.ms: API user",
        config_parameter="bf_sms_archive.voipms_api_username",
    )
    bf_sms_voipms_api_password = fields.Char(
        string="VOIP.ms: API password",
        config_parameter="bf_sms_archive.voipms_api_password",
    )
    bf_sms_public_base_url = fields.Char(
        string="Public URL (webhook)",
        config_parameter="bf_sms_archive.public_base_url",
        help="Public HTTPS base for the VOIP.ms callback URL (e.g. "
             "https://odoo.example.com).",
    )
    bf_sms_voipms_tz = fields.Char(
        string="VOIP.ms: account time zone",
        config_parameter="bf_sms_archive.voipms_tz",
        help="Time zone in which VOIP.ms issues its timestamps (\"Time "
             "Zone\" setting of the VOIP.ms portal, US/Eastern by "
             "default). IANA name, e.g. America/New_York.",
    )

    # ------------------------------------------------------------------
    # Le bouton SMS de la barre système. Ces réglages donnent le
    # DÉFAUT de la base ; chacun choisit ensuite son mode et retaille le
    # panneau depuis le bouton, et sa préférence (dans son navigateur) prime.
    # ------------------------------------------------------------------
    bf_sms_systray_mode = fields.Selection(
        [("panneau", "In a panel, without leaving the screen"),
         ("page", "Full page")],
        string="What the systray button does",
        default=DEFAULT_MODE,
        help="**In a panel**: SMS messaging opens over the current screen, "
             "which stays in place.\n\n**Full page**: the button opens "
             "messaging like the menu does, replacing the current screen."
             "\n\nThis is the database default. Everyone can change it from "
             "the button's menu, and their choice prevails.",
    )
    bf_sms_systray_width_pct = fields.Integer(
        string="Panel width (%)",
        default=DEFAULT_PCT,
        help="Starting width, as a percentage of the window. Between 40 "
             "and 100. The panel's handle then lets you resize it, and "
             "that size is remembered by the browser.",
    )
    bf_sms_systray_height_pct = fields.Integer(
        string="Panel height (%)",
        default=DEFAULT_PCT,
        help="Starting height, as a percentage of the window. Between 40 "
             "and 100.",
    )

    # Lecture et écriture explicites plutôt que `config_parameter` : la
    # taille se borne à l'écriture (une valeur aberrante enregistrée
    # resterait visible dans le formulaire), et un mode inconnu retombe sur
    # le défaut au lieu de laisser le bouton inerte.
    @api.model
    def get_values(self):
        res = super().get_values()
        cfg = self.env["sms.archive.thread"].systray_config()
        res["bf_sms_systray_mode"] = cfg["mode"]
        res["bf_sms_systray_width_pct"] = cfg["width_pct"]
        res["bf_sms_systray_height_pct"] = cfg["height_pct"]
        return res

    def set_values(self):
        super().set_values()
        self._bf_sms_systray_save()

    def _bf_sms_systray_save(self):
        """L'écriture des trois réglages, à part pour s'essayer seule :
        ``set_values()`` réveille les réglages de TOUS les modules installés
        (OnlyOffice, par exemple, interroge son serveur)."""
        ICP = self.env["ir.config_parameter"].sudo()
        mode = self.bf_sms_systray_mode
        ICP.set_param(PARAM_MODE, mode if mode in MODES else DEFAULT_MODE)
        ICP.set_param(PARAM_WIDTH, str(clamp_pct(self.bf_sms_systray_width_pct)))
        ICP.set_param(PARAM_HEIGHT, str(clamp_pct(self.bf_sms_systray_height_pct)))
