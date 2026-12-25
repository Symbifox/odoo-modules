from odoo import models


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    def _bf_espace_dossier(self):
        """Le dossier de l'équipe d'un canal d'équipe, ou False. Lu en sudo : un
        chemin, pas un contenu, et le panneau ne l'ouvre que sous sa propre racine
        (`root_record_path`) pour qui est dans le groupe du navigateur."""
        self.ensure_one()
        canal = self.sudo()
        if canal.bf_equipe_source == "department":
            return canal.bf_department_id.bf_nc_dossier or False
        if canal.bf_equipe_source == "project":
            return canal.bf_project_id.nc_browser_folder or False
        return False

    def _bf_espace_infos(self):
        infos = super()._bf_espace_infos()
        infos["dossier"] = bool(self._bf_espace_dossier())
        return infos
