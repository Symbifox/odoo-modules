from odoo import models


class BfNcBrowser(models.TransientModel):
    _inherit = "bf.nc.browser"

    def _panel_folder(self, model, res_id):
        """Le panneau s'ouvre au dossier d'un département, et à celui de l'équipe
        d'un canal d'équipe. `super()` a déjà vérifié que la personne LIT la fiche :
        pour un canal réservé aux membres, cela veut dire qu'elle en est membre.
        Le chemin n'expose rien : le navigateur autonome atteint déjà toute la
        racine, il ne s'agit que du point de départ."""
        record, dossier = super()._panel_folder(model, res_id)
        if model == "hr.department":
            return record, record.bf_nc_dossier or False
        if model == "discuss.channel":
            return record, record._bf_espace_dossier()
        return record, dossier
