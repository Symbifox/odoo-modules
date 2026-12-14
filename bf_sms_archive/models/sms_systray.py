"""Ce que le bouton SMS de la barre système a besoin de savoir.

Le mode d'ouverture (panneau ou pleine page) et la taille de départ du
panneau. Copie des réglages de bf_email_systray (``bf.email.systray_config``),
mêmes bornes et mêmes défauts, pour que les deux boutons se règlent pareil ;
bf_sms_archive ne dépend pas de bf_email_management.
"""

from odoo import api, models

# Sous 40 % la colonne des fils et la conversation ne tiennent plus ensemble,
# et au-delà de 100 % le panneau sortirait de la fenêtre.
MIN_PCT = 40
MAX_PCT = 100
DEFAULT_PCT = 85
DEFAULT_MODE = "panneau"
MODES = ("panneau", "page")

PARAM_MODE = "bf_sms_archive.systray_mode"
PARAM_WIDTH = "bf_sms_archive.systray_width_pct"
PARAM_HEIGHT = "bf_sms_archive.systray_height_pct"


def clamp_pct(raw, fallback=DEFAULT_PCT):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return fallback
    # Un champ entier vidé dans les réglages vaut 0 : c'est « rien », pas
    # « le plus petit possible ».
    if value <= 0:
        return fallback
    return min(MAX_PCT, max(MIN_PCT, value))


class SmsArchiveThread(models.Model):
    _inherit = "sms.archive.thread"

    @api.model
    def systray_config(self):
        """Le mode d'ouverture et la taille de départ du panneau.

        Appelé une fois par le bouton, sans être attendu au montage. Ne rend
        que des réglages d'affichage : rien n'y est propre à une personne, une
        ligne ni un fil, donc la lecture par tout usager interne est sans
        conséquence.
        """
        ICP = self.env["ir.config_parameter"].sudo()
        mode = ICP.get_param(PARAM_MODE, DEFAULT_MODE)
        if mode not in MODES:
            mode = DEFAULT_MODE
        return {
            "mode": mode,
            "width_pct": clamp_pct(ICP.get_param(PARAM_WIDTH, DEFAULT_PCT)),
            "height_pct": clamp_pct(ICP.get_param(PARAM_HEIGHT, DEFAULT_PCT)),
        }
