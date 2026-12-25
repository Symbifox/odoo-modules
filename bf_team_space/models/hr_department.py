from odoo import api, models

DECLENCHEURS = frozenset({"manager_id", "active", "company_id", "member_ids", "parent_id"})


class HrDepartment(models.Model):
    _inherit = "hr.department"

    @api.model_create_multi
    def create(self, vals_list):
        departements = super().create(vals_list)
        self.env["discuss.channel"]._bf_equipe_planifier(departements=departements._bf_equipe_lignee())
        return departements

    def _bf_equipe_lignee(self):
        """Ces départements et tous leurs ancêtres (par `parent_path`, archivés compris)."""
        ids = {int(x) for d in self.sudo() for x in (d.parent_path or f"{d.id}/").split("/") if x}
        return self.browse(ids)

    def write(self, vals):
        avant = self._bf_equipe_lignee() if "parent_id" in vals else self.browse()
        res = super().write(vals)
        if DECLENCHEURS & set(vals):
            Canal = self.env["discuss.channel"]
            # Les ancêtres comptent l'équipe d'un sous-département : ils bougent avec lui.
            Canal._bf_equipe_planifier(departements=(avant | self._bf_equipe_lignee()) - self)
            Canal._bf_equipe_planifier(departements=self, reactiver=vals.get("active") is True)
        if "name" in vals:
            self._bf_equipe_canaux()._bf_equipe_renommer()
        return res

    def unlink(self):
        # Le canal survit à son département (ses messages restent), archivé.
        canaux = self._bf_equipe_canaux()
        ancetres = self._bf_equipe_lignee() - self
        res = super().unlink()
        canaux.active = False
        self.env["discuss.channel"]._bf_equipe_planifier(departements=ancetres.exists())
        return res

    def _bf_equipe_canaux(self):
        return self.env["discuss.channel"].sudo().with_context(active_test=False).search(
            [("bf_department_id", "in", self.ids)])
