"""Sur quels modèles « Demander une approbation » apparaît.

Toute fiche peut être approuvée, mais le menu
Action de chaque modèle ne doit pas s'en encombrer : un administrateur choisit
les modèles, et le module pose ou retire l'action liée.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .approval_request import MODELES_EXCLUS


class BfApprovalTarget(models.Model):
    _name = "bf.approval.target"
    _description = "Model where approvals can be requested"
    _rec_name = "model_id"

    model_id = fields.Many2one(
        "ir.model", string="Model", required=True, ondelete="cascade",
        domain=[("transient", "=", False)])
    model = fields.Char(related="model_id.model", store=True,
                        string="Technical name")
    action_id = fields.Many2one("ir.actions.server", readonly=True,
                                ondelete="set null")

    _sql_constraints = [
        ("un_par_modele", "unique (model_id)",
         "Approvals are already enabled on this model."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        cibles = super().create(vals_list)
        for cible in cibles:
            if cible.model_id.model in MODELES_EXCLUS \
                    or cible.model_id.transient:
                raise UserError(_("Approvals cannot be enabled on this "
                                  "model."))
            cible.action_id = self.env["ir.actions.server"].sudo().create({
                "name": _("Request approval"),
                "model_id": cible.model_id.id,
                "binding_model_id": cible.model_id.id,
                "binding_type": "action",
                # Sans groupe, Odoo 18 exige le droit d'ÉCRIRE la fiche pour
                # lancer une action serveur (`ir.actions.server.run`). Avec un
                # groupe, il ne vérifie que le groupe : demander l'avis des
                # autres sur un document qu'on peut seulement lire doit
                # marcher. `action_new_for` vérifie la lecture.
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
                "state": "code",
                "code": "action = env['bf.approval.request']"
                        ".action_new_for(records)",
            })
        return cibles

    def write(self, vals):
        # Rien ne s'y modifie : l'action est posée par le module, et la
        # réécrire puis retirer la ligne supprimerait en sudo n'importe
        # quelle action serveur.
        if not self.env.su:
            raise UserError(_("Remove this line and add the other model "
                              "instead."))
        return super().write(vals)

    def unlink(self):
        actions = self.action_id
        res = super().unlink()
        actions.sudo().unlink()
        return res
