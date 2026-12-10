"""Le fichier approuvé est une pièce jointe : la garder telle qu'envoyée.

Le champ `document_file` est stocké en `ir.attachment`, et écrire ou supprimer
une pièce jointe n'exige que le droit d'écrire la demande. Sans cette garde, le
demandeur remplacerait le fichier après l'envoi, sous l'empreinte prise à
l'envoi.
"""
from odoo import _, models
from odoo.exceptions import UserError


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _bf_approval_refuser_si_figee(self):
        if self.env.su:
            return
        figees = self.sudo().filtered(
            lambda a: a.res_model == "bf.approval.request"
            and a.res_field == "document_file")
        if not figees:
            return
        demandes = self.env["bf.approval.request"].sudo().browse(
            figees.mapped("res_id")).exists()
        if demandes.filtered(lambda d: d.state != "draft"):
            raise UserError(_(
                "The file of a sent approval request no longer changes: "
                "approvers have answered on it."))

    def write(self, vals):
        self._bf_approval_refuser_si_figee()
        return super().write(vals)

    def unlink(self):
        self._bf_approval_refuser_si_figee()
        return super().unlink()
