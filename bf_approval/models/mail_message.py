"""Le fil d'une demande d'approbation est sa trace : il ne se réécrit pas.

Modifier ou supprimer un message n'exige que le droit d'écrire la fiche. Le
demandeur pourrait donc effacer « X a retiré Bruno des approbateurs » ou
réécrire « Anne a approuvé ». Seul l'auteur d'un
commentaire garde la main sur son propre commentaire.
"""
from odoo import _, models
from odoo.exceptions import AccessError

#: Ce que l'interface écrit sur un message sans toucher à son contenu.
CHAMPS_LIBRES = {"starred_partner_ids"}


class MailMessage(models.Model):
    _inherit = "mail.message"

    def _bf_approval_refuser(self, vals=None):
        if self.env.su or (vals is not None and set(vals) <= CHAMPS_LIBRES):
            return
        moi = self.env.user.partner_id
        traces = self.sudo().filtered(
            lambda m: m.model == "bf.approval.request" and not (
                m.message_type == "comment" and m.author_id == moi))
        if traces:
            raise AccessError(_(
                "The thread of an approval request is its record of who "
                "answered what: it is not edited or deleted."))

    def write(self, vals):
        self._bf_approval_refuser(vals)
        return super().write(vals)

    def unlink(self):
        self._bf_approval_refuser()
        return super().unlink()
