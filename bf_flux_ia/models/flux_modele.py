# -*- coding: utf-8 -*-
from odoo import fields, models


class FluxModele(models.Model):
    """Un modèle de liste dit aussi ce qui compte pour Gen."""
    _inherit = "bf.flux.modele"

    ia_actif = fields.Boolean("Trier par IA")
    ia_consigne = fields.Text("Ce qui compte pour cette liste", translate=True)
    ia_seuil = fields.Integer("Seuil de pertinence", default=50)

    def _flux_valeurs_liste(self):
        vals = super()._flux_valeurs_liste()
        if self.ia_actif:
            vals.update(ia_actif=True, ia_consigne=self.ia_consigne, ia_seuil=self.ia_seuil)
        return vals
