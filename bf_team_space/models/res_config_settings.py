from odoo import fields, models

from .discuss_channel import PARAM_DEPARTEMENT, PARAM_PROJET, PARAM_SEUIL, SEUIL_DEFAUT


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_equipe_canaux_departement = fields.Boolean(
        "Team channel per department", config_parameter=PARAM_DEPARTEMENT,
    )
    bf_equipe_canaux_projet = fields.Boolean(
        "Team channel per project", config_parameter=PARAM_PROJET,
    )
    bf_equipe_seuil = fields.Integer(
        "Smallest team", config_parameter=PARAM_SEUIL, default=SEUIL_DEFAUT,
        help="A team channel is created once its team counts at least this many people.",
    )

    def set_values(self):
        avant = self.env["discuss.channel"]._bf_equipe_reglages()
        super().set_values()
        self._bf_equipe_apres_reglages(avant)

    def _bf_equipe_apres_reglages(self, avant):
        Canal = self.env["discuss.channel"]
        apres = Canal._bf_equipe_reglages()
        Canal._bf_equipe_groupe_projet(apres["project"])
        if avant != apres:
            # Rallumer un réglage rend leurs canaux archivés aux équipes ; l'éteindre
            # archive les canaux (sans rien effacer).
            Canal._bf_equipe_tout_synchroniser(
                reactiver_departements=apres["department"] and not avant["department"],
                reactiver_projets=apres["project"] and not avant["project"],
            )
