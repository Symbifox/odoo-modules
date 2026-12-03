"""Le composeur : le Cc et le Cci de ``mail_composer_cc_bcc`` rebranchés sur le cœur.

Le module OCA (AGPL-3) recalcule ``partner_cc_ids`` / ``partner_bcc_ids`` à la
valeur de la société dès que ``composition_mode``, ``model`` ou ``res_ids``
bougent, ce qui arrive à chaque composeur neuf. Ce recalcul effaçait les valeurs
que nos « Répondre à tous » passent en contexte (``default_partner_cc_ids``).
On les respecte, et on recolle les groupes de destinataires versés en copie.

Extrait de ``bf_email_management`` 18.0.11.77.5.
"""
from odoo import api, models


class MailComposeMessage(models.TransientModel):
    _inherit = "mail.compose.message"

    @api.model
    def _bf_champs_destinataires(self):
        return {
            **super()._bf_champs_destinataires(),
            "cc": "partner_cc_ids",
            "bcc": "partner_bcc_ids",
        }

    @api.depends(
        "composition_mode",
        "model",
        "parent_id",
        "res_domain",
        "res_ids",
        "template_id",
    )
    def _compute_partner_cc_bcc_ids(self):
        ctx = self.env.context
        cc_default = ctx.get("default_partner_cc_ids")
        bcc_default = ctx.get("default_partner_bcc_ids")
        if cc_default is not None or bcc_default is not None:
            for composer in self:
                if cc_default is not None:
                    composer.partner_cc_ids = cc_default
                if bcc_default is not None:
                    composer.partner_bcc_ids = bcc_default
            self._bf_restore_groups(("cc", "bcc"))
            return
        res = super()._compute_partner_cc_bcc_ids()
        # Même raison que pour `partner_ids` : ce calcul se redéclenche au
        # choix d'un gabarit et remet les listes à leur valeur de société.
        self._bf_restore_groups(("cc", "bcc"))
        return res

    @api.onchange("partner_cc_ids", "partner_bcc_ids")
    def _onchange_bf_recipient_groups_copies(self):
        """Une fiche-groupe déposée en Cc ou en Cci se déplie à l'écran aussi."""
        return self._onchange_bf_recipient_groups()
