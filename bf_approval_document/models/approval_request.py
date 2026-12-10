"""L'empreinte de la version entière, figée à l'envoi de la demande."""
from odoo import fields, models

MODELE = "project.document.version"


class BfApprovalRequest(models.Model):
    _inherit = "bf.approval.request"

    version_fingerprint = fields.Char(
        string="Version fingerprint", readonly=True, copy=False,
        help="For a document version: the fingerprint of its file, its "
             "supplementary files and, if the body is written in Odoo, its "
             "body, when the request was sent. The approval counts only for "
             "that content.")

    def _champs_proteges(self):
        return super()._champs_proteges() | {"version_fingerprint"}

    def action_send(self):
        resultat = super().action_send()
        for demande in self.filtered(lambda d: d.res_model == MODELE):
            version = demande._cible()
            if version:
                demande.sudo().version_fingerprint = version._bf_empreinte()
        return resultat
