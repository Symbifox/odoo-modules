from odoo import api, models

DECLENCHEURS = frozenset({"department_id", "user_id", "active", "company_id"})


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    def _bf_equipe_departements(self):
        """Le département de l'employé, ceux qu'il gère (le gestionnaire est de
        l'équipe même s'il est rangé ailleurs), et leurs ancêtres."""
        employes = self.sudo().with_context(active_test=False)
        geres = self.env["hr.department"].sudo().with_context(active_test=False).search(
            [("manager_id", "in", employes.ids)])
        # Les ancêtres aussi : leur canal compte les sous-départements.
        return (employes.department_id | geres)._bf_equipe_lignee()

    @api.model_create_multi
    def create(self, vals_list):
        employes = super().create(vals_list)
        self.env["discuss.channel"]._bf_equipe_planifier(departements=employes._bf_equipe_departements())
        return employes

    def write(self, vals):
        if not DECLENCHEURS & set(vals):
            return super().write(vals)
        avant = self._bf_equipe_departements()
        res = super().write(vals)
        self.env["discuss.channel"]._bf_equipe_planifier(
            departements=avant | self._bf_equipe_departements())
        return res

    def unlink(self):
        departements = self._bf_equipe_departements()
        res = super().unlink()
        self.env["discuss.channel"]._bf_equipe_planifier(departements=departements)
        return res
