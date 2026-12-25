from odoo import models

from .discuss_channel import ETATS_FERMES

# `share` est calculé depuis les groupes : passer un interne au portail écrit `groups_id`.
DECLENCHEURS = frozenset({"active", "share", "groups_id", "company_ids"})


class ResUsers(models.Model):
    _inherit = "res.users"

    def write(self, vals):
        res = super().write(vals)
        # La fiche usager écrit les groupes « réifiés » (`sel_groups_*`, `in_group_*`),
        # que la base ne convertit en `groups_id` qu'après cette surcharge.
        if DECLENCHEURS & set(vals) or any(
                k.startswith(("sel_groups_", "in_group_")) for k in vals):
            self._bf_equipe_planifier_sources()
        return res

    def _bf_equipe_planifier_sources(self):
        usagers = self.sudo().with_context(active_test=False)
        partenaires = usagers.partner_id
        Canal = self.env["discuss.channel"].sudo().with_context(active_test=False)
        # Les canaux où la personne est membre gérée : pour l'en retirer.
        membres = self.env["discuss.channel.member"].sudo().search([
            ("partner_id", "in", partenaires.ids), ("bf_equipe_geree", "=", True),
        ])
        canaux = membres.channel_id
        departements = canaux.bf_department_id | usagers.employee_ids._bf_equipe_departements()
        Projet = self.env["project.project"].sudo()
        projets = canaux.bf_project_id \
            | Projet.search([("user_id", "in", usagers.ids)]) \
            | Projet.search([("message_partner_ids", "in", partenaires.ids)]) \
            | self.env["project.task"].sudo().search([
                ("user_ids", "in", usagers.ids), ("state", "not in", ETATS_FERMES),
            ]).project_id
        Canal._bf_equipe_planifier(departements=departements, projets=projets)
