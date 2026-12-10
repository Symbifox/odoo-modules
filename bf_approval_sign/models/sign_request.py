import logging

from odoo import models

_logger = logging.getLogger(__name__)


class BfSignRequest(models.Model):
    _inherit = "bf.sign.request"

    def _notify_source_signed(self):
        """Vers une demande d'approbation, rien n'est recopié à son fil.

        Sign y déposerait le PDF signé et le certificat, lisibles par tous ceux
        qui lisent la demande, collègues approbateurs compris, et modifiables
        par le demandeur. Or le certificat porte l'adresse et l'IP de
        l'invité, que le socle réserve aux gestionnaires, et une copie que le
        demandeur remplace ou efface n'est pas une preuve. Les
        originaux restent sur la demande de
        signature, dans Sign; le fil reçoit la réponse et l'empreinte."""
        self.ensure_one()
        if self.res_model != "bf.approval.request" or not self.res_id:
            return super()._notify_source_signed()
        try:
            self._sign_call_source_hook("_sign_on_signed")
        except Exception as exc:  # noqa: BLE001 — comme Sign : jamais lever
            _logger.warning("bf_approval_sign: suivi de %s non fait : %s",
                            self.name, exc)
        return None
