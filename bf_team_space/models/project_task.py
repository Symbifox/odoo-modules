from odoo import api, models

DECLENCHEURS = frozenset({"user_ids", "project_id", "state", "stage_id", "active"})


class ProjectTask(models.Model):
    _inherit = "project.task"

    @api.model_create_multi
    def create(self, vals_list):
        taches = super().create(vals_list)
        self.env["discuss.channel"]._bf_equipe_planifier(projets=taches.sudo().project_id)
        return taches

    def write(self, vals):
        if not DECLENCHEURS & set(vals):
            return super().write(vals)
        avant = self.sudo().project_id
        res = super().write(vals)
        self.env["discuss.channel"]._bf_equipe_planifier(projets=avant | self.sudo().project_id)
        return res

    def unlink(self):
        projets = self.sudo().project_id
        res = super().unlink()
        self.env["discuss.channel"]._bf_equipe_planifier(projets=projets)
        return res
