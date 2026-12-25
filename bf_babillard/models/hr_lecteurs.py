from odoo import api, models

# Ce qui change QUI une publication « par département » atteint.
CHAMPS_EMPLOYE = frozenset({"department_id", "user_id", "active"})
CHAMPS_DEPARTEMENT = frozenset({"parent_id", "active"})


def _oublier_les_lecteurs(env):
    """Le champ des lecteurs n'est pas stocké : vider son cache suffit."""
    env["bf.babillard.post"].invalidate_model(["lecteur_departement_ids"])


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        _oublier_les_lecteurs(self.env)
        return res

    def write(self, vals):
        res = super().write(vals)
        if CHAMPS_EMPLOYE & set(vals):
            _oublier_les_lecteurs(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        _oublier_les_lecteurs(self.env)
        return res


class HrDepartment(models.Model):
    _inherit = "hr.department"

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        _oublier_les_lecteurs(self.env)
        return res

    def write(self, vals):
        res = super().write(vals)
        if CHAMPS_DEPARTEMENT & set(vals):
            _oublier_les_lecteurs(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        _oublier_les_lecteurs(self.env)
        return res
