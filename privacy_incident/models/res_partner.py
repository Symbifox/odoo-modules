"""L'organisation d'une entrée du registre des incidents ne se supprime pas.

Supprimer la fiche de l'organisation vidait le lien : l'entrée tombait au registre de la
société elle-même, en gardant le numéro d'entreprise du tiers. Le champ porte maintenant
`ondelete="restrict"` (le filet, dans la base) ; ce refus-ci est le message lisible.
"""
from odoo import models
from odoo.exceptions import UserError


class ResPartner(models.Model):
    _inherit = "res.partner"

    def unlink(self):
        # En sudo et archivées comprises : la personne qui gère les contacts n'a pas
        # forcément le rôle Vie privée, et une entrée archivée reste au registre. On ne lui
        # dit que le fait, ni combien d'entrées ni lesquelles.
        if self.ids and self.env["privacy.incident"].sudo().with_context(active_test=False).search_count(
                [("partner_id", "in", self.ids)], limit=1):
            raise UserError(self.env._(
                "This contact is the organization concerned by at least one "
                "entry of the confidentiality incident register. The register "
                "is kept for at least five years (s. 8 of the Regulation "
                "respecting confidentiality incidents) and must keep naming "
                "it: the contact cannot be deleted. Archive it instead."))
        return super().unlink()
