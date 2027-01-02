"""La désignation de l'adresse de réception, du côté de la fiche du client.

La désignation elle-même (champs, garde du rôle Gestionnaire, lecture sans jamais deviner)
vit dans `privacy_consent`. Ici, une seule chose : quand elle change, les avis encore en
brouillon pour ce client la reprennent.
"""
from odoo import models

# Ce qui change la désignation lue par un avis : les deux champs désignés, et la nature de la
# fiche (un particulier client en son propre nom est son propre destinataire).
DESIGNATION_FIELDS = ("privacy_officer_partner_id", "privacy_officer_email", "is_company", "parent_id")


class ResPartner(models.Model):
    _inherit = "res.partner"

    def write(self, vals):
        res = super().write(vals)
        if any(name in vals for name in DESIGNATION_FIELDS):
            self.env["privacy.breach.notice"]._refresh_draft_designations(self)
        return res
