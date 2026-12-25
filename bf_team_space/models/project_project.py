from odoo import api, fields, models

DECLENCHEURS = frozenset({"user_id", "active", "company_id", "bf_canal_equipe"})


class ProjectProject(models.Model):
    _inherit = "project.project"

    bf_canal_equipe = fields.Boolean(
        "Team channel", default=True,
        help="Keep a members-only discussion channel for this project's team: its manager, "
             "the people assigned to its open tasks and its internal followers. It is created "
             "once the team reaches the threshold set in the settings.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        projets = super().create(vals_list)
        self.env["discuss.channel"]._bf_equipe_planifier(projets=projets)
        return projets

    def write(self, vals):
        res = super().write(vals)
        if DECLENCHEURS & set(vals):
            self.env["discuss.channel"]._bf_equipe_planifier(
                projets=self,
                reactiver=vals.get("active") is True or vals.get("bf_canal_equipe") is True,
            )
        if "name" in vals:
            self._bf_equipe_canaux()._bf_equipe_renommer()
        return res

    def unlink(self):
        canaux = self._bf_equipe_canaux()
        res = super().unlink()
        canaux.active = False
        return res

    def _message_subscribe(self, partner_ids=None, subtype_ids=None, customer_ids=None):
        # `_message_subscribe` et non `message_subscribe` : l'abonnement automatique et
        # la création avec abonnés passent par lui seul.
        res = super()._message_subscribe(
            partner_ids=partner_ids, subtype_ids=subtype_ids, customer_ids=customer_ids)
        self.env["discuss.channel"]._bf_equipe_planifier(projets=self)
        return res

    def message_unsubscribe(self, partner_ids=None):
        res = super().message_unsubscribe(partner_ids=partner_ids)
        self.env["discuss.channel"]._bf_equipe_planifier(projets=self)
        return res

    def _bf_equipe_canaux(self):
        return self.env["discuss.channel"].sudo().with_context(active_test=False).search(
            [("bf_project_id", "in", self.ids)])
